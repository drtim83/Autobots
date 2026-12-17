"""Proactive local-LLM Heartbeat loop & Hermes-style Cron scheduler."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from croniter import croniter

from .agent_loop import AgentRunner
from .bot_registry import BotRegistry
from .config import ConfigManager
from .db import Database, new_id, utc_now
from .gmail_watcher import GmailWatcher
from .llama_manager import LlamaManager
from .ws_hub import WSHub


class ProactiveScheduler:
    """Runs periodic local-LLM heartbeats, scheduled cron jobs, and Gmail alerts."""

    def __init__(
        self,
        db: Database,
        bots: BotRegistry,
        runner: AgentRunner,
        llama_mgr: LlamaManager,
        ws_hub: WSHub,
        cfg_mgr: ConfigManager | None = None,
        gmail_watcher: GmailWatcher | None = None,
    ) -> None:
        self.db = db
        self.bots = bots
        self.runner = runner
        self.llama_mgr = llama_mgr
        self.ws_hub = ws_hub
        self.cfg_mgr = cfg_mgr
        self.gmail_watcher = gmail_watcher
        self._task: asyncio.Task[Any] | None = None
        self._last_heartbeat: dict[str, datetime] = {}
        self._last_gmail_poll: datetime | None = None
        self._notify_cb: Callable[[str, str], Awaitable[None]] | None = None

    def set_notifier(self, fn: Callable[[str, str], Awaitable[None]] | None) -> None:
        self._notify_cb = fn

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                await self._tick_cron()
                await self._tick_heartbeats()
                await self._tick_gmail_watcher()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await asyncio.sleep(30)

    async def _tick_gmail_watcher(self) -> None:
        if self.cfg_mgr is None or self.gmail_watcher is None:
            return
        cfg = self.cfg_mgr.config
        if not cfg.gmail_watcher_enabled:
            return
        now = datetime.now(timezone.utc)
        mins = max(2, int(cfg.gmail_poll_minutes or 15))
        if self._last_gmail_poll and (now - self._last_gmail_poll).total_seconds() < mins * 60:
            return
        self._last_gmail_poll = now
        try:
            alerts = await self.gmail_watcher.poll_new_recruiter_alerts()
        except Exception:
            return
        for item in alerts[:5]:
            tags = ",".join(item.get("tags") or []) or "recruiter"
            msg = (
                f"📩 *New Gmail Alert [{tags}]*\n"
                f"From: {item.get('from')}\n"
                f"Subject: {item.get('subject')}\n"
                f"{item.get('snippet', '')[:260]}"
            )
            await self.ws_hub.broadcast("gmail_alert", item)
            if self._notify_cb:
                await self._notify_cb("bumblebee", msg)

    async def _tick_heartbeats(self) -> None:
        now = datetime.now(timezone.utc)
        for bot in self.bots.list_bots():
            mins = int(bot.get("heartbeat_minutes") or 0)
            if not bot.get("active") or mins <= 0:
                continue
            last = self._last_heartbeat.get(bot["id"])
            if last and (now - last).total_seconds() < mins * 60:
                continue
            # Prefer running heartbeats only when local llama-server is up (or if policy isn't local)
            if bot.get("model_policy") == "local" and not await self.llama_mgr.is_healthy():
                continue
            self._last_heartbeat[bot["id"]] = now
            hb_md = (bot.get("files") or {}).get("HEARTBEAT.md", "").strip()
            if not hb_md:
                continue
            prompt = (
                "Proactive Heartbeat Check. Review your HEARTBEAT.md checklist below:\n"
                f"{hb_md}\n\n"
                "If nothing needs the user's attention, reply strictly with HEARTBEAT_OK."
            )
            try:
                res = await self.runner.run_turn(
                    bot_id=bot["id"],
                    user_message=prompt,
                    channel="heartbeat",
                    external_ref=f"hb:{bot['id']}",
                    is_heartbeat=True,
                    max_iterations=2,
                )
                txt = (res.get("text") or "").strip()
                if txt and not txt.upper().startswith("HEARTBEAT_OK"):
                    msg = f"🔔 *Heartbeat Alert from @{bot['id']}*:\n{txt}"
                    await self.ws_hub.broadcast("heartbeat_alert", {"bot_id": bot["id"], "text": txt})
                    if self._notify_cb:
                        await self._notify_cb(bot["id"], msg)
            except Exception:
                pass

    async def _tick_cron(self) -> None:
        now = datetime.now(timezone.utc)
        jobs = await self.db.fetchall("SELECT * FROM cron_jobs WHERE enabled = 1")
        for job in jobs:
            next_at = job.get("next_run_at") or ""
            if not next_at:
                try:
                    nxt = croniter(job["cron_expr"], now).get_next(datetime).isoformat()
                    await self.db.execute(
                        "UPDATE cron_jobs SET next_run_at = ? WHERE id = ?", (nxt, job["id"])
                    )
                except Exception:
                    continue
                continue
            try:
                due_dt = datetime.fromisoformat(next_at)
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=timezone.utc)
                if now >= due_dt:
                    await self.run_job_now(job["id"])
            except Exception:
                continue

    async def run_job_now(self, job_id: str) -> dict[str, Any]:
        job = await self.db.fetchone("SELECT * FROM cron_jobs WHERE id = ?", (job_id,))
        if not job:
            raise KeyError(f"Cron job '{job_id}' not found.")
        now = datetime.now(timezone.utc)
        try:
            nxt = croniter(job["cron_expr"], now).get_next(datetime).isoformat()
        except Exception:
            nxt = ""
        if self._notify_cb:
            await self._notify_cb(
                job["bot_id"],
                f"▶️ Cron started: '{job['name']}' (@{job['bot_id']})",
            )
        try:
            res = await self.runner.run_turn(
                bot_id=job["bot_id"],
                user_message=f"[Scheduled Cron: {job['name']}]\n{job['prompt']}",
                channel="cron",
                external_ref=f"cron:{job_id}",
            )
        except Exception as exc:
            err_txt = f"Error: {exc}"
            await self.db.execute(
                "UPDATE cron_jobs SET last_run_at = ?, next_run_at = ?, last_result = ? WHERE id = ?",
                (utc_now(), nxt, err_txt[:2000], job_id),
            )
            if self._notify_cb:
                await self._notify_cb(
                    job["bot_id"],
                    f"❌ Cron failed: '{job['name']}' (@{job['bot_id']})\n\n{exc}",
                )
            return {"job_id": job_id, "result": err_txt}

        txt = (res.get("text") or "").strip()
        await self.db.execute(
            "UPDATE cron_jobs SET last_run_at = ?, next_run_at = ?, last_result = ? WHERE id = ?",
            (utc_now(), nxt, txt[:2000], job_id),
        )
        if self._notify_cb:
            await self._notify_cb(
                job["bot_id"],
                f"✅ Cron finished: '{job['name']}' (@{job['bot_id']})\n\n{txt or '(no output)'}",
            )
        return {"job_id": job_id, "result": txt}

    async def list_jobs(self) -> list[dict[str, Any]]:
        return await self.db.fetchall("SELECT * FROM cron_jobs ORDER BY created_at DESC")

    async def create_job(self, bot_id: str, name: str, cron_expr: str, prompt: str) -> dict[str, Any]:
        if not croniter.is_valid(cron_expr):
            raise ValueError(f"Invalid 5-field cron expression: '{cron_expr}'")
        jid = new_id("cron")
        now = datetime.now(timezone.utc)
        nxt = croniter(cron_expr, now).get_next(datetime).isoformat()
        await self.db.execute(
            """
            INSERT INTO cron_jobs (id, bot_id, name, cron_expr, prompt, enabled, last_run_at, next_run_at, last_result, created_at)
            VALUES (?, ?, ?, ?, ?, 1, '', ?, '', ?)
            """,
            (jid, bot_id, name.strip(), cron_expr.strip(), prompt.strip(), nxt, utc_now()),
        )
        return await self.db.fetchone("SELECT * FROM cron_jobs WHERE id = ?", (jid,))  # type: ignore[return-value]

    async def toggle_job(self, job_id: str, enabled: bool) -> dict[str, Any]:
        await self.db.execute(
            "UPDATE cron_jobs SET enabled = ? WHERE id = ?", (1 if enabled else 0, job_id)
        )
        row = await self.db.fetchone("SELECT * FROM cron_jobs WHERE id = ?", (job_id,))
        if not row:
            raise KeyError(f"Cron job '{job_id}' not found.")
        return row

    async def delete_job(self, job_id: str) -> None:
        await self.db.execute("DELETE FROM cron_jobs WHERE id = ?", (job_id,))
