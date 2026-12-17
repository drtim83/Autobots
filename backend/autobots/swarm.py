"""Multi-agent /swarm orchestrator with shared SQLite Swarm Board and 8 GB M2 safety."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Awaitable, Callable

from .agent_loop import AgentRunner
from .bot_registry import BotRegistry
from .db import Database, new_id, utc_now
from .llm_router import LLMRouter
from .ws_hub import WSHub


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
