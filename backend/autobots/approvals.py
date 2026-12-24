"""Human-in-the-loop approval manager (synced across Web UI and Telegram)."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable, Awaitable

from .db import Database, new_id, utc_now
from .ws_hub import WSHub


class ApprovalManager:
    """Tracks risky tool approvals and wakes awaiting tool calls when resolved."""

    def __init__(self, db: Database, ws_hub: WSHub) -> None:
        self.db = db
        self.ws_hub = ws_hub
        self._waiters: dict[str, asyncio.Future[bool]] = {}
        self._telegram_notifier: Callable[[dict[str, Any]], Awaitable[None]] | None = None

    def set_telegram_notifier(
        self, fn: Callable[[dict[str, Any]], Awaitable[None]] | None
    ) -> None:
        self._telegram_notifier = fn

    async def request_approval(
        self,
        bot_id: str,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        reason: str,
        timeout_seconds: float = 300.0,
    ) -> bool:
        aid = new_id("apr")
        now = utc_now()
        args_json = json.dumps(arguments, indent=2, default=str)[:3000]
        record = {
            "id": aid,
            "bot_id": bot_id,
            "session_id": session_id,
            "tool_name": tool_name,
            "arguments_json": args_json,
            "reason": reason,
            "status": "pending",
            "resolved_by": "",
            "created_at": now,
            "resolved_at": "",
        }
        await self.db.execute(
            """
            INSERT INTO approvals (id, bot_id, session_id, tool_name, arguments_json, reason, status, resolved_by, created_at, resolved_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', '', ?, '')
            """,
            (aid, bot_id, session_id, tool_name, args_json, reason, now),
        )
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        self._waiters[aid] = fut

        await self.ws_hub.broadcast("approval_requested", record)
        if self._telegram_notifier is not None:
            try:
                await self._telegram_notifier(record)
            except Exception:
                pass

        try:
            return await asyncio.wait_for(fut, timeout=timeout_seconds)
        except asyncio.TimeoutError:
            await self.db.execute(
                "UPDATE approvals SET status = 'expired', resolved_at = ? WHERE id = ? AND status = 'pending'",
                (utc_now(), aid),
            )
            await self.ws_hub.broadcast("approval_resolved", {"id": aid, "status": "expired"})
            return False
        finally:
            self._waiters.pop(aid, None)

    async def resolve(self, approval_id: str, approved: bool, resolved_by: str = "web") -> dict[str, Any]:
        status = "approved" if approved else "denied"
        now = utc_now()
        row = await self.db.fetchone("SELECT * FROM approvals WHERE id = ?", (approval_id,))
        if not row:
            raise KeyError(f"Approval '{approval_id}' not found.")
        if row.get("status") != "pending":
            return row
        await self.db.execute(
            "UPDATE approvals SET status = ?, resolved_by = ?, resolved_at = ? WHERE id = ? AND status = 'pending'",
            (status, resolved_by, now, approval_id),
        )
        updated = await self.db.fetchone("SELECT * FROM approvals WHERE id = ?", (approval_id,))
        fut = self._waiters.get(approval_id)
        if fut and not fut.done() and updated and updated.get("status") == status:
            fut.set_result(approved)
        await self.ws_hub.broadcast("approval_resolved", updated or {"id": approval_id, "status": status})
        return updated or {"id": approval_id, "status": status}

    async def list_approvals(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if status:
            return await self.db.fetchall(
                "SELECT * FROM approvals WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (status, limit),
            )
        return await self.db.fetchall(
            "SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?", (limit,)
        )
