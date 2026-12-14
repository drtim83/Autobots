"""Async SQLite (WAL + FTS5) persistence layer for Autobots."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite


def utc_now() -> str:
    """Return current UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str = "") -> str:
    """Generate a compact unique identifier."""
    uid = uuid.uuid4().hex[:12]
    return f"{prefix}_{uid}" if prefix else uid


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'web',
    external_ref TEXT DEFAULT '',
    title TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    bot_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    model_used TEXT DEFAULT '',
    tool_calls_json TEXT DEFAULT '[]',
    created_at TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_bot ON messages(bot_id, created_at);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL,
    content TEXT NOT NULL,
    tags TEXT DEFAULT '',
    importance INTEGER DEFAULT 5,
    embedding_json TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_bot ON memories(bot_id, created_at);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    id UNINDEXED,
    bot_id UNINDEXED,
    content,
    tags,
    content='memories',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, id, bot_id, content, tags)
    VALUES (new.rowid, new.id, new.bot_id, new.content, new.tags);
END;

CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, id, bot_id, content, tags)
    VALUES ('delete', old.rowid, old.id, old.bot_id, old.content, old.tags);
END;

CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, id, bot_id, content, tags)
    VALUES ('delete', old.rowid, old.id, old.bot_id, old.content, old.tags);
    INSERT INTO memories_fts(rowid, id, bot_id, content, tags)
    VALUES (new.rowid, new.id, new.bot_id, new.content, new.tags);
END;

CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL,
    session_id TEXT DEFAULT '',
    tool_name TEXT NOT NULL,
    arguments_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    resolved_by TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS cron_jobs (
    id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL,
    name TEXT NOT NULL,
    cron_expr TEXT NOT NULL,
    prompt TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run_at TEXT DEFAULT '',
    next_run_at TEXT DEFAULT '',
    last_result TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS swarm_runs (
    id TEXT PRIMARY KEY,
    goal TEXT NOT NULL,
    coordinator_bot_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    max_steps INTEGER NOT NULL DEFAULT 12,
    max_workers INTEGER NOT NULL DEFAULT 4,
    final_summary TEXT DEFAULT '',
    source_channel TEXT DEFAULT 'web',
    source_chat_id TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    completed_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS swarm_tasks (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    worker_bot_id TEXT NOT NULL,
    role TEXT NOT NULL,
    instruction TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    result TEXT DEFAULT '',
    model_used TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    completed_at TEXT DEFAULT '',
    FOREIGN KEY (run_id) REFERENCES swarm_runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS swarm_messages (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'note',
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES swarm_runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tool_runs (
    id TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL,
    session_id TEXT DEFAULT '',
    tool_name TEXT NOT NULL,
    arguments_json TEXT NOT NULL,
    output_preview TEXT DEFAULT '',
    status TEXT NOT NULL,
    duration_ms INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
"""


class Database:
    """Async SQLite database wrapper with WAL + FTS5 initialization."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA_SQL)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    async def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        await self.conn.execute(sql, params)
        await self.conn.commit()

    async def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        async with self.conn.execute(sql, params) as cur:
            row = await cur.fetchone()
            return dict(row) if row is not None else None

    async def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        async with self.conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]

    # ── Sessions & Messages ───────────────────────────────────────────────

    async def get_or_create_session(
        self,
        bot_id: str,
        channel: str = "web",
        external_ref: str = "",
        session_id: str | None = None,
    ) -> dict[str, Any]:
        if session_id:
            existing = await self.fetchone("SELECT * FROM sessions WHERE id = ?", (session_id,))
            if existing:
                return existing
        if external_ref:
            existing = await self.fetchone(
                "SELECT * FROM sessions WHERE bot_id = ? AND channel = ? AND external_ref = ?",
                (bot_id, channel, external_ref),
            )
            if existing:
                return existing
        now = utc_now()
        sid = session_id or new_id("sess")
        await self.execute(
            """
            INSERT INTO sessions (id, bot_id, channel, external_ref, title, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (sid, bot_id, channel, external_ref, f"{bot_id} ({channel})", now, now),
        )
        return {
            "id": sid,
            "bot_id": bot_id,
            "channel": channel,
            "external_ref": external_ref,
            "title": f"{bot_id} ({channel})",
            "created_at": now,
            "updated_at": now,
        }

    async def add_message(
        self,
        session_id: str,
        bot_id: str,
        role: str,
        content: str,
        model_used: str = "",
        tool_calls: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        mid = new_id("msg")
        now = utc_now()
        tc_json = json.dumps(tool_calls or [])
        await self.execute(
            """
            INSERT INTO messages (id, session_id, bot_id, role, content, model_used, tool_calls_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (mid, session_id, bot_id, role, content, model_used, tc_json, now),
        )
        await self.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
        return {
            "id": mid,
            "session_id": session_id,
            "bot_id": bot_id,
            "role": role,
            "content": content,
            "model_used": model_used,
            "tool_calls": tool_calls or [],
            "created_at": now,
        }

    async def list_messages(self, session_id: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = await self.fetchall(
            """
            SELECT * FROM (
                SELECT * FROM messages WHERE session_id = ? ORDER BY created_at DESC LIMIT ?
            ) sub ORDER BY created_at ASC
            """,
            (session_id, limit),
        )
        for r in rows:
            try:
                r["tool_calls"] = json.loads(r.get("tool_calls_json") or "[]")
            except Exception:
                r["tool_calls"] = []
        return rows

    async def list_sessions(self, bot_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        if bot_id:
            return await self.fetchall(
                "SELECT * FROM sessions WHERE bot_id = ? ORDER BY updated_at DESC LIMIT ?",
                (bot_id, limit),
            )
        return await self.fetchall(
            "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?", (limit,)
        )

    async def log_tool_run(
        self,
        bot_id: str,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        output_preview: str,
        status: str,
        duration_ms: int,
    ) -> None:
        await self.execute(
            """
            INSERT INTO tool_runs (id, bot_id, session_id, tool_name, arguments_json, output_preview, status, duration_ms, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id("tr"),
                bot_id,
                session_id,
                tool_name,
                json.dumps(arguments, default=str)[:4000],
                output_preview[:2000],
                status,
                duration_ms,
                utc_now(),
            ),
        )

    async def list_tool_runs(self, bot_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if bot_id:
            return await self.fetchall(
                "SELECT * FROM tool_runs WHERE bot_id = ? ORDER BY created_at DESC LIMIT ?",
                (bot_id, limit),
            )
        return await self.fetchall(
            "SELECT * FROM tool_runs ORDER BY created_at DESC LIMIT ?", (limit,)
        )
