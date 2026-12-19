"""Collaborative Workspaces, Folders, Threads, and Multi-Mate @mention orchestrator."""

from __future__ import annotations

import asyncio
import json
import re
from collections import deque
from typing import Any

from .agent_loop import AgentRunner
from .bot_registry import BotRegistry
from .db import Database, new_id, utc_now
from .knowledge import KnowledgeManager
from .ws_hub import WSHub


_MENTION_RE = re.compile(r"(?<![A-Za-z0-9._%+-])@([a-zA-Z0-9_-]+)")
_HANDOFF_RE = re.compile(r"(?im)^\s*HANDOFF\s+@([a-zA-Z0-9_-]+)\s*:\s*(.+)$")


def _decode_ws_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    try:
        out["bot_ids"] = json.loads(out.get("bot_ids_json") or "[]")
    except Exception:
        out["bot_ids"] = []
    return out


def _decode_msg_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for field, target in (
        ("mentions_json", "mentions"),
        ("citations_json", "citations"),
        ("tool_calls_json", "tool_calls"),
    ):
        try:
            out[target] = json.loads(out.get(field) or "[]")
        except Exception:
            out[target] = []
    return out


class WorkspaceManager:
    """Manages shared Workspaces, Folders, Multi-Mate Threads, and @mention / HANDOFF chains."""

    def __init__(
        self,
        db: Database,
        bots: BotRegistry,
        runner: AgentRunner,
        knowledge: KnowledgeManager,
        ws_hub: WSHub,
    ) -> None:
        self.db = db
        self.bots = bots
        self.runner = runner
        self.knowledge = knowledge
        self.ws_hub = ws_hub
        self.swarm: Any = None  # wired by server after SwarmOrchestrator is created

    async def _maybe_launch_command(self, thread_id: str, content: str) -> dict[str, Any] | None:
        """Route deterministic commands (job hunt, kb, briefing, prep, ...) to local Swarms, like Live Console/Telegram."""
        if self.swarm is None:
            return None
        from .swarm import LOCAL_SWARM_META, is_job_hunt_trigger, match_local_swarm_trigger

        stripped = re.sub(r"^\s*@[a-zA-Z0-9_-]+\s+", "", content).strip()
        if is_job_hunt_trigger(stripped):
            run = await self.swarm.start_job_hunt_swarm(goal=stripped, source_channel="web")
            bot_id, title, emoji = "job-hunter", "Job Hunt Swarm", "\U0001f3af"
        else:
            match = match_local_swarm_trigger(content)
            if not match:
                return None
            kind, arg = match
            meta = LOCAL_SWARM_META[kind]
            run = await self.swarm.start_local_swarm(kind=kind, arg=arg, source_channel="web")
            bot_id, title, emoji = meta["bot"], meta["title"], meta["emoji"]
            title = f"{title} — `{kind}{(': ' + arg) if arg else ''}`"
        sender = bot_id if self.bots.get_bot(bot_id) else "optimus"
        ack = await self._insert_message(
            thread_id=thread_id,
            sender_type="bot",
            sender_bot_id=sender,
            content=(
                f"{emoji} **{title}** started (`{run['id']}`).\n"
                "Running deterministically (no LLM guessing). I'll post the result here when it finishes — "
                "live progress is in the **Swarm** tab."
            ),
            model_used="local:command-router",
        )
        asyncio.create_task(self._post_swarm_result(thread_id, run["id"], sender))
        return ack

    async def _post_swarm_result(self, thread_id: str, run_id: str, sender: str) -> None:
        for _ in range(720):  # up to ~60 min
            await asyncio.sleep(5)
            try:
                run = await self.swarm.get_run(run_id)
            except Exception:
                run = None
            if not run:
                continue
            status = str(run.get("status") or "")
            if status in ("completed", "failed", "stopped", "cancelled", "error"):
                summary = str(run.get("final_summary") or "").strip() or f"Swarm `{run_id}` finished with status `{status}`."
                prefix = "✅" if status == "completed" else "⚠️"
                try:
                    await self._insert_message(
                        thread_id=thread_id,
                        sender_type="bot",
                        sender_bot_id=sender,
                        content=f"{prefix} Swarm `{run_id}` {status}.\n\n{summary}",
                        model_used="local:command-router",
                    )
                except Exception:
                    pass
                return

    async def ensure_default_workspaces(self) -> None:
        existing = await self.db.fetchall("SELECT id FROM workspaces LIMIT 1")
        if existing:
            return
        starters = [
            {
                "name": "General HQ",
                "icon": "🚀",
                "description": "Primary command center across your Autobots fleet.",
                "brief": (
                    "Coordinate tasks across Autobots Mates, track daily priorities, and check connected "
                    "Google Workspace & Outlook accounts. Collaborate openly in threads."
                ),
                "default_bot_id": "optimus",
                "bot_ids": ["optimus", "perceptor", "wheeljack", "ratchet", "teletraan"],
                "welcome": True,
            },
            {
                "name": "Career & Job Hunt",
                "icon": "🎯",
                "description": "Resume tailoring, role tracking, recruiter emails, and interview prep.",
                "brief": (
                    "Shared hub for Senior Pre-Sales, Data/AI, and Enterprise Architecture job hunting. "
                    "Always keep facts accurate against uploaded resume & recruiter threads."
                ),
                "default_bot_id": "ratchet",
                "bot_ids": ["optimus", "ratchet", "teletraan", "perceptor"],
                "welcome": False,
            },
            {
                "name": "Research & Projects",
                "icon": "🔬",
                "description": "Technical architecture, papers, code specs, and deep synthesis.",
                "brief": (
                    "Use Knowledge Base PDFs/notes and web search to analyze papers, propose system designs, "
                    "and produce concrete implementation specs."
                ),
                "default_bot_id": "perceptor",
                "bot_ids": ["perceptor", "wheeljack", "optimus", "teletraan"],
                "welcome": False,
            },
        ]
        for st in starters:
            ws = await self.create_workspace(
                name=st["name"],
                icon=st["icon"],
                description=st["description"],
                brief=st["brief"],
                default_bot_id=st["default_bot_id"],
                bot_ids=st["bot_ids"],
            )
            if st["welcome"] and ws.get("threads"):
                tid = ws["threads"][0]["id"]
                await self.db.execute(
                    """
                    INSERT INTO workspace_messages (
                        id, thread_id, sender_type, sender_bot_id, content,
                        mentions_json, citations_json, tool_calls_json, model_used, handoff_from, created_at
                    ) VALUES (?, ?, 'bot', 'optimus', ?, '[]', '[]', '[]', 'system', '', ?)
                    """,
                    (
                        new_id("wmsg"),
                        tid,
                        (
                            "Welcome to **General HQ**! Mention one or multiple Mates in a single message "
                            "(for example: `@perceptor research X then @wheeljack write the plan`), or upload "
                            "PDFs, notes, and Google Drive docs in the Knowledge Base panel on the right."
                        ),
                        utc_now(),
                    ),
                )

    # ── Workspace CRUD ────────────────────────────────────────────────────

    async def list_workspaces(self) -> list[dict[str, Any]]:
        rows = await self.db.fetchall("SELECT * FROM workspaces ORDER BY created_at ASC")
        out = []
        for r in rows:
            ws = _decode_ws_row(r)
            folders = await self.db.fetchall(
                "SELECT * FROM workspace_folders WHERE workspace_id = ? ORDER BY sort_order ASC, created_at ASC",
                (ws["id"],),
            )
            threads = await self.db.fetchall(
                "SELECT * FROM workspace_threads WHERE workspace_id = ? ORDER BY pinned DESC, updated_at DESC",
                (ws["id"],),
            )
            ws["folders"] = folders
            ws["threads"] = threads
            out.append(ws)
        return out

    async def get_workspace(self, ws_id: str) -> dict[str, Any] | None:
        row = await self.db.fetchone("SELECT * FROM workspaces WHERE id = ?", (ws_id,))
        if not row:
            return None
        ws = _decode_ws_row(row)
        ws["folders"] = await self.db.fetchall(
            "SELECT * FROM workspace_folders WHERE workspace_id = ? ORDER BY sort_order ASC, created_at ASC",
            (ws_id,),
        )
        ws["threads"] = await self.db.fetchall(
            "SELECT * FROM workspace_threads WHERE workspace_id = ? ORDER BY pinned DESC, updated_at DESC",
            (ws_id,),
        )
        return ws

    async def create_workspace(
        self,
        name: str,
        icon: str = "🚀",
        description: str = "",
        brief: str = "",
        default_bot_id: str = "optimus",
        bot_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        ws_id = new_id("ws")
        now = utc_now()
        clean_bots = [b for b in (bot_ids or ["optimus", "perceptor", "wheeljack"]) if self.bots.get_bot(b)]
        if not clean_bots:
            clean_bots = [b["id"] for b in self.bots.list_bots()[:3]]
        def_bot = default_bot_id if default_bot_id in clean_bots else (clean_bots[0] if clean_bots else "optimus")
        await self.db.execute(
            """
            INSERT INTO workspaces (id, name, icon, description, brief, default_bot_id, bot_ids_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ws_id, name.strip() or "New Workspace", icon or "🚀", description, brief, def_bot, json.dumps(clean_bots), now, now),
        )
        folder = await self.create_folder(ws_id, "Inbox", sort_order=0)
        await self.create_thread(ws_id, title="General Thread", folder_id=folder["id"])
        ws = await self.get_workspace(ws_id)
        assert ws is not None
        return ws

    async def update_workspace(self, ws_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        cur = await self.get_workspace(ws_id)
        if not cur:
            return None
        name = str(patch.get("name", cur["name"])).strip() or cur["name"]
        icon = str(patch.get("icon", cur["icon"])).strip() or cur["icon"]
        desc = str(patch.get("description", cur["description"]))
        brief = str(patch.get("brief", cur["brief"]))
        def_bot = str(patch.get("default_bot_id", cur["default_bot_id"])).strip() or cur["default_bot_id"]
        bot_ids = patch.get("bot_ids", cur["bot_ids"])
        clean_bots = [b for b in bot_ids if self.bots.get_bot(b)] if isinstance(bot_ids, list) else cur["bot_ids"]
        await self.db.execute(
            """
            UPDATE workspaces
            SET name = ?, icon = ?, description = ?, brief = ?, default_bot_id = ?, bot_ids_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (name, icon, desc, brief, def_bot, json.dumps(clean_bots), utc_now(), ws_id),
        )
        return await self.get_workspace(ws_id)

    async def delete_workspace(self, ws_id: str) -> bool:
        cur = await self.db.fetchone("SELECT id FROM workspaces WHERE id = ?", (ws_id,))
        if not cur:
            return False
        await self.knowledge.delete_scope("workspace", ws_id)
        await self.db.execute("DELETE FROM workspaces WHERE id = ?", (ws_id,))
        return True

    # ── Folders & Threads ─────────────────────────────────────────────────

    async def create_folder(self, ws_id: str, name: str, sort_order: int = 10) -> dict[str, Any]:
        fid = new_id("fld")
        now = utc_now()
        await self.db.execute(
            "INSERT INTO workspace_folders (id, workspace_id, name, sort_order, created_at) VALUES (?, ?, ?, ?, ?)",
            (fid, ws_id, name.strip() or "New Folder", sort_order, now),
        )
        row = await self.db.fetchone("SELECT * FROM workspace_folders WHERE id = ?", (fid,))
        assert row is not None
        return row

    async def rename_folder(self, folder_id: str, name: str) -> dict[str, Any] | None:
        await self.db.execute(
            "UPDATE workspace_folders SET name = ? WHERE id = ?",
            (name.strip() or "Folder", folder_id),
        )
        return await self.db.fetchone("SELECT * FROM workspace_folders WHERE id = ?", (folder_id,))

    async def delete_folder(self, folder_id: str) -> bool:
        cur = await self.db.fetchone("SELECT id FROM workspace_folders WHERE id = ?", (folder_id,))
        if not cur:
            return False
        await self.db.execute("UPDATE workspace_threads SET folder_id = '' WHERE folder_id = ?", (folder_id,))
        await self.db.execute("DELETE FROM workspace_folders WHERE id = ?", (folder_id,))
        return True

    async def list_threads(self, ws_id: str) -> list[dict[str, Any]]:
        return await self.db.fetchall(
            "SELECT * FROM workspace_threads WHERE workspace_id = ? ORDER BY pinned DESC, updated_at DESC",
            (ws_id,),
        )

    async def create_thread(
        self,
        ws_id: str,
        title: str = "New Thread",
        folder_id: str = "",
    ) -> dict[str, Any]:
        tid = new_id("thr")
        now = utc_now()
        await self.db.execute(
            """
            INSERT INTO workspace_threads (id, workspace_id, folder_id, title, pinned, created_at, updated_at)
            VALUES (?, ?, ?, ?, 0, ?, ?)
            """,
            (tid, ws_id, folder_id, title.strip() or "New Thread", now, now),
        )
        row = await self.db.fetchone("SELECT * FROM workspace_threads WHERE id = ?", (tid,))
        assert row is not None
        return row

    async def update_thread(self, thread_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        cur = await self.db.fetchone("SELECT * FROM workspace_threads WHERE id = ?", (thread_id,))
        if not cur:
            return None
        title = str(patch.get("title", cur["title"])).strip() or cur["title"]
        folder_id = str(patch.get("folder_id", cur["folder_id"]))
        pinned = int(bool(patch.get("pinned", cur["pinned"])))
        await self.db.execute(
            "UPDATE workspace_threads SET title = ?, folder_id = ?, pinned = ?, updated_at = ? WHERE id = ?",
            (title, folder_id, pinned, utc_now(), thread_id),
        )
        return await self.db.fetchone("SELECT * FROM workspace_threads WHERE id = ?", (thread_id,))

    async def delete_thread(self, thread_id: str) -> bool:
        cur = await self.db.fetchone("SELECT id FROM workspace_threads WHERE id = ?", (thread_id,))
        if not cur:
            return False
        await self.db.execute("DELETE FROM workspace_threads WHERE id = ?", (thread_id,))
        return True

    async def list_messages(self, thread_id: str, limit: int = 80) -> list[dict[str, Any]]:
        rows = await self.db.fetchall(
            """
            SELECT * FROM (
                SELECT * FROM workspace_messages WHERE thread_id = ? ORDER BY created_at DESC LIMIT ?
            ) sub ORDER BY created_at ASC
            """,
            (thread_id, limit),
        )
        return [_decode_msg_row(r) for r in rows]

    # ── Multi-Mate @mention + HANDOFF Parsing & Execution ─────────────────

    def parse_mentions(self, text: str) -> list[str]:
        found: list[str] = []
        for raw in _MENTION_RE.findall(text or ""):
            bid = raw.lower()
            if bid not in found and self.bots.get_bot(bid):
                found.append(bid)
        return found

    def parse_handoffs(self, text: str, current_bot_id: str) -> list[tuple[str, str]]:
        handoffs: list[tuple[str, str]] = []
        seen: set[str] = set()
        for target_raw, instr in _HANDOFF_RE.findall(text or ""):
            bid = target_raw.lower()
            if bid == current_bot_id or bid in seen:
                continue
            if self.bots.get_bot(bid):
                seen.add(bid)
                handoffs.append((bid, instr.strip()))
        return handoffs

    async def _insert_message(
        self,
        thread_id: str,
        sender_type: str,
        content: str,
        sender_bot_id: str = "",
        mentions: list[str] | None = None,
        citations: list[dict[str, Any]] | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        model_used: str = "",
        handoff_from: str = "",
    ) -> dict[str, Any]:
        mid = new_id("wmsg")
        now = utc_now()
        await self.db.execute(
            """
            INSERT INTO workspace_messages (
                id, thread_id, sender_type, sender_bot_id, content,
                mentions_json, citations_json, tool_calls_json, model_used, handoff_from, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mid,
                thread_id,
                sender_type,
                sender_bot_id,
                content,
                json.dumps(mentions or []),
                json.dumps(citations or []),
                json.dumps(tool_calls or []),
                model_used,
                handoff_from,
                now,
            ),
        )
        row = await self.db.fetchone("SELECT * FROM workspace_messages WHERE id = ?", (mid,))
        assert row is not None
        decoded = _decode_msg_row(row)
        await self.ws_hub.broadcast("workspace_message", decoded)
        return decoded

    async def send_message(
        self,
        thread_id: str,
        content: str,
        policy_override: str | None = None,
        max_handoffs: int = 2,
    ) -> dict[str, Any]:
        thr = await self.db.fetchone("SELECT * FROM workspace_threads WHERE id = ?", (thread_id,))
        if not thr:
            raise KeyError(f"Thread '{thread_id}' not found.")
        ws = await self.get_workspace(thr["workspace_id"])
        if not ws:
            raise KeyError(f"Workspace '{thr['workspace_id']}' not found.")

        clean_content = (content or "").strip()
        if not clean_content:
            raise ValueError("Message content cannot be empty.")

        mentions = self.parse_mentions(clean_content)
        targets = mentions[:] if mentions else [ws.get("default_bot_id") or "optimus"]
        # Validate targets exist
        targets = [t for t in targets if self.bots.get_bot(t)]
        if not targets:
            all_b = self.bots.list_bots()
            targets = [all_b[0]["id"]] if all_b else ["optimus"]

        user_msg = await self._insert_message(
            thread_id=thread_id,
            sender_type="user",
            content=clean_content,
            mentions=targets,
        )

        # Auto-title brand-new threads from first user message
        if (thr.get("title") or "").strip().lower() == "new thread":
            clean_title = re.sub(r"\s+", " ", clean_content).strip()[:48]
            if clean_title:
                await self.db.execute(
                    "UPDATE workspace_threads SET title = ? WHERE id = ?",
                    (clean_title, thread_id),
                )

        cmd_ack = await self._maybe_launch_command(thread_id, clean_content)
        if cmd_ack is not None:
            await self.db.execute(
                "UPDATE workspace_threads SET updated_at = ? WHERE id = ?",
                (utc_now(), thread_id),
            )
            updated_thr = await self.db.fetchone("SELECT * FROM workspace_threads WHERE id = ?", (thread_id,))
            return {"user_message": user_msg, "replies": [cmd_ack], "thread": updated_thr}

        roster_lines = []
        for bid in ws.get("bot_ids") or []:
            b = self.bots.get_bot(bid)
            if b:
                roster_lines.append(f"- @{bid} ({b['name']}): {b['role']}")

        queue: deque[tuple[str, str, str]] = deque((bid, "", clean_content) for bid in targets)
        replies: list[dict[str, Any]] = []
        handoff_count = 0
        max_total_turns = 5

        while queue and len(replies) < max_total_turns:
            bot_id, handoff_from, task_note = queue.popleft()
            recent = await self.list_messages(thread_id, limit=24)
            shared_history: list[dict[str, str]] = []
            for m in recent:
                if m["sender_type"] == "user":
                    entry_role = "user"
                    entry_content = f"[User]: {m['content']}"
                else:
                    sender_b = m.get("sender_bot_id") or "bot"
                    if sender_b == bot_id:
                        entry_role = "assistant"
                        entry_content = m["content"]
                    else:
                        entry_role = "user"
                        entry_content = f"[@{sender_b}]: {m['content']}"
                if shared_history and shared_history[-1]["role"] == entry_role and entry_role == "user":
                    shared_history[-1]["content"] = f"{shared_history[-1]['content']}\n\n{entry_content}"
                else:
                    shared_history.append({"role": entry_role, "content": entry_content})

            kb_hits = await self.knowledge.search(
                query=task_note or clean_content,
                workspace_id=ws["id"],
                bot_id=bot_id,
                limit=5,
            )
            kb_block = self.knowledge.format_context_block(kb_hits)

            extra_parts = [
                f"## Shared Workspace: {ws['icon']} {ws['name']}\n{ws.get('description', '')}\n\n### Workspace Brief\n{ws.get('brief', '')}".strip(),
            ]
            if roster_lines:
                extra_parts.append(
                    "## Workspace Mates\n"
                    + "\n".join(roster_lines)
                    + "\nYou are collaborating transparently in a shared thread. Do not repeat what another Mate just wrote; build on it. "
                    + "Only if you truly need another Mate to take the next step, end with a single line:\n"
                    + "`HANDOFF @mate_id: <clear instruction>`"
                )
            if kb_block:
                extra_parts.append(kb_block)

            turn_prompt = (
                f"Handoff from @{handoff_from}: {task_note}"
                if handoff_from
                else clean_content
            )
            try:
                res = await self.runner.run_workspace_turn(
                    bot_id=bot_id,
                    thread_id=thread_id,
                    workspace_id=ws["id"],
                    prompt=turn_prompt,
                    shared_history=shared_history,
                    extra_context="\n\n".join(p for p in extra_parts if p),
                    policy_override=policy_override,
                    append_prompt=bool(handoff_from),
                )
            except Exception as exc:
                err_msg = await self._insert_message(
                    thread_id=thread_id,
                    sender_type="bot",
                    sender_bot_id=bot_id,
                    content=f"⚠️ Error from @{bot_id}: {exc}",
                    model_used="error",
                    handoff_from=handoff_from,
                )
                replies.append(err_msg)
                continue

            citations_out = [
                {
                    "doc_id": h["doc_id"],
                    "title": h["title"],
                    "page_label": h["page_label"],
                    "citation": h["citation"],
                    "snippet": h["snippet"],
                }
                for h in kb_hits
            ]
            reply_msg = await self._insert_message(
                thread_id=thread_id,
                sender_type="bot",
                sender_bot_id=bot_id,
                content=res["text"],
                citations=citations_out,
                tool_calls=res.get("tool_calls") or [],
                model_used=f"{res.get('provider', '')}:{res.get('model_used', '')}",
                handoff_from=handoff_from,
            )
            replies.append(reply_msg)

            if handoff_count < max_handoffs:
                for next_bot, instr in self.parse_handoffs(res["text"], bot_id):
                    if handoff_count >= max_handoffs:
                        break
                    handoff_count += 1
                    queue.append((next_bot, bot_id, instr))

        await self.db.execute(
            "UPDATE workspace_threads SET updated_at = ? WHERE id = ?",
            (utc_now(), thread_id),
        )
        updated_thr = await self.db.fetchone("SELECT * FROM workspace_threads WHERE id = ?", (thread_id,))
        return {
            "user_message": user_msg,
            "replies": replies,
            "thread": updated_thr,
        }
