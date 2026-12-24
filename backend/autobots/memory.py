"""Hermes-style persistent memory with SQLite FTS5 BM25 + optional local vector recall."""

from __future__ import annotations

import json
import math
import re
from typing import Any

from .db import Database, new_id, utc_now
from .llm_router import LLMRouter


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _sanitize_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]+", query)
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens[:12])


class MemoryManager:
    """Stores, searches, and compresses bot memories and conversation history."""

    def __init__(self, db: Database, router: LLMRouter | None = None) -> None:
        self.db = db
        self.router = router

    async def remember(
        self,
        bot_id: str,
        content: str,
        tags: str = "",
        importance: int = 5,
    ) -> dict[str, Any]:
        mid = new_id("mem")
        now = utc_now()
        emb_json = ""
        if self.router is not None:
            vec = await self.router.embed(content, task="document")
            if vec:
                emb_json = json.dumps(vec)
        await self.db.execute(
            """
            INSERT INTO memories (id, bot_id, content, tags, importance, embedding_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (mid, bot_id, content.strip(), tags.strip(), int(importance), emb_json, now),
        )
        return {
            "id": mid,
            "bot_id": bot_id,
            "content": content.strip(),
            "tags": tags.strip(),
            "importance": int(importance),
            "created_at": now,
        }

    async def recall(
        self,
        bot_id: str | None,
        query: str,
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        fts_q = _sanitize_fts_query(query)
        candidates: dict[str, dict[str, Any]] = {}
        scope_filter = "AND (m.bot_id = ? OR m.bot_id = 'shared')" if bot_id else ""
        plain_filter = "WHERE (bot_id = ? OR bot_id = 'shared')" if bot_id else ""
        bot_params: tuple[Any, ...] = (bot_id,) if bot_id else ()

        if fts_q:
            rows = await self.db.fetchall(
                f"""
                SELECT m.id, m.bot_id, m.content, m.tags, m.importance, m.embedding_json, m.created_at,
                       bm25(memories_fts) AS rank
                FROM memories_fts
                JOIN memories m ON m.rowid = memories_fts.rowid
                WHERE memories_fts MATCH ? {scope_filter}
                ORDER BY rank ASC
                LIMIT ?
                """,
                (fts_q, *bot_params, limit * 2),
            )
            for idx, r in enumerate(rows):
                r["score"] = max(0.1, 1.0 - idx * 0.08) + (r.get("importance", 5) * 0.02)
                candidates[r["id"]] = r

        # Optional vector similarity boost if embeddings exist
        query_vec = await self.router.embed(query, task="query") if self.router is not None else None
        if query_vec:
            vec_where = (
                "WHERE (bot_id = ? OR bot_id = 'shared') AND embedding_json != ''"
                if bot_id
                else "WHERE embedding_json != ''"
            )
            vec_rows = await self.db.fetchall(
                f"""
                SELECT id, bot_id, content, tags, importance, embedding_json, created_at
                FROM memories
                {vec_where}
                ORDER BY created_at DESC LIMIT 100
                """,
                bot_params,
            )
            for r in vec_rows:
                try:
                    vec = json.loads(r["embedding_json"])
                    sim = _cosine_similarity(query_vec, vec)
                    if sim > 0.25:
                        existing = candidates.get(r["id"], dict(r))
                        existing["score"] = existing.get("score", 0.0) + sim * 1.5
                        candidates[r["id"]] = existing
                except Exception:
                    continue

        if not candidates:
            recent = await self.db.fetchall(
                f"""
                SELECT id, bot_id, content, tags, importance, created_at
                FROM memories
                {plain_filter}
                ORDER BY importance DESC, created_at DESC
                LIMIT ?
                """,
                (*bot_params, limit),
            )
            return recent

        ranked = sorted(candidates.values(), key=lambda x: x.get("score", 0.0), reverse=True)
        for r in ranked:
            r.pop("embedding_json", None)
        return ranked[:limit]

    async def list_memories(self, bot_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if bot_id:
            return await self.db.fetchall(
                """
                SELECT id, bot_id, content, tags, importance, created_at
                FROM memories WHERE bot_id = ? ORDER BY created_at DESC LIMIT ?
                """,
                (bot_id, limit),
            )
        return await self.db.fetchall(
            """
            SELECT id, bot_id, content, tags, importance, created_at
            FROM memories ORDER BY created_at DESC LIMIT ?
            """,
            (limit,),
        )

    async def delete_memory(self, memory_id: str) -> None:
        await self.db.execute("DELETE FROM memories WHERE id = ?", (memory_id,))

    async def compress_history(
        self,
        bot_id: str,
        messages: list[dict[str, Any]],
        max_keep: int = 16,
        policy: str = "auto",
    ) -> list[dict[str, Any]]:
        """Keep recent messages verbatim and summarize older overflow when long."""
        if len(messages) <= max_keep:
            return messages
        older = messages[:-max_keep]
        recent = messages[-max_keep:]
        snippet = "\n".join(
            f"{m['role']}: {str(m.get('content', ''))[:300]}" for m in older[-20:]
        )
        summary_text = f"[Compressed context from {len(older)} earlier turns]\n{snippet[:2000]}"
        if self.router is not None:
            try:
                resp = await self.router.chat(
                    messages=[
                        {
                            "role": "system",
                            "content": "Summarize these earlier conversation turns into 4 concise bullet points preserving key facts, decisions, and pending items.",
                        },
                        {"role": "user", "content": snippet[:4000]},
                    ],
                    policy=policy,
                    is_heartbeat=True,
                    max_tokens=256,
                )
                if resp.text:
                    summary_text = f"[Earlier conversation summary]\n{resp.text}"
            except Exception:
                pass
        return [{"role": "system", "content": summary_text}, *recent]
