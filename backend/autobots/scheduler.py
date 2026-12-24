"""Proactive local-LLM Heartbeat loop & Hermes-style Cron scheduler."""

from __future__ import annotations

import asyncio
import json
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
        swarm: Any = None,
    ) -> None:
        self.db = db
        self.bots = bots
        self.runner = runner
        self.llama_mgr = llama_mgr
        self.ws_hub = ws_hub
        self.cfg_mgr = cfg_mgr
        self.gmail_watcher = gmail_watcher
        self.swarm = swarm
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

        if job.get("target_type") == "swarm_workflow" and job.get("workflow_id"):
            if self.swarm is None:
                err_txt = "Swarm orchestrator is not attached to scheduler."
                await self.db.execute(
                    "UPDATE cron_jobs SET last_run_at = ?, next_run_at = ?, last_result = ? WHERE id = ?",
                    (utc_now(), nxt, err_txt, job_id),
                )
                return {"job_id": job_id, "result": err_txt}
            try:
                run = await self.swarm.start_dag_workflow(
                    workflow_id=job["workflow_id"],
                    goal=(job.get("prompt") or job["name"]).strip(),
                    source_channel="cron",
                )
                msg = f"Triggered Swarm DAG run {run['id']}"
                await self.db.execute(
                    "UPDATE cron_jobs SET last_run_at = ?, next_run_at = ?, last_result = ? WHERE id = ?",
                    (utc_now(), nxt, msg, job_id),
                )
                await self.ws_hub.broadcast("cron_updated", {"job_id": job_id, "run_id": run["id"]})
                return {"job_id": job_id, "run_id": run["id"], "result": msg}
            except Exception as exc:
                err_txt = f"Error: {exc}"
                await self.db.execute(
                    "UPDATE cron_jobs SET last_run_at = ?, next_run_at = ?, last_result = ? WHERE id = ?",
                    (utc_now(), nxt, err_txt[:2000], job_id),
                )
                if self._notify_cb:
                    await self._notify_cb(
                        job.get("bot_id") or "optimus",
                        f"❌ Scheduled Swarm DAG failed: '{job['name']}'\n\n{exc}",
                    )
                await self.ws_hub.broadcast("cron_updated", {"job_id": job_id})
                return {"job_id": job_id, "result": err_txt}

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
            await self.ws_hub.broadcast("cron_updated", {"job_id": job_id})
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
        await self.ws_hub.broadcast("cron_updated", {"job_id": job_id})
        return {"job_id": job_id, "result": txt}

    async def list_jobs(self, workflow_id: str | None = None) -> list[dict[str, Any]]:
        if workflow_id:
            return await self.db.fetchall(
                "SELECT * FROM cron_jobs WHERE target_type = 'swarm_workflow' AND workflow_id = ? ORDER BY created_at DESC",
                (workflow_id,),
            )
        return await self.db.fetchall("SELECT * FROM cron_jobs ORDER BY created_at DESC")

    async def create_job(
        self,
        bot_id: str,
        name: str,
        cron_expr: str,
        prompt: str,
        target_type: str = "bot",
        workflow_id: str = "",
        workflow_inputs: dict[str, Any] | None = None,
        enabled: bool = True,
    ) -> dict[str, Any]:
        if not croniter.is_valid(cron_expr):
            raise ValueError(f"Invalid 5-field cron expression: '{cron_expr}'")
        clean_target = (target_type or "bot").strip().lower()
        if clean_target not in ("bot", "swarm_workflow"):
            raise ValueError(f"Invalid target_type '{target_type}'. Expected 'bot' or 'swarm_workflow'.")
        clean_wf_id = (workflow_id or "").strip()
        clean_bot_id = (bot_id or "optimus").strip() or "optimus"
        if clean_target == "swarm_workflow":
            if not clean_wf_id:
                raise ValueError("workflow_id is required when target_type is 'swarm_workflow'.")
            if self.swarm is not None:
                wf = await self.swarm.get_workflow(clean_wf_id)
                if not wf:
                    raise ValueError(f"Swarm workflow '{clean_wf_id}' not found.")
                if not bot_id:
                    clean_bot_id = wf.get("coordinator_bot_id") or "optimus"
        jid = new_id("cron")
        now = datetime.now(timezone.utc)
        nxt = croniter(cron_expr, now).get_next(datetime).isoformat()
        await self.db.execute(
            """
            INSERT INTO cron_jobs (
                id, bot_id, name, cron_expr, prompt, enabled,
                last_run_at, next_run_at, last_result,
                target_type, workflow_id, workflow_inputs_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, '', ?, '', ?, ?, ?, ?)
            """,
            (
                jid,
                clean_bot_id,
                name.strip(),
                cron_expr.strip(),
                (prompt or "").strip(),
                1 if enabled else 0,
                nxt,
                clean_target,
                clean_wf_id,
                json.dumps(workflow_inputs or {}),
                utc_now(),
            ),
        )
        await self.ws_hub.broadcast("cron_updated", {"job_id": jid})
        return await self.db.fetchone("SELECT * FROM cron_jobs WHERE id = ?", (jid,))  # type: ignore[return-value]

    async def update_job(self, job_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        existing = await self.db.fetchone("SELECT * FROM cron_jobs WHERE id = ?", (job_id,))
        if not existing:
            raise KeyError(f"Cron job '{job_id}' not found.")

        name = str(patch.get("name") if patch.get("name") is not None else existing["name"]).strip()
        cron_expr = str(
            patch.get("cron_expr") if patch.get("cron_expr") is not None else existing["cron_expr"]
        ).strip()
        if not croniter.is_valid(cron_expr):
            raise ValueError(f"Invalid 5-field cron expression: '{cron_expr}'")

        target_type = str(
            patch.get("target_type")
            if patch.get("target_type") is not None
            else (existing.get("target_type") or "bot")
        ).strip().lower()
        if target_type not in ("bot", "swarm_workflow"):
            raise ValueError(f"Invalid target_type '{target_type}'.")

        workflow_id = str(
            patch.get("workflow_id")
            if patch.get("workflow_id") is not None
            else (existing.get("workflow_id") or "")
        ).strip()
        if target_type == "swarm_workflow":
            if not workflow_id:
                raise ValueError("workflow_id is required when target_type is 'swarm_workflow'.")
            if self.swarm is not None:
                wf = await self.swarm.get_workflow(workflow_id)
                if not wf:
                    raise ValueError(f"Swarm workflow '{workflow_id}' not found.")

        bot_id = str(
            patch.get("bot_id") if patch.get("bot_id") is not None else existing["bot_id"]
        ).strip() or "optimus"
        prompt = str(
            patch.get("prompt") if patch.get("prompt") is not None else existing["prompt"]
        ).strip()
        enabled_val = (
            bool(patch["enabled"])
            if patch.get("enabled") is not None
            else bool(existing.get("enabled", 1))
        )
        wf_inputs_json = (
            json.dumps(patch["workflow_inputs"])
            if patch.get("workflow_inputs") is not None
            else (existing.get("workflow_inputs_json") or "{}")
        )

        now = datetime.now(timezone.utc)
        next_run_at = existing.get("next_run_at") or ""
        cron_changed = cron_expr != existing["cron_expr"]
        re_enabled = enabled_val and not bool(existing.get("enabled", 1))
        needs_recompute = cron_changed or not next_run_at
        if not needs_recompute and re_enabled:
            try:
                due_dt = datetime.fromisoformat(next_run_at)
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=timezone.utc)
                if due_dt <= now:
                    needs_recompute = True
            except Exception:
                needs_recompute = True
        if needs_recompute:
            next_run_at = croniter(cron_expr, now).get_next(datetime).isoformat()

        await self.db.execute(
            """
            UPDATE cron_jobs
            SET bot_id = ?, name = ?, cron_expr = ?, prompt = ?, enabled = ?,
                next_run_at = ?, target_type = ?, workflow_id = ?, workflow_inputs_json = ?
            WHERE id = ?
            """,
            (
                bot_id,
                name,
                cron_expr,
                prompt,
                1 if enabled_val else 0,
                next_run_at,
                target_type,
                workflow_id,
                wf_inputs_json,
                job_id,
            ),
        )
        await self.ws_hub.broadcast("cron_updated", {"job_id": job_id})
        row = await self.db.fetchone("SELECT * FROM cron_jobs WHERE id = ?", (job_id,))
        return row  # type: ignore[return-value]

    async def toggle_job(self, job_id: str, enabled: bool) -> dict[str, Any]:
        return await self.update_job(job_id, {"enabled": enabled})

    async def delete_job(self, job_id: str) -> None:
        await self.db.execute("DELETE FROM cron_jobs WHERE id = ?", (job_id,))
        await self.ws_hub.broadcast("cron_updated", {"job_id": job_id, "deleted": True})
