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

CREATE TABLE IF NOT EXISTS swarm_workflows (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    coordinator_bot_id TEXT NOT NULL DEFAULT 'optimus',
    nodes_json TEXT NOT NULL DEFAULT '[]',
    edges_json TEXT NOT NULL DEFAULT '[]',
    is_template INTEGER NOT NULL DEFAULT 0,
    source_format TEXT NOT NULL DEFAULT 'autobots',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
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

CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    icon TEXT DEFAULT '🚀',
    description TEXT DEFAULT '',
    brief TEXT DEFAULT '',
    default_bot_id TEXT DEFAULT 'optimus',
    bot_ids_json TEXT DEFAULT '["optimus","perceptor","wheeljack","ratchet","teletraan"]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_folders (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    name TEXT NOT NULL,
    sort_order INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_ws_folders ON workspace_folders(workspace_id, sort_order);

CREATE TABLE IF NOT EXISTS workspace_threads (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    folder_id TEXT DEFAULT '',
    title TEXT NOT NULL,
    pinned INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_ws_threads ON workspace_threads(workspace_id, updated_at);

CREATE TABLE IF NOT EXISTS workspace_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    sender_type TEXT NOT NULL,
    sender_bot_id TEXT DEFAULT '',
    content TEXT NOT NULL,
    mentions_json TEXT DEFAULT '[]',
    citations_json TEXT DEFAULT '[]',
    tool_calls_json TEXT DEFAULT '[]',
    model_used TEXT DEFAULT '',
    handoff_from TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (thread_id) REFERENCES workspace_threads(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_ws_messages ON workspace_messages(thread_id, created_at);

CREATE TABLE IF NOT EXISTS knowledge_docs (
    id TEXT PRIMARY KEY,
    scope_type TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    source_type TEXT DEFAULT 'upload',
    source_ref TEXT DEFAULT '',
    mime_type TEXT DEFAULT 'text/plain',
    char_count INTEGER DEFAULT 0,
    chunk_count INTEGER DEFAULT 0,
    enabled INTEGER DEFAULT 1,
    storage_path TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kb_scope ON knowledge_docs(scope_type, scope_id);

CREATE TABLE IF NOT EXISTS knowledge_chunks (
    id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    scope_type TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    page_label TEXT DEFAULT '',
    content TEXT NOT NULL,
    FOREIGN KEY (doc_id) REFERENCES knowledge_docs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_doc ON knowledge_chunks(doc_id, chunk_index);

CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(
    id UNINDEXED,
    doc_id UNINDEXED,
    scope_type UNINDEXED,
    scope_id UNINDEXED,
    page_label UNINDEXED,
    content,
    content='knowledge_chunks',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS kb_chunks_ai AFTER INSERT ON knowledge_chunks BEGIN
    INSERT INTO knowledge_chunks_fts(rowid, id, doc_id, scope_type, scope_id, page_label, content)
    VALUES (new.rowid, new.id, new.doc_id, new.scope_type, new.scope_id, new.page_label, new.content);
END;

CREATE TRIGGER IF NOT EXISTS kb_chunks_ad AFTER DELETE ON knowledge_chunks BEGIN
    INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts, rowid, id, doc_id, scope_type, scope_id, page_label, content)
    VALUES ('delete', old.rowid, old.id, old.doc_id, old.scope_type, old.scope_id, old.page_label, old.content);
END;

CREATE TRIGGER IF NOT EXISTS kb_chunks_au AFTER UPDATE ON knowledge_chunks BEGIN
    INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts, rowid, id, doc_id, scope_type, scope_id, page_label, content)
    VALUES ('delete', old.rowid, old.id, old.doc_id, old.scope_type, old.scope_id, old.page_label, old.content);
    INSERT INTO knowledge_chunks_fts(rowid, id, doc_id, scope_type, scope_id, page_label, content)
    VALUES (new.rowid, new.id, new.doc_id, new.scope_type, new.scope_id, new.page_label, new.content);
END;
"""


class Database:
    """Async SQLite database wrapper with WAL + FTS5 initialization."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def _ensure_columns(
        self, table: str, columns: list[tuple[str, str]]
    ) -> None:
        rows = await self.fetchall(f"PRAGMA table_info({table})")
        existing = {str(r.get("name", "")) for r in rows}
        for col_name, col_spec in columns:
            if col_name not in existing:
                await self.conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN {col_name} {col_spec}"
                )

    async def connect(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA_SQL)
        await self._ensure_columns(
            "cron_jobs",
            [
                ("target_type", "TEXT NOT NULL DEFAULT 'bot'"),
                ("workflow_id", "TEXT DEFAULT ''"),
                ("workflow_inputs_json", "TEXT DEFAULT '{}'"),
            ],
        )
        await self._ensure_columns(
            "swarm_runs",
            [
                ("workflow_id", "TEXT DEFAULT ''"),
                ("dag_json", "TEXT DEFAULT ''"),
            ],
        )
        await self._ensure_columns(
            "swarm_tasks",
            [
                ("node_id", "TEXT DEFAULT ''"),
                ("depends_on_json", "TEXT DEFAULT '[]'"),
                ("step_type", "TEXT DEFAULT 'agent'"),
                ("tool_name", "TEXT DEFAULT ''"),
                ("tool_args_json", "TEXT DEFAULT '{}'"),
                ("model_policy", "TEXT DEFAULT ''"),
                ("condition_expr", "TEXT DEFAULT ''"),
                ("position_x", "REAL DEFAULT 0"),
                ("position_y", "REAL DEFAULT 0"),
            ],
        )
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
