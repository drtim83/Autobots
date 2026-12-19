"""Multi-agent /swarm orchestrator with shared SQLite Swarm Board and 8 GB M2 safety."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable

from .agent_loop import AgentRunner
from .bot_registry import BotRegistry
from .db import Database, new_id, utc_now
from .library.curated_tools import ToolExecutionContext
from .llm_router import LLMRouter
from .ws_hub import WSHub


JOB_HUNT_TRIGGER_PHRASES = {
    "job hunt",
    "run job hunt",
    "apply linkedin",
    "apply external",
    "external job hunt",
    "3rd party apply",
    "/jobhunt",
}


def is_job_hunt_trigger(text: str) -> bool:
    """Return True when a user message is a 1-trigger-word/phrase launch for the Job Hunt Swarm."""
    cleaned = re.sub(r"^\s*@[a-zA-Z0-9_-]+\s+", "", (text or "").strip()).strip().lower()
    cleaned = re.sub(r"[.!?,]+$", "", cleaned).strip()
    return cleaned in JOB_HUNT_TRIGGER_PHRASES


LOCAL_SWARM_META: dict[str, dict[str, str]] = {
    "briefing": {
        "bot": "ratchet",
        "title": "Executive Morning Briefing Swarm",
        "emoji": "☀️",
    },
    "prep": {
        "bot": "perceptor",
        "title": "Interview & Company Dossier Swarm",
        "emoji": "🔎",
    },
    "ops": {
        "bot": "ironhide",
        "title": "Safe Mac & Cloud Ops Watchdog Swarm",
        "emoji": "🛡️",
    },
    "watch": {
        "bot": "browser-agent",
        "title": "Harnessed Browser Monitor Swarm",
        "emoji": "🌐",
    },
    "review": {
        "bot": "hound",
        "title": "Document / RFP Reviewer Swarm",
        "emoji": "📄",
    },
    "kb": {
        "bot": "hound",
        "title": "Local Knowledge Base Swarm",
        "emoji": "📚",
    },
}


def match_local_swarm_trigger(text: str) -> tuple[str, str] | None:
    """Return (kind, arg) for 1-trigger local-LLM Swarm launches, else None."""
    raw = re.sub(r"^\s*@[a-zA-Z0-9_-]+\s+", "", (text or "").strip()).strip()
    raw = re.sub(r"[.!?,]+$", "", raw).strip()
    if not raw:
        return None
    low = raw.lower()

    if low in ("briefing", "morning brief", "morning briefing", "/brief"):
        return ("briefing", "")

    if low in ("ops check", "health check", "watchdog", "/ops"):
        return ("ops", "")

    for prefix in ("prep ", "dossier ", "/prep "):
        if low.startswith(prefix):
            arg = raw[len(prefix):].strip()
            if arg:
                return ("prep", arg)

    for prefix in ("watch ", "/watch "):
        if low.startswith(prefix):
            arg = raw[len(prefix):].strip()
            if arg:
                return ("watch", arg)

    if low in ("monitor list", "/watch list"):
        return ("watch", "list")
    if low in ("monitor run", "/watch run"):
        return ("watch", "run")
    for prefix in ("monitor add ", "monitor remove "):
        if low.startswith(prefix):
            return ("watch", raw[len("monitor "):].strip())

    for prefix in ("review doc ", "review pdf ", "rfp ", "/review "):
        if low.startswith(prefix):
            arg = raw[len(prefix):].strip()
            if arg:
                return ("review", arg)

    # Plain-English Knowledge Base requests (e.g. "index all the documents in my mac downloads folder")
    if re.match(
        r"^(please\s+|can you\s+|pls\s+)?(re-?)?(index|ingest|learn|embed|scan)\s+(all\s+)?(of\s+)?(the\s+)?(my\s+)?"
        r"(documents?|docs|files|pdfs?|papers)?\s*(in|from|on)?\s*(the\s+)?(my\s+)?(mac\s+|macbook\s+)?downloads?(\s+folder)?$",
        low,
    ):
        verb = "reindex" if re.search(r"\bre-?(index|ingest|learn|embed|scan)", low) else "index"
        return ("kb", f"{verb} downloads")
    m_ask = re.match(r"^(ask|search)\s+(my\s+)?(kb|knowledge base|documents|docs)\s*[:,-]?\s+(.+)$", raw, re.I)
    if m_ask:
        return ("kb", f"ask {m_ask.group(4).strip()}")

    if low in ("kb list", "/kb list", "kb"):
        return ("kb", "list")
    for prefix in ("kb ", "/kb "):
        if low.startswith(prefix):
            arg = raw[len(prefix):].strip()
            if arg:
                return ("kb", arg)

    return None


class SwarmOrchestrator:
    """Coordinates a lead Coordinator bot and specialist Worker bots on a shared board."""

    def __init__(
        self,
        db: Database,
        bots: BotRegistry,
        runner: AgentRunner,
        router: LLMRouter,
        ws_hub: WSHub,
    ) -> None:
        self.db = db
        self.bots = bots
        self.runner = runner
        self.router = router
        self.ws_hub = ws_hub
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}
        self._start_cb: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        self._completion_cb: Callable[[dict[str, Any]], Awaitable[None]] | None = None

    def set_start_callback(
        self, fn: Callable[[dict[str, Any]], Awaitable[None]] | None
    ) -> None:
        self._start_cb = fn

    def set_completion_callback(
        self, fn: Callable[[dict[str, Any]], Awaitable[None]] | None
    ) -> None:
        self._completion_cb = fn

    async def _post_board(self, run_id: str, sender: str, kind: str, content: str) -> None:
        now = utc_now()
        mid = new_id("smsg")
        await self.db.execute(
            """
            INSERT INTO swarm_messages (id, run_id, sender, kind, content, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (mid, run_id, sender, kind, content, now),
        )
        await self.ws_hub.broadcast(
            "swarm_message",
            {
                "id": mid,
                "run_id": run_id,
                "sender": sender,
                "kind": kind,
                "content": content,
                "created_at": now,
            },
        )

    async def list_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM swarm_runs ORDER BY created_at DESC LIMIT ?", (limit,)
        )

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        run = await self.db.fetchone("SELECT * FROM swarm_runs WHERE id = ?", (run_id,))
        if not run:
            return None
        tasks = await self.db.fetchall(
            "SELECT * FROM swarm_tasks WHERE run_id = ? ORDER BY created_at ASC", (run_id,)
        )
        msgs = await self.db.fetchall(
            "SELECT * FROM swarm_messages WHERE run_id = ? ORDER BY created_at ASC", (run_id,)
        )
        return {**run, "tasks": tasks, "messages": msgs}

    async def start_swarm(
        self,
        goal: str,
        coordinator_bot_id: str = "optimus",
        worker_bot_ids: list[str] | None = None,
        max_steps: int = 12,
        source_channel: str = "web",
        source_chat_id: str = "",
    ) -> dict[str, Any]:
        all_bots = self.bots.list_bots()
        if not self.bots.get_bot(coordinator_bot_id):
            coordinator_bot_id = all_bots[0]["id"] if all_bots else "optimus"

        workers = [
            b["id"]
            for b in all_bots
            if b["active"]
            and b["id"] != coordinator_bot_id
            and (not worker_bot_ids or b["id"] in worker_bot_ids)
        ][:4]
        if not workers:
            workers = [coordinator_bot_id]

        run_id = new_id("swarm")
        now = utc_now()
        await self.db.execute(
            """
            INSERT INTO swarm_runs (id, goal, coordinator_bot_id, status, max_steps, max_workers, final_summary, source_channel, source_chat_id, created_at, completed_at)
            VALUES (?, ?, ?, 'running', ?, ?, '', ?, ?, ?, '')
            """,
            (
                run_id,
                goal,
                coordinator_bot_id,
                max_steps,
                len(workers),
                source_channel,
                source_chat_id,
                now,
            ),
        )
        await self._post_board(
            run_id,
            "system",
            "launch",
            f"Swarm launched by {source_channel}. Coordinator: @{coordinator_bot_id} | Workers: {', '.join('@'+w for w in workers)}\nGoal: {goal}",
        )
        await self.ws_hub.broadcast("swarm_updated", {"run_id": run_id, "status": "running"})

        task = asyncio.create_task(
            self._execute_swarm(run_id, goal, coordinator_bot_id, workers, max_steps)
        )
        self._active_tasks[run_id] = task
        run_obj = await self.get_run(run_id)
        if self._start_cb is not None and run_obj:
            await self._start_cb(run_obj)
        return run_obj  # type: ignore[return-value]

    async def stop_swarm(self, run_id: str) -> dict[str, Any]:
        task = self._active_tasks.get(run_id)
        if task and not task.done():
            task.cancel()
        await self.db.execute(
            "UPDATE swarm_runs SET status = 'stopped', completed_at = ? WHERE id = ?",
            (utc_now(), run_id),
        )
        await self._post_board(run_id, "system", "stopped", "Swarm stopped by user.")
        await self.ws_hub.broadcast("swarm_updated", {"run_id": run_id, "status": "stopped"})
        run = await self.get_run(run_id)
        if not run:
            raise KeyError(f"Swarm run '{run_id}' not found.")
        return run

    async def _plan_subtasks(
        self,
        goal: str,
        coordinator_id: str,
        workers: list[str],
    ) -> list[dict[str, str]]:
        roster_lines = []
        for wid in workers:
            b = self.bots.get_bot(wid)
            if b:
                roster_lines.append(f"- {wid}: {b['role']} ({b['description']})")
        roster_text = "\n".join(roster_lines)

        coord = self.bots.get_bot(coordinator_id) or {"model_policy": "auto", "gemini_tier": "pro"}
        prompt = f"""Break the following Swarm Goal into 2 to {min(4, max(2, len(workers)))} concrete, non-overlapping specialist tasks.
Available workers:
{roster_text}

Return ONLY valid JSON array of objects with keys:
- "worker_bot_id": one of {workers}
- "role": short task title
- "instruction": clear self-contained assignment and expected output

Goal: {goal}"""
        try:
            resp = await self.router.chat(
                messages=[
                    {"role": "system", "content": "You are a Swarm Coordinator. Return ONLY a JSON array."},
                    {"role": "user", "content": prompt},
                ],
                policy=coord.get("model_policy", "auto"),
                gemini_tier=coord.get("gemini_tier", "pro"),
            )
            m = re.search(r"\[.*\]", resp.text, re.DOTALL)
            if m:
                arr = json.loads(m.group(0))
                cleaned = []
                for item in arr:
                    wid = str(item.get("worker_bot_id", workers[0]))
                    if wid not in workers:
                        wid = workers[0]
                    cleaned.append(
                        {
                            "worker_bot_id": wid,
                            "role": str(item.get("role") or "Specialist Task"),
                            "instruction": str(item.get("instruction") or goal),
                        }
                    )
                if cleaned:
                    return cleaned
        except Exception:
            pass

        # Deterministic fallback if planning LLM unavailable
        return [
            {
                "worker_bot_id": wid,
                "role": f"Specialist contribution ({wid})",
                "instruction": f"Address the following goal from your specialist perspective: {goal}",
            }
            for wid in workers[:3]
        ]

    async def _execute_swarm(
        self,
        run_id: str,
        goal: str,
        coordinator_id: str,
        workers: list[str],
        max_steps: int,
    ) -> None:
        try:
            plan = await self._plan_subtasks(goal, coordinator_id, workers)
            task_records: list[dict[str, Any]] = []
            for item in plan:
                tid = new_id("stask")
                now = utc_now()
                await self.db.execute(
                    """
                    INSERT INTO swarm_tasks (id, run_id, worker_bot_id, role, instruction, status, result, model_used, created_at, completed_at)
                    VALUES (?, ?, ?, ?, ?, 'pending', '', '', ?, '')
                    """,
                    (tid, run_id, item["worker_bot_id"], item["role"], item["instruction"], now),
                )
                task_records.append({"id": tid, **item})

            await self._post_board(
                run_id,
                coordinator_id,
                "plan",
                "Dispatched tasks:\n"
                + "\n".join(f"• @{t['worker_bot_id']} — {t['role']}" for t in task_records),
            )
            await self.ws_hub.broadcast("swarm_updated", {"run_id": run_id, "status": "running"})

            async def _run_worker(t: dict[str, Any]) -> dict[str, Any]:
                await self.db.execute(
                    "UPDATE swarm_tasks SET status = 'running' WHERE id = ?", (t["id"],)
                )
                await self.ws_hub.broadcast(
                    "swarm_task_updated",
                    {"run_id": run_id, "task_id": t["id"], "status": "running"},
                )
                worker_prompt = (
                    f"[SWARM MISSION: {goal}]\n"
                    f"Your assigned role: {t['role']}\n"
                    f"Task:\n{t['instruction']}\n\n"
                    f"Provide a thorough, concise result ready for the Coordinator to synthesize."
                )
                try:
                    res = await self.runner.run_turn(
                        bot_id=t["worker_bot_id"],
                        user_message=worker_prompt,
                        channel="swarm",
                        external_ref=f"{run_id}:{t['id']}",
                        swarm_run_id=run_id,
                        max_iterations=min(6, max_steps),
                    )
                    await self.db.execute(
                        "UPDATE swarm_tasks SET status = 'completed', result = ?, model_used = ?, completed_at = ? WHERE id = ?",
                        (res["text"], res["model_used"], utc_now(), t["id"]),
                    )
                    await self._post_board(
                        run_id,
                        t["worker_bot_id"],
                        "result",
                        f"**{t['role']}** ({res['model_used']}):\n{res['text']}",
                    )
                    return {**t, "status": "completed", "result": res["text"]}
                except Exception as exc:
                    err = f"Worker failed: {exc}"
                    await self.db.execute(
                        "UPDATE swarm_tasks SET status = 'failed', result = ?, completed_at = ? WHERE id = ?",
                        (err, utc_now(), t["id"]),
                    )
                    await self._post_board(run_id, t["worker_bot_id"], "error", err)
                    return {**t, "status": "failed", "result": err}

            results = await asyncio.gather(*(_run_worker(t) for t in task_records))

            # Coordinator synthesis
            worker_bundle = "\n\n---\n\n".join(
                f"### @{r['worker_bot_id']} — {r['role']} ({r['status']})\n{r['result']}"
                for r in results
            )
            synth_prompt = (
                f"Synthesize all swarm worker outputs below into one cohesive, executive-ready final answer for the user.\n\n"
                f"Original Goal: {goal}\n\n"
                f"{worker_bundle}"
            )
            coord_res = await self.runner.run_turn(
                bot_id=coordinator_id,
                user_message=synth_prompt,
                channel="swarm_synth",
                external_ref=f"{run_id}:synth",
                swarm_run_id=run_id,
                max_iterations=3,
            )
            summary = coord_res["text"]
            await self.db.execute(
                "UPDATE swarm_runs SET status = 'completed', final_summary = ?, completed_at = ? WHERE id = ?",
                (summary, utc_now(), run_id),
            )
            await self._post_board(run_id, coordinator_id, "synthesis", summary)
            await self.ws_hub.broadcast("swarm_updated", {"run_id": run_id, "status": "completed"})
            if self._completion_cb is not None:
                full_run = await self.get_run(run_id)
                if full_run:
                    await self._completion_cb(full_run)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.db.execute(
                "UPDATE swarm_runs SET status = 'failed', final_summary = ?, completed_at = ? WHERE id = ?",
                (f"Swarm failed: {exc}", utc_now(), run_id),
            )
            await self._post_board(run_id, "system", "error", f"Swarm failed: {exc}")
            await self.ws_hub.broadcast("swarm_updated", {"run_id": run_id, "status": "failed"})
            if self._completion_cb is not None:
                full_run = await self.get_run(run_id)
                if full_run:
                    await self._completion_cb(full_run)
        finally:
            self._active_tasks.pop(run_id, None)

    async def start_job_hunt_swarm(
        self,
        goal: str = "job hunt",
        source_channel: str = "web",
        source_chat_id: str = "",
        max_jobs: int = 5,
    ) -> dict[str, Any]:
        """Launch the deterministic 5-stage 100% local-LLM Job Hunt Swarm (@job-hunter + @browser-agent)."""
        run_id = new_id("swarm")
        now = utc_now()
        clean_goal = (goal or "job hunt").strip()
        await self.db.execute(
            """
            INSERT INTO swarm_runs (id, goal, coordinator_bot_id, status, max_steps, max_workers, final_summary, source_channel, source_chat_id, created_at, completed_at)
            VALUES (?, ?, 'job-hunter', 'running', 5, 2, '', ?, ?, ?, '')
            """,
            (run_id, clean_goal, source_channel, source_chat_id, now),
        )
        await self._post_board(
            run_id,
            "system",
            "launch",
            (
                f"🎯 Job Hunt Swarm launched via {source_channel} (100% local LLM, 5 stages).\n"
                "Stage 1: @job-hunter — Gmail Dedup & LinkedIn Triage\n"
                "Stage 2: @browser-agent — LinkedIn Easy Apply Batch\n"
                "Stage 3: @browser-agent — External ATS Autofill & Keychain Login\n"
                "Stage 4: @job-hunter — Tracker Update (applied_jobs.json)\n"
                "Stage 5: @job-hunter — Executive Summary & 1-Tap Links"
            ),
        )
        await self.ws_hub.broadcast("swarm_updated", {"run_id": run_id, "status": "running"})

        task = asyncio.create_task(
            self._execute_job_hunt_swarm(run_id, clean_goal, max(1, min(int(max_jobs or 5), 5)))
        )
        self._active_tasks[run_id] = task
        run_obj = await self.get_run(run_id)
        if self._start_cb is not None and run_obj:
            await self._start_cb(run_obj)
        return run_obj  # type: ignore[return-value]

    async def _create_stage_task(self, run_id: str, worker_bot_id: str, role: str, instruction: str) -> str:
        tid = new_id("stask")
        await self.db.execute(
            """
            INSERT INTO swarm_tasks (id, run_id, worker_bot_id, role, instruction, status, result, model_used, created_at, completed_at)
            VALUES (?, ?, ?, ?, ?, 'running', '', 'local', ?, '')
            """,
            (tid, run_id, worker_bot_id, role, instruction, utc_now()),
        )
        await self.ws_hub.broadcast("swarm_task_updated", {"run_id": run_id, "task_id": tid, "status": "running"})
        return tid

    async def _finish_stage_task(self, run_id: str, task_id: str, bot_id: str, role: str, status: str, result: str, model_used: str = "local") -> None:
        await self.db.execute(
            "UPDATE swarm_tasks SET status = ?, result = ?, model_used = ?, completed_at = ? WHERE id = ?",
            (status, result, model_used, utc_now(), task_id),
        )
        await self._post_board(run_id, bot_id, "result" if status == "completed" else "error", f"**{role}** ({model_used}):\n{result}")
        await self.ws_hub.broadcast("swarm_task_updated", {"run_id": run_id, "task_id": task_id, "status": status})

    async def _execute_job_hunt_swarm(self, run_id: str, goal: str, max_jobs: int) -> None:
        try:
            jh_bot = self.bots.get_bot("job-hunter") or {"sandbox_dir": str(self.runner.cfg_mgr.home / "bots" / "job-hunter" / "workspace")}
            ba_bot = self.bots.get_bot("browser-agent") or {"sandbox_dir": str(self.runner.cfg_mgr.home / "bots" / "browser-agent" / "workspace")}

            jh_ctx = ToolExecutionContext(
                bot_id="job-hunter",
                session_id=f"{run_id}:stage1",
                sandbox_dir=Path(jh_bot["sandbox_dir"]),
                swarm_run_id=run_id,
            )
            ba_ctx = ToolExecutionContext(
                bot_id="browser-agent",
                session_id=f"{run_id}:stage2",
                sandbox_dir=Path(ba_bot["sandbox_dir"]),
                swarm_run_id=run_id,
            )

            # Stage 1: @job-hunter — Gmail Dedup & LinkedIn Triage
            t1_id = await self._create_stage_task(
                run_id,
                "job-hunter",
                "Stage 1: Gmail Dedup & LinkedIn Triage",
                "Scan Gmail confirmations/rejections, harvest LinkedIn alerts, filter strictly to Track 1 & Track 2 Senior Management+ roles.",
            )
            s1_stat, s1_out = await self.runner.tools.execute(
                "job_hunt_routine",
                {"action": "scan_and_triage", "days": 7, "max_alerts": 20},
                jh_ctx,
            )
            await self._finish_stage_task(
                run_id,
                t1_id,
                "job-hunter",
                "Stage 1: Gmail Dedup & LinkedIn Triage",
                "completed" if s1_stat == "ok" else "failed",
                s1_out,
                "deterministic+local",
            )

            # Extract shortlisted LinkedIn job URLs (up to max_jobs, default 5)
            urls: list[str] = []
            for m in re.findall(r"https://www\.linkedin\.com/jobs/view/\d+/?", s1_out):
                if m not in urls:
                    urls.append(m)
                if len(urls) >= max_jobs:
                    break

            submitted_records: list[dict[str, str]] = []
            skipped_records: list[str] = []
            external_queue: list[dict[str, str]] = []
            paused_for_login = False
            chrome_used = False

            def _record_submission(job_url: str, out_text: str) -> None:
                comp_m = re.search(r"^Company:\s*(.+)$", out_text or "", re.MULTILINE)
                role_m = re.search(r"^Role:\s*(.+)$", out_text or "", re.MULTILINE)
                ext_m = re.search(r"^External URL:\s*(\S+)", out_text or "", re.MULTILINE)
                comp_val = comp_m.group(1).strip() if comp_m else ""
                role_val = role_m.group(1).strip() if role_m else ""
                if comp_val and role_val:
                    submitted_records.append(
                        {
                            "company": comp_val,
                            "role": role_val,
                            "url": ext_m.group(1).strip() if ext_m else job_url,
                        }
                    )

            # Stage 2: @browser-agent — LinkedIn Easy Apply Batch
            t2_id = await self._create_stage_task(
                run_id,
                "browser-agent",
                "Stage 2: LinkedIn Easy Apply Batch",
                f"Inspect up to {len(urls)} shortlisted role(s) on LinkedIn; apply Easy Apply roles (2-step approval) and queue external ATS roles for Stage 3.",
            )
            stage2_lines: list[str] = []
            if not urls:
                stage2_lines.append("No new qualifying job URLs found to inspect in Chrome.")
            else:
                chrome_used = True
                for idx, u in enumerate(urls, 1):
                    _, ex_out = await self.runner.tools.execute(
                        "web_browser_agent",
                        {"action": "extract_job", "url": u},
                        ba_ctx,
                    )
                    ex_low = (ex_out or "").lower()
                    comp_m = re.search(r"^Company:\s*(.+)$", ex_out or "", re.MULTILINE)
                    role_m = re.search(r"^Role:\s*(.+)$", ex_out or "", re.MULTILINE)
                    comp_lbl = comp_m.group(1).strip() if comp_m else "(unknown)"
                    role_lbl = role_m.group(1).strip() if role_m else "(see listing)"

                    if any(tok in ex_low for tok in ("linkedin.com/authwall", "linkedin.com/login", "linkedin.com/checkpoint")):
                        paused_for_login = True
                        stage2_lines.append(
                            f"### Role {idx}: {u}\nPaused Stage 2 immediately because LinkedIn itself requires login. Sign in once in the visible Chrome window."
                        )
                        break

                    if "| closed" in ex_low:
                        skipped_records.append(f"{comp_lbl} — {role_lbl} (closed)")
                        stage2_lines.append(f"### Role {idx}: {comp_lbl} — {role_lbl}\nURL: {u}\nStatus: closed (skipped)")
                        continue

                    if "| already_applied" in ex_low:
                        skipped_records.append(f"{comp_lbl} — {role_lbl} (already_applied)")
                        stage2_lines.append(f"### Role {idx}: {comp_lbl} — {role_lbl}\nURL: {u}\nStatus: already_applied (skipped)")
                        continue

                    if "easy apply=true" in ex_low:
                        _, b_out = await self.runner.tools.execute(
                            "web_browser_agent",
                            {"action": "apply_job_url", "url": u, "auto_submit": True},
                            ba_ctx,
                        )
                        stage2_lines.append(f"### Role {idx} (Easy Apply): {comp_lbl} — {role_lbl}\n{b_out}")
                        if "✅ application submitted." in (b_out or "").lower():
                            _record_submission(u, b_out)
                    else:
                        external_queue.append({"url": u, "company": comp_lbl, "role": role_lbl})
                        stage2_lines.append(
                            f"### Role {idx}: {comp_lbl} — {role_lbl}\nURL: {u}\nStatus: Queued for Stage 3 (External ATS)"
                        )

            s2_text = "\n\n".join(stage2_lines)
            await self._finish_stage_task(
                run_id,
                t2_id,
                "browser-agent",
                "Stage 2: LinkedIn Easy Apply Batch",
                "completed",
                s2_text,
                "browser_bridge+harness",
            )

            # Stage 3: @browser-agent — External ATS Autofill & Keychain Login
            t3_id = await self._create_stage_task(
                run_id,
                "browser-agent",
                "Stage 3: External ATS Autofill & Keychain Login",
                f"Process {len(external_queue)} queued external ATS role(s) with redirect unwrap, blind Keychain login, resume upload & 2-step approval.",
            )
            stage3_lines: list[str] = []
            try:
                if paused_for_login:
                    stage3_lines.append("Skipped — paused for LinkedIn login in the visible Chrome window.")
                elif not external_queue:
                    stage3_lines.append("No external ATS roles queued from Stage 2.")
                else:
                    ba_ctx3 = ToolExecutionContext(
                        bot_id="browser-agent",
                        session_id=f"{run_id}:stage3",
                        sandbox_dir=Path(ba_bot["sandbox_dir"]),
                        swarm_run_id=run_id,
                    )
                    for idx, item in enumerate(external_queue, 1):
                        _, b_out = await self.runner.tools.execute(
                            "web_browser_agent",
                            {"action": "apply_job_url", "url": item["url"], "auto_submit": True},
                            ba_ctx3,
                        )
                        stage3_lines.append(
                            f"### External {idx}: {item['company']} — {item['role']} ({item['url']})\n{b_out}"
                        )
                        if "✅ application submitted." in (b_out or "").lower():
                            _record_submission(item["url"], b_out)
            finally:
                if chrome_used and not paused_for_login:
                    await self.runner.tools.execute("web_browser_agent", {"action": "close"}, ba_ctx)
                    stage3_lines.append("Chrome closed cleanly to free 8 GB M2 RAM.")
                elif paused_for_login:
                    stage3_lines.append("Chrome left open (auto-closes after 10 min idle) so you can sign in right now.")

            s3_text = "\n\n".join(stage3_lines)
            await self._finish_stage_task(
                run_id,
                t3_id,
                "browser-agent",
                "Stage 3: External ATS Autofill & Keychain Login",
                "completed",
                s3_text,
                "browser_bridge+vault",
            )

            # Stage 4: @job-hunter — Tracker Update (applied_jobs.json)
            t4_id = await self._create_stage_task(
                run_id,
                "job-hunter",
                "Stage 4: Tracker Update (applied_jobs.json)",
                "Log confirmed submissions into applied_jobs.json and summarize tracker counts.",
            )
            jh_ctx4 = ToolExecutionContext(
                bot_id="job-hunter",
                session_id=f"{run_id}:stage4",
                sandbox_dir=Path(jh_bot["sandbox_dir"]),
                swarm_run_id=run_id,
            )
            stage4_lines: list[str] = [
                f"- Newly Submitted & Logged: {len(submitted_records)}",
                f"- Skipped (Closed / Already Applied): {len(skipped_records)}",
                f"- External ATS Processed: {len(external_queue) if not paused_for_login else 0}",
            ]
            for rec in submitted_records:
                await self.runner.tools.execute(
                    "job_hunt_routine",
                    {
                        "action": "log_application",
                        "company": rec["company"],
                        "role": rec["role"],
                        "url": rec["url"],
                        "status": "Submitted",
                        "notes": f"Submitted via Job Hunt Swarm ({run_id})",
                    },
                    jh_ctx4,
                )
                stage4_lines.append(f"  - Logged: {rec['company']} — {rec['role']} ({rec['url']})")
            for sk in skipped_records:
                stage4_lines.append(f"  - Skipped: {sk}")
            try:
                _, tr_out = await self.runner.tools.execute("job_tracker_status", {}, jh_ctx4)
                if tr_out:
                    stage4_lines.append("\n" + tr_out[:1200])
            except Exception:
                pass
            s4_text = "\n".join(stage4_lines)
            await self._finish_stage_task(
                run_id,
                t4_id,
                "job-hunter",
                "Stage 4: Tracker Update (applied_jobs.json)",
                "completed",
                s4_text,
                "deterministic",
            )

            # Stage 5: @job-hunter — Executive Summary & 1-Tap Links (100% Local Qwen3-4B)
            t5_id = await self._create_stage_task(
                run_id,
                "job-hunter",
                "Stage 5: Executive Summary & 1-Tap Links",
                "Synthesize Stages 1–4 into one concise executive Markdown table.",
            )
            synth_prompt = (
                f"Produce ONE concise, mobile-friendly Markdown executive summary for Dr. Timothy Tok.\n"
                f"Trigger: {goal}\n"
                "Include:\n"
                "- Gmail dedup & filter counts from Stage 1\n"
                "- Exact per-role status from Stage 2 (Easy Apply) and Stage 3 (External ATS): submitted, ready_to_submit, needs_required_fields, external_login_required, external_opened, closed, already_applied, excluded_employer, extracted_only\n"
                "- NEVER write 'Login/CAPTCHA encountered' unless Stage 2/3 literally contains 'HUMAN_ACTION_REQUIRED'\n"
                "- Tracker counts from Stage 4\n"
                "- Markdown table of shortlisted roles with exact Company, Role, Stage/Status, and exact LinkedIn / External URLs copied verbatim\n"
                "- The exact Google Drive Resume PDF link from Stage 1\n"
                "Do NOT invent any roles, companies, statuses, or URLs.\n\n"
                f"## Stage 1 (Triage)\n{s1_out[:3000]}\n\n"
                f"## Stage 2 (LinkedIn Easy Apply)\n{s2_text[:2200]}\n\n"
                f"## Stage 3 (External ATS)\n{s3_text[:2500]}\n\n"
                f"## Stage 4 (Tracker)\n{s4_text[:1000]}"
            )
            try:
                llm_resp = await self.router.chat(
                    messages=[
                        {"role": "system", "content": "You are Job Hunter Swarm Coordinator. Summarize strictly from the provided outputs with zero tool calls and zero invention."},
                        {"role": "user", "content": synth_prompt},
                    ],
                    tools=[],
                    policy="local",
                    gemini_tier="flash",
                )
                summary = (llm_resp.text or "").strip() or f"{s1_out}\n\n{s2_text}\n\n{s3_text}\n\n{s4_text}"
                model_used = llm_resp.model_used or "local"
            except Exception as exc:
                summary = f"{s1_out}\n\n---\n\n{s2_text}\n\n---\n\n{s3_text}\n\n---\n\n{s4_text}\n\n*(Local synthesis fallback: {exc})*"
                model_used = "local-fallback"

            await self._finish_stage_task(
                run_id,
                t5_id,
                "job-hunter",
                "Stage 5: Executive Summary & 1-Tap Links",
                "completed",
                summary,
                model_used,
            )
            await self.db.execute(
                "UPDATE swarm_runs SET status = 'completed', final_summary = ?, completed_at = ? WHERE id = ?",
                (summary, utc_now(), run_id),
            )
            await self._post_board(run_id, "job-hunter", "synthesis", summary)
            await self.ws_hub.broadcast("swarm_updated", {"run_id": run_id, "status": "completed"})
            if self._completion_cb is not None:
                full_run = await self.get_run(run_id)
                if full_run:
                    await self._completion_cb(full_run)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.db.execute(
                "UPDATE swarm_runs SET status = 'failed', final_summary = ?, completed_at = ? WHERE id = ?",
                (f"Job Hunt Swarm failed: {exc}", utc_now(), run_id),
            )
            await self._post_board(run_id, "system", "error", f"Job Hunt Swarm failed: {exc}")
            await self.ws_hub.broadcast("swarm_updated", {"run_id": run_id, "status": "failed"})
            if self._completion_cb is not None:
                full_run = await self.get_run(run_id)
                if full_run:
                    await self._completion_cb(full_run)
        finally:
            self._active_tasks.pop(run_id, None)

    async def start_local_swarm(
        self,
        kind: str,
        arg: str = "",
        source_channel: str = "web",
        source_chat_id: str = "",
    ) -> dict[str, Any]:
        """Launch one of the 100% local-LLM (Qwen3-4B) automation Swarms."""
        clean_kind = (kind or "").strip().lower()
        if clean_kind not in LOCAL_SWARM_META:
            raise ValueError(f"Unknown local swarm kind '{kind}'.")
        meta = LOCAL_SWARM_META[clean_kind]
        clean_arg = (arg or "").strip()
        goal = f"{clean_kind}: {clean_arg}".strip(": ")
        run_id = new_id("swarm")
        now = utc_now()
        coord_bot = meta["bot"]
        await self.db.execute(
            """
            INSERT INTO swarm_runs (id, goal, coordinator_bot_id, status, max_steps, max_workers, final_summary, source_channel, source_chat_id, created_at, completed_at)
            VALUES (?, ?, ?, 'running', 3, 2, '', ?, ?, ?, '')
            """,
            (run_id, goal, coord_bot, source_channel, source_chat_id, now),
        )
        await self._post_board(
            run_id,
            "system",
            "launch",
            f"{meta['emoji']} **{meta['title']}** launched via {source_channel} (100% local Qwen3-4B).\nTrigger: `{goal}`",
        )
        await self.ws_hub.broadcast("swarm_updated", {"run_id": run_id, "status": "running"})

        task = asyncio.create_task(self._execute_local_swarm(run_id, clean_kind, clean_arg))
        self._active_tasks[run_id] = task
        run_obj = await self.get_run(run_id)
        if self._start_cb is not None and run_obj:
            await self._start_cb(run_obj)
        return run_obj  # type: ignore[return-value]

    async def _local_llm_synth(self, system_prompt: str, user_prompt: str) -> tuple[str, str]:
        try:
            resp = await self.router.chat(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                tools=[],
                policy="local",
                gemini_tier="flash",
            )
            return (resp.text or "").strip(), (resp.model_used or "local")
        except Exception as exc:
            return f"*(Local LLM synthesis fallback: {exc})*", "local-fallback"

    async def _execute_local_swarm(self, run_id: str, kind: str, arg: str) -> None:
        meta = LOCAL_SWARM_META[kind]
        coord_bot = meta["bot"]
        bot_row = self.bots.get_bot(coord_bot) or {
            "sandbox_dir": str(self.runner.cfg_mgr.home / "bots" / coord_bot / "workspace")
        }
        ctx = ToolExecutionContext(
            bot_id=coord_bot,
            session_id=f"{run_id}:stage1",
            sandbox_dir=Path(bot_row["sandbox_dir"]),
            swarm_run_id=run_id,
        )
        try:
            summary = ""
            model_used = "local"

            if kind == "briefing":
                t1 = await self._create_stage_task(
                    run_id, coord_bot, "Stage 1: Inbox, Calendar & Tracker Collector", "Collect Gmail, Calendar, Outlook/M365, and job tracker follow-ups."
                )
                _, raw = await self.runner.tools.execute(
                    "local_swarm_tools", {"action": "morning_briefing"}, ctx
                )
                await self._finish_stage_task(run_id, t1, coord_bot, "Stage 1: Inbox, Calendar & Tracker Collector", "completed", raw, "deterministic")

                t2 = await self._create_stage_task(
                    run_id, coord_bot, "Stage 2: Executive Morning Briefing Synthesis", "Triage emails, schedule, and follow-ups on local Qwen3-4B."
                )
                summary, model_used = await self._local_llm_synth(
                    "You are the user's Executive Chief of Staff. Summarize strictly from the provided data with zero invention and zero tool calls.",
                    "Produce a crisp, mobile-friendly **Executive Morning Briefing** Markdown report with sections:\n"
                    "1. **Action Required Today**\n2. **Recruiter / Interview Signals**\n3. **Calendar (Next 48h)**\n4. **Application Follow-Ups**\n5. **Suggested Short Replies** (max 3 concise drafts)\n"
                    "Mark unavailable sources honestly.\n\n"
                    + raw[:7000],
                )
                if not summary:
                    summary = raw
                await self._finish_stage_task(run_id, t2, coord_bot, "Stage 2: Executive Morning Briefing Synthesis", "completed", summary, model_used)

            elif kind == "prep":
                company = arg.strip()
                t1 = await self._create_stage_task(
                    run_id, coord_bot, f"Stage 1: Company & Resume Dossier ({company})", "Check Gmail threads, application tracker, resume, and web search."
                )
                _, dossier_raw = await self.runner.tools.execute(
                    "local_swarm_tools", {"action": "company_dossier", "company": company}, ctx
                )
                _, ws1 = await self.runner.tools.execute(
                    "web_search", {"query": f"{company} Malaysia AI data cloud strategy leadership", "max_results": 5}, ctx
                )
                _, ws2 = await self.runner.tools.execute(
                    "web_search", {"query": f"{company} latest news 2026", "max_results": 5}, ctx
                )
                combined = f"{dossier_raw}\n\n## Web Search: Strategy & Leadership\n{ws1[:1800]}\n\n## Web Search: Latest News\n{ws2[:1800]}"
                await self._finish_stage_task(run_id, t1, coord_bot, f"Stage 1: Company & Resume Dossier ({company})", "completed", combined, "deterministic+web")

                t2 = await self._create_stage_task(
                    run_id, coord_bot, "Stage 2: Interview Cheat Sheet Synthesis", "Build 1-page dossier and 5 executive panel questions on local Qwen3-4B."
                )
                summary, model_used = await self._local_llm_synth(
                    "You are an executive interview prep strategist. Use only facts present in the provided dossier and web results; never invent numbers or names.",
                    f"Build a 1-page **Executive Interview Cheat Sheet for {company}** tailored to the candidate's resume:\n"
                    "1. **Company Snapshot & Strategic Priorities**\n2. **Prior Gmail / Application Context**\n3. **Alignment to Resume & Wins**\n4. **5 Sharp Executive Questions for the Panel**\n\n"
                    + combined[:7500],
                )
                if not summary:
                    summary = combined
                await self._finish_stage_task(run_id, t2, coord_bot, "Stage 2: Interview Cheat Sheet Synthesis", "completed", summary, model_used)

            elif kind == "ops":
                t1 = await self._create_stage_task(
                    run_id, coord_bot, "Stage 1: Read-Only VM & Mac Diagnostics", "Collect disk, memory, service, cron_jobs, OCI log, and Mac /mac/health status."
                )
                _, raw = await self.runner.tools.execute(
                    "local_swarm_tools", {"action": "ops_watchdog"}, ctx
                )
                await self._finish_stage_task(run_id, t1, coord_bot, "Stage 1: Read-Only VM & Mac Diagnostics", "completed", raw, "deterministic+readonly")

                t2 = await self._create_stage_task(
                    run_id, coord_bot, "Stage 2: Green/Yellow/Red Health Assessment", "Analyze read-only diagnostics on local Qwen3-4B."
                )
                summary, model_used = await self._local_llm_synth(
                    "You are a conservative read-only Ops Watchdog. Report exact diagnostics accurately; recommend zero destructive commands.",
                    "Produce a concise **Green / Yellow / Red System Health Report** covering:\n"
                    "- **Azure VM & autobots.service** (disk, RAM, service status)\n"
                    "- **Cron Jobs** (flag any errors such as 402/quota cleanly)\n"
                    "- **MacBook Bridge & Local LLM** (llama-server, browser harness, disk, memory, battery, LaunchAgents)\n"
                    "- **Recommended Non-Destructive Next Steps** (max 3 bullets)\n\n"
                    + raw[:7000],
                )
                if not summary:
                    summary = raw
                await self._finish_stage_task(run_id, t2, coord_bot, "Stage 2: Green/Yellow/Red Health Assessment", "completed", summary, model_used)

            elif kind == "watch":
                warg = arg.strip()
                wlow = warg.lower()
                if wlow == "list":
                    t1 = await self._create_stage_task(run_id, coord_bot, "Browser Monitor Watchlist", "List saved URLs.")
                    _, summary = await self.runner.tools.execute(
                        "local_swarm_tools", {"action": "browser_monitor", "subaction": "list"}, ctx
                    )
                    model_used = "deterministic"
                    await self._finish_stage_task(run_id, t1, coord_bot, "Browser Monitor Watchlist", "completed", summary, model_used)
                elif wlow.startswith("add "):
                    rest = warg[4:].strip().split(None, 2)
                    t1 = await self._create_stage_task(run_id, coord_bot, "Add Browser Monitor", rest[0] if rest else "")
                    if len(rest) >= 2 and rest[1].startswith("https://"):
                        m_name, m_url, m_note = rest[0], rest[1], (rest[2] if len(rest) > 2 else "")
                    elif len(rest) >= 1 and rest[0].startswith("https://"):
                        m_name, m_url, m_note = "", rest[0], (" ".join(rest[1:]) if len(rest) > 1 else "")
                    else:
                        m_name, m_url, m_note = "", "", ""
                    if not m_url:
                        summary = "Usage: `monitor add <name> <https://url> [note]`"
                    else:
                        _, summary = await self.runner.tools.execute(
                            "local_swarm_tools",
                            {"action": "browser_monitor", "subaction": "add", "name": m_name, "url": m_url, "note": m_note},
                            ctx,
                        )
                    model_used = "deterministic"
                    await self._finish_stage_task(run_id, t1, coord_bot, "Add Browser Monitor", "completed", summary, model_used)
                elif wlow.startswith("remove "):
                    m_name = warg[7:].strip()
                    t1 = await self._create_stage_task(run_id, coord_bot, "Remove Browser Monitor", m_name)
                    _, summary = await self.runner.tools.execute(
                        "local_swarm_tools", {"action": "browser_monitor", "subaction": "remove", "name": m_name}, ctx
                    )
                    model_used = "deterministic"
                    await self._finish_stage_task(run_id, t1, coord_bot, "Remove Browser Monitor", "completed", summary, model_used)
                else:
                    # Live harnessed browser check: either `run` (watchlist) or ad-hoc `https://... [note]`
                    targets: list[dict[str, str]] = []
                    url_m = re.search(r"https://\S+", warg)
                    if wlow == "run":
                        mp = self.runner.cfg_mgr.home / "browser_monitors.json"
                        if mp.is_file():
                            try:
                                loaded = json.loads(mp.read_text(encoding="utf-8"))
                                for it in loaded[:3]:
                                    if isinstance(it, dict) and str(it.get("url") or "").startswith("https://"):
                                        targets.append(
                                            {"name": str(it.get("name") or ""), "url": str(it["url"]), "note": str(it.get("note") or "")}
                                        )
                            except Exception:
                                targets = []
                    elif url_m:
                        u = url_m.group(0).rstrip(".,;)")
                        note = warg.replace(url_m.group(0), "").strip()
                        targets.append({"name": "", "url": u, "note": note})

                    t1 = await self._create_stage_task(
                        run_id, coord_bot, "Stage 1: Harnessed Chrome Check", f"Check {len(targets)} HTTPS URL(s) and diff snapshots."
                    )
                    report_parts: list[str] = []
                    if not targets:
                        report_parts.append("No HTTPS URLs to monitor. Pass `watch https://example.com <note>` or add targets first.")
                    else:
                        try:
                            for tgt in targets:
                                _, nav_out = await self.runner.tools.execute(
                                    "web_browser_agent", {"action": "navigate", "url": tgt["url"]}, ctx
                                )
                                _, shot_out = await self.runner.tools.execute(
                                    "web_browser_agent", {"action": "screenshot"}, ctx
                                )
                                _, diff_out = await self.runner.tools.execute(
                                    "local_swarm_tools",
                                    {
                                        "action": "browser_monitor",
                                        "subaction": "diff_snapshot",
                                        "name": tgt["name"],
                                        "url": tgt["url"],
                                        "note": tgt["note"],
                                        "snapshot_text": nav_out[:2500],
                                    },
                                    ctx,
                                )
                                report_parts.append(
                                    f"### Target: {tgt['url']} ({tgt['note'] or 'general check'})\n"
                                    f"**Diff Result:**\n{diff_out}\n\n"
                                    f"**Snapshot:**\n{nav_out[:1800]}\n\n{shot_out}"
                                )
                        finally:
                            await self.runner.tools.execute("web_browser_agent", {"action": "close"}, ctx)
                            report_parts.append("Chrome closed cleanly to free 8 GB M2 RAM.")

                    raw_watch = "\n\n---\n\n".join(report_parts)
                    await self._finish_stage_task(run_id, t1, coord_bot, "Stage 1: Harnessed Chrome Check", "completed", raw_watch, "browser_bridge+harness")

                    t2 = await self._create_stage_task(
                        run_id, coord_bot, "Stage 2: Monitor Change Summary", "Summarize page state and changes on local Qwen3-4B."
                    )
                    summary, model_used = await self._local_llm_synth(
                        "You are a concise Browser Monitor Analyst. Report strictly what appeared in the snapshot and diff; never invent page data.",
                        f"Summarize the browser monitor check for trigger `{arg}`. Highlight change status (`FIRST_CAPTURE` / `UNCHANGED` / `CHANGED`), key page facts, and answer any requested note.\nPreserve any `[AUTOBOTS_IMAGE:...]` tag verbatim if present.\n\n"
                        + raw_watch[:7000],
                    )
                    if not summary:
                        summary = raw_watch
                    await self._finish_stage_task(run_id, t2, coord_bot, "Stage 2: Monitor Change Summary", "completed", summary, model_used)

            elif kind == "review":
                t1 = await self._create_stage_task(
                    run_id, coord_bot, f"Stage 1: Jailed Document Extraction ({arg})", "Read & chunk document locally, via Mac Bridge, or Google Drive."
                )
                _, ext_raw = await self.runner.tools.execute(
                    "local_swarm_tools", {"action": "doc_extract", "query": arg, "chunk_size": 3800, "max_chunks": 4}, ctx
                )
                try:
                    ext_data = json.loads(ext_raw)
                except Exception:
                    ext_data = {"ok": False, "error": ext_raw[:400]}

                if not ext_data.get("ok"):
                    summary = f"Document review could not proceed: {ext_data.get('error', 'unknown error')}"
                    model_used = "deterministic"
                    await self._finish_stage_task(run_id, t1, coord_bot, f"Stage 1: Jailed Document Extraction ({arg})", "failed", summary, model_used)
                else:
                    chunks = list(ext_data.get("chunks") or [])
                    fname = str(ext_data.get("filename") or arg)
                    src = str(ext_data.get("source") or "unknown")
                    await self._finish_stage_task(
                        run_id,
                        t1,
                        coord_bot,
                        f"Stage 1: Jailed Document Extraction ({fname})",
                        "completed",
                        f"Source: {src} | Pages: {ext_data.get('pages', '?')} | Chars: {ext_data.get('total_chars', 0)} | Chunks: {len(chunks)}",
                        "deterministic",
                    )

                    t2 = await self._create_stage_task(
                        run_id, coord_bot, "Stage 2: Sequential Chunk Extraction", f"Analyze {len(chunks)} chunk(s) confidentially on local Qwen3-4B."
                    )
                    chunk_notes: list[str] = []
                    for ci, ch in enumerate(chunks, 1):
                        note_txt, model_used = await self._local_llm_synth(
                            "You are a confidential RFP/Contract/Document Analyst. Extract facts strictly from this chunk with zero invention.",
                            f"Analyze Chunk {ci}/{len(chunks)} of `{fname}`. List concise bullets for:\n"
                            "- Key Requirements / Scope\n- Commercial / Pricing Gaps\n- Technical / Compliance / Legal Risks\n- Open Questions\n\n"
                            + ch,
                        )
                        chunk_notes.append(f"### Chunk {ci}/{len(chunks)}\n{note_txt}")
                    bundle = "\n\n".join(chunk_notes)
                    await self._finish_stage_task(run_id, t2, coord_bot, "Stage 2: Sequential Chunk Extraction", "completed", bundle, model_used)

                    t3 = await self._create_stage_task(
                        run_id, coord_bot, "Stage 3: Executive Red-Flag Synthesis", "Merge chunk findings into Go/No-Go checklist on local Qwen3-4B."
                    )
                    summary, model_used = await self._local_llm_synth(
                        "You are an executive document reviewer. Keep output crisp, accurate, and 100% grounded in the extracted chunk notes.",
                        f"Merge the notes below into one confidential **Executive Red-Flag Review & Go/No-Go Checklist** for `{fname}` (source: {src}):\n"
                        "1. **Executive Summary** (2-3 sentences)\n2. **Top Strengths / Key Highlights**\n3. **Red Flags, Gaps & Risks**\n4. **Open Questions / Clarification Items**\n5. **Go / No-Go / Next Action**\n\n"
                        + bundle[:7000],
                    )
                    if not summary:
                        summary = bundle
                    await self._finish_stage_task(run_id, t3, coord_bot, "Stage 3: Executive Red-Flag Synthesis", "completed", summary, model_used)

            elif kind == "kb":
                karg = arg.strip()
                klow = karg.lower()
                if klow == "list" or not klow:
                    t1 = await self._create_stage_task(run_id, coord_bot, "Knowledge Base List", "List indexed documents.")
                    _, summary = await self.runner.tools.execute("local_kb", {"action": "list"}, ctx)
                    model_used = "deterministic"
                    await self._finish_stage_task(run_id, t1, coord_bot, "Knowledge Base List", "completed", summary, model_used)
                elif klow.startswith("index "):
                    target = karg[6:].strip()
                    t1 = await self._create_stage_task(run_id, coord_bot, f"KB Index ({target})", "Chunk & embed document with Nomic Embed Text v1.5.")
                    _, summary = await self.runner.tools.execute("local_kb", {"action": "index", "query": target}, ctx)
                    model_used = "nomic-embed-text-v1.5"
                    await self._finish_stage_task(run_id, t1, coord_bot, f"KB Index ({target})", "completed", summary, model_used)
                elif klow.startswith("reindex "):
                    target = karg[8:].strip()
                    t1 = await self._create_stage_task(run_id, coord_bot, f"KB Re-index ({target})", "Refresh & re-embed documents with Nomic Embed Text v1.5.")
                    _, summary = await self.runner.tools.execute("local_kb", {"action": "reindex", "query": target}, ctx)
                    model_used = "nomic-embed-text-v1.5"
                    await self._finish_stage_task(run_id, t1, coord_bot, f"KB Re-index ({target})", "completed", summary, model_used)
                elif klow.startswith(("remove ", "delete ")):
                    target = karg.split(None, 1)[1].strip()
                    t1 = await self._create_stage_task(run_id, coord_bot, f"KB Delete ({target})", "Remove document from knowledge_base.db.")
                    _, summary = await self.runner.tools.execute("local_kb", {"action": "delete", "query": target}, ctx)
                    model_used = "deterministic"
                    await self._finish_stage_task(run_id, t1, coord_bot, f"KB Delete ({target})", "completed", summary, model_used)
                else:
                    question = karg[4:].strip() if klow.startswith("ask ") else karg
                    t1 = await self._create_stage_task(run_id, coord_bot, "Stage 1: Hybrid Semantic Search", f"FTS5 + Nomic v1.5 cosine search for: {question}")
                    _, hits = await self.runner.tools.execute("local_kb", {"action": "search", "query": question, "top_k": 5}, ctx)
                    await self._finish_stage_task(run_id, t1, coord_bot, "Stage 1: Hybrid Semantic Search", "completed", hits, "nomic-embed-text-v1.5")

                    t2 = await self._create_stage_task(run_id, coord_bot, "Stage 2: Grounded Local RAG Answer", "Synthesize answer with citations on local Qwen3-4B.")
                    summary, model_used = await self._local_llm_synth(
                        "You are a grounded Knowledge Base assistant. Answer strictly from the retrieved chunks with inline `[filename, chunk #]` citations. If the chunks do not contain the answer, say so clearly.",
                        f"Question: {question}\n\n{hits[:7000]}",
                    )
                    if not summary:
                        summary = hits
                    await self._finish_stage_task(run_id, t2, coord_bot, "Stage 2: Grounded Local RAG Answer", "completed", summary, model_used)

            await self.db.execute(
                "UPDATE swarm_runs SET status = 'completed', final_summary = ?, completed_at = ? WHERE id = ?",
                (summary, utc_now(), run_id),
            )
            await self._post_board(run_id, coord_bot, "synthesis", summary)
            await self.ws_hub.broadcast("swarm_updated", {"run_id": run_id, "status": "completed"})
            if self._completion_cb is not None:
                full_run = await self.get_run(run_id)
                if full_run:
                    await self._completion_cb(full_run)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err_msg = f"{meta['title']} failed: {exc}"
            await self.db.execute(
                "UPDATE swarm_runs SET status = 'failed', final_summary = ?, completed_at = ? WHERE id = ?",
                (err_msg, utc_now(), run_id),
            )
            await self._post_board(run_id, "system", "error", err_msg)
            await self.ws_hub.broadcast("swarm_updated", {"run_id": run_id, "status": "failed"})
            if self._completion_cb is not None:
                full_run = await self.get_run(run_id)
                if full_run:
                    await self._completion_cb(full_run)
        finally:
            self._active_tasks.pop(run_id, None)
