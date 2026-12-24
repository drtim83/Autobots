"""Async Telegram Gateway with allowlist security, /swarm, @bot routing, Topics, and Approve/Deny."""

from __future__ import annotations

import asyncio
import difflib
import io
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .agent_loop import AgentRunner
from .approvals import ApprovalManager
from .bot_registry import BotRegistry
from .config import ConfigManager
from .gmail_watcher import GmailWatcher
from .google_workspace import GoogleWorkspaceClient
from .library.curated_skills import CuratedSkillManager
from .llama_manager import LlamaManager
from .macos_service import MacServiceManager
from .memory import MemoryManager
from .microsoft_workspace import MicrosoftWorkspaceClient
from .scheduler import ProactiveScheduler
from .swarm import LOCAL_SWARM_META, SwarmOrchestrator, is_job_hunt_trigger, match_local_swarm_trigger
from .voice_transcriber import VoiceTranscriber


def _short_model_name(raw: str) -> str:
    """Turn long local GGUF snapshot paths into a clean, compact model label."""
    val = (raw or "").strip()
    if not val:
        return "local"
    if "/" in val or "\\" in val:
        val = Path(val).stem
    val = re.sub(
        r"(-(?:Uncensored|Aggressive|HauhauCS|Instruct|Chat|GGUF|Q\d+[_A-Z0-9]*|F16|BF16))+$",
        "",
        val,
        flags=re.IGNORECASE,
    )
    val = re.sub(r"-Uncensored.*", "", val, flags=re.IGNORECASE)
    val = val.strip("-_ ") or Path(raw).stem
    return val[:24]


def _chunk_text(text: str, limit: int = 3900) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    cur = text
    while cur:
        if len(cur) <= limit:
            chunks.append(cur)
            break
        split_at = cur.rfind("\n", 0, limit)
        if split_at <= 0:
            split_at = limit
        chunks.append(cur[:split_at])
        cur = cur[split_at:].lstrip("\n")
    return chunks


class TelegramGateway:
    """Connects Telegram chats and Forum Topics to the Autobots fleet."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        bots: BotRegistry,
        runner: AgentRunner,
        swarm: SwarmOrchestrator,
        approvals: ApprovalManager,
        llama_mgr: LlamaManager,
        memory: MemoryManager,
        skills: CuratedSkillManager,
        scheduler: ProactiveScheduler,
        mac_service: MacServiceManager | None = None,
        gmail_watcher: GmailWatcher | None = None,
        google_workspace: GoogleWorkspaceClient | None = None,
        microsoft_workspace: MicrosoftWorkspaceClient | None = None,
        voice_transcriber: VoiceTranscriber | None = None,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.bots = bots
        self.runner = runner
        self.swarm = swarm
        self.approvals = approvals
        self.llama_mgr = llama_mgr
        self.memory = memory
        self.skills = skills
        self.scheduler = scheduler
        self.mac_service = mac_service
        self.gmail_watcher = gmail_watcher
        self.google_workspace = google_workspace
        self.microsoft_workspace = microsoft_workspace
        self.voice_transcriber = voice_transcriber

        self._app: Application | None = None
        self._active_bot_by_chat: dict[str, str] = {}
        self._last_owner_chat_id: int | None = None
        self._running = False
        self._last_error = ""
        self._bot_username = ""

    @property
    def status(self) -> dict[str, Any]:
        return {
            "running": self._running,
            "username": self._bot_username,
            "error": self._last_error,
            "allowed_user_ids": self.cfg_mgr.config.telegram_allowed_user_ids,
        }

    def _is_authorized(self, user_id: int | None) -> bool:
        if user_id is None:
            return False
        allow = self.cfg_mgr.config.telegram_allowed_user_ids
        return bool(allow and user_id in allow)

    def _lookup_bot_handle(self, handle: str) -> tuple[str | None, list[str]]:
        """Resolve an @bot handle by exact ID or separator-stripped ID/name alias, else return close matches."""
        q = (handle or "").strip().lower()
        if not q:
            return None, []
        if self.bots.get_bot(q):
            return q, []
        all_bots = self.bots.list_bots()
        norm_q = re.sub(r"[-_]+", "", q)
        if norm_q:
            matches = []
            for b in all_bots:
                bid = str(b.get("id") or "")
                bname = str(b.get("name") or "")
                if norm_q == re.sub(r"[-_]+", "", bid.lower()) or norm_q == re.sub(r"[-_]+", "", bname.lower()):
                    matches.append(bid)
            if len(matches) == 1:
                return matches[0], []
        all_bot_ids = [str(b.get("id") or "") for b in all_bots if b.get("id")]
        suggestions = difflib.get_close_matches(q, all_bot_ids, n=3, cutoff=0.55)
        return None, suggestions

    def _resolve_target_bot(
        self, chat_id: int, thread_id: int | None, text: str
    ) -> tuple[str, str]:
        # 1. Explicit @botname prefix
        stripped = text.strip()
        if stripped.startswith("@"):
            parts = stripped.split(None, 1)
            candidate = parts[0][1:].rstrip(",:;.!?")
            resolved_id, _ = self._lookup_bot_handle(candidate)
            if resolved_id:
                rem = parts[1] if len(parts) > 1 else ""
                return resolved_id, rem

        # 2. Telegram Forum Topic mapping
        if thread_id is not None:
            mapped = self.cfg_mgr.config.telegram_topic_map.get(str(thread_id))
            if mapped and self.bots.get_bot(mapped):
                return mapped, stripped

        # 3. Chat's selected /use bot or default bot
        active = self._active_bot_by_chat.get(str(chat_id)) or self.cfg_mgr.config.default_bot_id
        if not self.bots.get_bot(active):
            all_b = self.bots.list_bots()
            active = all_b[0]["id"] if all_b else "optimus"
        return active, stripped

    def _resolve_target_bots(
        self, chat_id: int, thread_id: int | None, text: str
    ) -> tuple[list[str], str]:
        """Resolve multi-@mention teams (e.g. '@perceptor @wheeljack ...') or fallback to single bot."""
        stripped = (text or "").strip()
        found: list[str] = []
        for raw in re.findall(r"(?<![A-Za-z0-9._%+-])@([a-zA-Z0-9_-]+)", stripped):
            resolved_id, _ = self._lookup_bot_handle(raw)
            if resolved_id and resolved_id not in found:
                found.append(resolved_id)
            if len(found) >= 4:
                break
        if len(found) >= 2:
            return found, stripped
        single_bot, rem = self._resolve_target_bot(chat_id, thread_id, text)
        return [single_bot], rem

    async def start(self) -> None:
        token = self.cfg_mgr.get_secret("TELEGRAM_BOT_TOKEN").strip()
        if not token:
            self._running = False
            self._last_error = "No TELEGRAM_BOT_TOKEN configured."
            return
        await self.stop()
        try:
            app = Application.builder().token(token).concurrent_updates(True).build()
            app.add_handler(CommandHandler("start", self._cmd_start))
            app.add_handler(CommandHandler("help", self._cmd_help))
            app.add_handler(CommandHandler("pair", self._cmd_pair))
            app.add_handler(CommandHandler("bots", self._cmd_bots))
            app.add_handler(CommandHandler("use", self._cmd_use))
            app.add_handler(CommandHandler("newbot", self._cmd_newbot))
            app.add_handler(CommandHandler("model", self._cmd_model))
            app.add_handler(CommandHandler("lock_local", self._cmd_lock_local))
            app.add_handler(CommandHandler("think", self._cmd_think))
            app.add_handler(CommandHandler("screenshot", self._cmd_screenshot))
            app.add_handler(CommandHandler("awake", self._cmd_awake))
            app.add_handler(CommandHandler("gmail", self._cmd_gmail))
            app.add_handler(CommandHandler("google", self._cmd_google))
            app.add_handler(CommandHandler("outlook", self._cmd_outlook))
            app.add_handler(CommandHandler("status", self._cmd_status))
            app.add_handler(CommandHandler("swarm", self._cmd_swarm))
            app.add_handler(CommandHandler("swarm_status", self._cmd_swarm_status))
            app.add_handler(CommandHandler("swarm_stop", self._cmd_swarm_stop))
            app.add_handler(CommandHandler("jobhunt", self._cmd_jobhunt))
            app.add_handler(CommandHandler("brief", self._cmd_brief))
            app.add_handler(CommandHandler("prep", self._cmd_prep))
            app.add_handler(CommandHandler("ops", self._cmd_ops))
            app.add_handler(CommandHandler("watch", self._cmd_watch))
            app.add_handler(CommandHandler("review", self._cmd_review))
            app.add_handler(CommandHandler("kb", self._cmd_kb))
            app.add_handler(CommandHandler("delegate", self._cmd_delegate))
            app.add_handler(CommandHandler("memory", self._cmd_memory))
            app.add_handler(CommandHandler("skills", self._cmd_skills))
            app.add_handler(CommandHandler("cron", self._cmd_cron))
            app.add_handler(CallbackQueryHandler(self._on_callback))
            app.add_handler(
                MessageHandler(
                    (filters.TEXT | filters.PHOTO | filters.Document.ALL | filters.VOICE)
                    & ~filters.COMMAND,
                    self._on_message,
                )
            )

            await app.initialize()
            me = await app.bot.get_me()
            self._bot_username = me.username or ""
            await app.start()
            assert app.updater is not None
            await app.updater.start_polling(drop_pending_updates=True)
            self._app = app
            self._running = True
            self._last_error = ""

            self.approvals.set_telegram_notifier(self._notify_approval)
            self.swarm.set_start_callback(self._notify_swarm_start)
            self.swarm.set_completion_callback(self._notify_swarm_done)
            self.scheduler.set_notifier(self._notify_scheduler)
        except Exception as exc:
            self._running = False
            self._last_error = str(exc)

    async def stop(self) -> None:
        if self._app is not None:
            try:
                if self._app.updater and self._app.updater.running:
                    await self._app.updater.stop()
                await self._app.stop()
                await self._app.shutdown()
            except Exception:
                pass
            self._app = None
        self._running = False

    async def send_owner_message(self, text: str, chat_id: int | None = None) -> None:
        if not self._app or not self._running:
            return
        targets = (
            [chat_id]
            if chat_id
            else ([self._last_owner_chat_id] if self._last_owner_chat_id else self.cfg_mgr.config.telegram_allowed_user_ids)
        )
        for tid in targets:
            if not tid:
                continue
            for chunk in _chunk_text(text):
                try:
                    await self._app.bot.send_message(chat_id=tid, text=chunk)
                except Exception:
                    pass

    async def _notify_approval(self, record: dict[str, Any]) -> None:
        if not self._app or not self._running:
            return
        targets = (
            [self._last_owner_chat_id]
            if self._last_owner_chat_id
            else self.cfg_mgr.config.telegram_allowed_user_ids
        )
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Approve", callback_data=f"approve:{record['id']}"),
                    InlineKeyboardButton("Deny", callback_data=f"deny:{record['id']}"),
                ]
            ]
        )
        msg = (
            f"⚠️ Approval Requested by @{record['bot_id']}\n"
            f"ID: {record['id']}\n"
            f"Tool: {record['tool_name']}\n"
            f"Reason: {str(record['reason'])[:160]}\n"
            f"Args: {str(record['arguments_json'])[:220]}"
        )
        for tid in targets:
            if not tid:
                continue
            try:
                await self._app.bot.send_message(chat_id=tid, text=msg, reply_markup=kb)
            except Exception:
                pass

    async def _notify_swarm_start(self, run: dict[str, Any]) -> None:
        if run.get("source_channel") == "telegram":
            return
        msg = (
            f"🛸 Swarm started: {run['id']} (via {run.get('source_channel', 'web')})\n"
            f"Coordinator: @{run.get('coordinator_bot_id', 'optimus')}\n"
            f"Goal: {run.get('goal', '')}"
        )
        await self.send_owner_message(msg)

    async def _notify_swarm_done(self, run: dict[str, Any]) -> None:
        chat_id = int(run["source_chat_id"]) if run.get("source_chat_id") else None
        icon = "✅" if run.get("status") == "completed" else "❌"
        msg = (
            f"{icon} Swarm finished: {run['id']} ({run['status']})\n"
            f"Goal: {run['goal']}\n\n"
            f"{run.get('final_summary', '')}"
        )
        await self.send_owner_message(msg, chat_id=chat_id)

    async def _notify_scheduler(self, _bot_id: str, msg: str) -> None:
        await self.send_owner_message(msg)

    async def _guard(self, update: Update) -> bool:
        user = update.effective_user
        chat = update.effective_chat
        if user and self._is_authorized(user.id):
            if chat:
                self._last_owner_chat_id = chat.id
            return True
        if update.effective_message:
            uid = user.id if user else "unknown"
            if not self.cfg_mgr.config.telegram_allowed_user_ids:
                code = self.cfg_mgr.config.telegram_pairing_code
                if not code:
                    code = secrets.token_hex(3).upper()
                    self.cfg_mgr.save_config({"telegram_pairing_code": code})
                    print(f"[Autobots] Telegram pairing code: {code}", flush=True)
                await update.effective_message.reply_text(
                    f"Autobots pairing required.\nYour Telegram User ID: {uid}\n"
                    f"Add {uid} in Autobots Settings or retrieve the one-time pairing code "
                    "from Autobots Settings / server logs and run /pair <code>."
                )
            else:
                await update.effective_message.reply_text(
                    f"Unauthorized Telegram User ID ({uid}). Add your ID in Autobots Settings."
                )
        return False

    async def _cmd_pair(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        msg = update.effective_message
        if not user or not msg:
            return
        expected = self.cfg_mgr.config.telegram_pairing_code
        provided = " ".join(context.args or []).strip().upper()
        if expected and provided == expected:
            ids = list(set([*self.cfg_mgr.config.telegram_allowed_user_ids, user.id]))
            self.cfg_mgr.save_config({"telegram_allowed_user_ids": ids, "telegram_pairing_code": ""})
            self._last_owner_chat_id = update.effective_chat.id if update.effective_chat else user.id
            await msg.reply_text(f"Paired! User ID {user.id} is now authorized. Send /help to begin.")
        else:
            await msg.reply_text("Invalid pairing code.")

    async def _cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        await self._cmd_help(update, context)

    async def _cmd_help(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        help_text = (
            "🤖 Autobots Command Center (by Dr. Timothy Tok)\n\n"
            "• Chat normally to talk to your active bot, or prefix @botname <msg>\n"
            "• /bots — List all configured Autobots\n"
            "• /use <bot_id> — Switch active bot in this chat\n"
            "• /newbot <name> | <role> — Create a new bot\n"
            "• /model <local|flash|pro|auto|fallback> — Switch active bot routing\n"
            "• /lock_local <on|off> — Lock all bots strictly to local llama.cpp\n"
            "• /think <on|off> — Toggle local LLM <think> reasoning (OFF = 1-3s Fast Mode)\n"
            "• /screenshot — Capture Mac screen & send image right here\n"
            "• /awake <on|off> — Toggle Mac caffeinate keep-awake\n"
            "• /gmail [recruiter|otp|all] — Check recent recruiter/ATS emails\n"
            "• /google — Check or connect Google Workspace (Gmail/Calendar/Drive)\n"
            "• /outlook — Check or connect Outlook & UTP email/calendar\n"
            "• /status — System RAM, llama-server & fleet status\n"
            "• /swarm <goal> — Launch multi-agent Coordinator + Workers\n"
            "• /swarm_status [run_id] — Inspect swarm runs\n"
            "• /swarm_stop <run_id> — Stop a running swarm\n"
            "• /jobhunt — Launch 5-stage local Job Hunt Swarm (or just type 'job hunt')\n"
            "• /delegate <bot_id> <task> — Direct task handoff\n"
            "• /memory <query> — Search persistent FTS5 memory\n"
            "• /skills — List enabled curated & custom skills\n"
            "• /cron — List scheduled cron jobs"
        )
        if update.effective_message:
            await update.effective_message.reply_text(help_text)

    async def _cmd_bots(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        chat_id = update.effective_chat.id if update.effective_chat else 0
        active = self._active_bot_by_chat.get(str(chat_id), self.cfg_mgr.config.default_bot_id)
        lines = []
        for b in self.bots.list_bots():
            mark = "👉 " if b["id"] == active else ""
            lines.append(f"{mark}{b['avatar']} @{b['id']} — {b['role']} [{b['model_policy']}]")
        if update.effective_message:
            await update.effective_message.reply_text("\n".join(lines) or "No bots found.")

    async def _cmd_use(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        args = context.args or []
        if not args:
            await msg.reply_text("Usage: /use <bot_id>")
            return
        target = args[0].lstrip("@").lower()
        bot = self.bots.get_bot(target)
        if not bot:
            await msg.reply_text(f"Bot '{target}' not found. Run /bots to see available bots.")
            return
        chat_id = str(update.effective_chat.id if update.effective_chat else 0)
        self._active_bot_by_chat[chat_id] = bot["id"]
        await msg.reply_text(f"Active bot switched to {bot['avatar']} @{bot['id']} ({bot['model_policy']}).")

    async def _cmd_newbot(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        raw = " ".join(context.args or []).strip()
        if not raw:
            await msg.reply_text("Usage: /newbot <name> | <role>")
            return
        if "|" in raw:
            name, role = [p.strip() for p in raw.split("|", 1)]
        else:
            name, role = raw, "General AI Assistant"
        try:
            bot = self.bots.create_bot(
                {
                    "name": name,
                    "role": role,
                    "model_policy": "auto",
                    "enabled_tools": ["memory_recall", "memory_store", "web_search", "file_read"],
                }
            )
            await msg.reply_text(f"Created {bot['avatar']} @{bot['id']} ({bot['role']}). Use /use {bot['id']} to chat.")
        except Exception as exc:
            await msg.reply_text(f"Could not create bot: {exc}")

    async def _cmd_model(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        args = context.args or []
        if not args:
            await msg.reply_text("Usage: /model <local|flash|pro|auto|fallback>")
            return
        choice = args[0].lower()
        chat_id = str(update.effective_chat.id if update.effective_chat else 0)
        bot_id = self._active_bot_by_chat.get(chat_id, self.cfg_mgr.config.default_bot_id)
        try:
            if choice in ("flash", "pro"):
                self.bots.update_bot(bot_id, {"model_policy": "gemini", "gemini_tier": choice})
            elif choice in ("local", "gemini", "auto", "fallback"):
                self.bots.update_bot(bot_id, {"model_policy": choice})
            else:
                await msg.reply_text("Choose one of: local, flash, pro, auto, fallback")
                return
            await msg.reply_text(f"Updated @{bot_id} routing to: {choice}")
        except Exception as exc:
            await msg.reply_text(f"Could not update @{bot_id}: {exc}")

    async def _cmd_lock_local(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        args = context.args or []
        if not args:
            state = "ON" if self.cfg_mgr.config.lock_local_llm else "OFF"
            await msg.reply_text(
                f"🔒 Local-Only LLM Lock is currently: {state}\nUsage: /lock_local on  or  /lock_local off"
            )
            return
        choice = args[0].strip().lower()
        if choice in ("on", "true", "1", "yes"):
            self.cfg_mgr.save_config({"lock_local_llm": True})
            await msg.reply_text(
                "🔒 Local-Only LLM Lock enabled. All bots & Telegram chats now run strictly on local llama.cpp (Gemini disabled)."
            )
        elif choice in ("off", "false", "0", "no"):
            self.cfg_mgr.save_config({"lock_local_llm": False})
            await msg.reply_text("🔓 Local-Only LLM Lock disabled. Bots follow their individual model_policy.")
        else:
            await msg.reply_text("Usage: /lock_local <on|off>")

    async def _cmd_think(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        args = context.args or []
        if not args:
            state = "ON (Deep Reasoning)" if self.cfg_mgr.config.local_thinking_enabled else "OFF (Fast Mode)"
            await msg.reply_text(
                f"🧠 Local Thinking Mode is currently: {state}\nUsage: /think on  or  /think off"
            )
            return
        choice = args[0].strip().lower()
        if choice in ("on", "true", "1", "yes"):
            self.cfg_mgr.save_config({"local_thinking_enabled": True})
            await msg.reply_text(
                "🧠 Local Thinking Mode ON — deep <think> reasoning enabled for coding & analysis."
            )
        elif choice in ("off", "false", "0", "no"):
            self.cfg_mgr.save_config({"local_thinking_enabled": False})
            await msg.reply_text(
                "⚡ Local Thinking Mode OFF (Fast Mode) — rapid replies for daily Mac & Telegram commands."
            )
        else:
            await msg.reply_text("Usage: /think <on|off>")

    async def _cmd_status(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        st = await self.llama_mgr.status()
        runs = await self.swarm.list_runs(limit=5)
        running_swarms = sum(1 for r in runs if r["status"] == "running")
        gem = "configured" if self.cfg_mgr.get_secret("GEMINI_API_KEY") else "missing"
        lock_state = "ON (Gemini disabled)" if self.cfg_mgr.config.lock_local_llm else "OFF"
        think_state = "ON (Deep)" if self.cfg_mgr.config.local_thinking_enabled else "OFF (Fast)"
        svc = self.mac_service.status() if self.mac_service else {}
        la_on = "ON" if (svc.get("launch_agent") or {}).get("loaded") else "OFF"
        caf_on = "ON" if (svc.get("caffeinate") or {}).get("running") else "OFF"
        wh_on = "READY" if (self.voice_transcriber and self.voice_transcriber.status().get("ready")) else "NOT READY"
        gm_on = "ON" if self.cfg_mgr.config.gmail_watcher_enabled else "OFF"
        txt = (
            f"📊 Autobots Status\n"
            f"• Local llama-server: {'ONLINE' if st['healthy'] else 'OFFLINE'} (port {st['port']}, RAM {st['process_ram_mb']} MB)\n"
            f"• Local-Only Lock: {lock_state} | Thinking Mode: {think_state}\n"
            f"• Start at Login (launchd): {la_on} | Keep Awake: {caf_on}\n"
            f"• Offline Whisper Voice: {wh_on} | Gmail Watcher: {gm_on}\n"
            f"• Mac RAM: {st['system_ram_used_pct']}% used ({st['system_ram_available_gb']} GB free / {st['system_ram_total_gb']} GB)\n"
            f"• Gemini API: {gem}\n"
            f"• Registered Bots: {len(self.bots.list_bots())}\n"
            f"• Active Swarms: {running_swarms}"
        )
        if update.effective_message:
            await update.effective_message.reply_text(txt)

    async def _cmd_screenshot(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        dest = self.cfg_mgr.home / "logs" / f"tg_shot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        proc = await asyncio.create_subprocess_exec(
            "screencapture",
            "-x",
            str(dest),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err_b = await asyncio.wait_for(proc.communicate(), timeout=15.0)
        if proc.returncode != 0 or not dest.is_file():
            err_txt = err_b.decode(errors="replace").strip()
            await msg.reply_text(
                f"Screenshot failed ({err_txt or 'Screen Recording permission needed'}). "
                "Enable Autobots in System Settings → Privacy & Security → Screen & System Audio Recording."
            )
            return
        with open(dest, "rb") as fh:
            await msg.reply_photo(photo=fh, caption=f"🖥️ Mac Screenshot ({dest.name})")

    async def _cmd_awake(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        if self.mac_service is None:
            await msg.reply_text("MacServiceManager unavailable.")
            return
        args = context.args or []
        if not args:
            st = self.mac_service.get_caffeinate_status()
            await msg.reply_text(
                f"☕ Keep Mac Awake (caffeinate): {'ON' if st['running'] else 'OFF'}\nUsage: /awake on  or  /awake off"
            )
            return
        choice = args[0].strip().lower()
        if choice in ("on", "true", "1", "yes"):
            st = self.mac_service.set_caffeinate(True)
            await msg.reply_text(f"☕ Keep Mac Awake enabled (caffeinate PID {st.get('pid')}).")
        elif choice in ("off", "false", "0", "no"):
            self.mac_service.set_caffeinate(False)
            await msg.reply_text("😴 Keep Mac Awake disabled.")
        else:
            await msg.reply_text("Usage: /awake <on|off>")

    async def _cmd_google(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        if self.google_workspace is None:
            await msg.reply_text("Google Workspace client unavailable.")
            return
        st = self.google_workspace.status()
        if st["connected"]:
            await msg.reply_text(
                f"✅ Google Workspace connected ({st.get('email') or 'authorized'}).\n"
                "Tools ready: Gmail, Calendar, Drive, Docs, Sheets, Slides."
            )
            return
        if not st["client_secret_found"]:
            await msg.reply_text(
                "⚠️ Google OAuth client_secret_*.json not found in ~/Downloads.\n"
                f"Download Desktop OAuth JSON from Google Cloud Console, then open:\n{st['oauth_start_url']}"
            )
            return
        await msg.reply_text(
            f"🔐 Google OAuth client secret ready!\nOpen this link on your Mac to sign in once:\n{st['oauth_start_url']}"
        )

    async def _cmd_outlook(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        if self.microsoft_workspace is None:
            await msg.reply_text("Microsoft Workspace client unavailable.")
            return
        st = self.microsoft_workspace.status()
        accts = st.get("accounts") or {}
        connected_lines = [
            f"• {k}: {v.get('email') or 'connected'}"
            for k, v in accts.items()
            if v.get("connected")
        ]
        if connected_lines:
            await msg.reply_text(
                "✅ Microsoft Graph Connected:\n"
                + "\n".join(connected_lines)
                + f"\n\nAdd/re-link Outlook: {st['oauth_urls']['outlook']}\nAdd/re-link UTP: {st['oauth_urls']['utp']}"
            )
            return
        desk = "installed (desktop fallback active for Legacy Outlook / Apple Mail)" if st["desktop_outlook_installed"] else "not installed"
        if not st["client_configured"]:
            await msg.reply_text(
                f"📧 Microsoft Outlook desktop: {desk}\n"
                f"To enable Cloud Graph OAuth (works on Mac + Oracle Cloud), configure your free Azure Client ID first:\n"
                f"{st['oauth_urls']['outlook']}"
            )
            return
        await msg.reply_text(
            f"🔐 Azure OAuth Client ready!\n"
            f"Sign in Outlook: {st['oauth_urls']['outlook']}\n"
            f"Sign in UTP: {st['oauth_urls']['utp']}"
        )

    async def _cmd_gmail(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        qkind = (context.args[0].strip().lower() if context.args else "recruiter")
        if self.google_workspace and self.google_workspace.is_connected():
            q_map = {
                "recruiter": "(interview OR shortlisted OR screening OR recruiter OR application OR \"Thank you for applying\")",
                "otp": "(verification code OR OTP OR security code OR verify your email)",
                "all": "in:inbox",
            }
            try:
                items = await self.google_workspace.gmail_search(q_map.get(qkind, qkind), max_results=6)
                if not items:
                    await msg.reply_text(f"📭 No recent Gmail messages matching '{qkind}'.")
                    return
                lines = [f"📩 Recent Gmail ({qkind}):"]
                for i, m in enumerate(items, 1):
                    lines.append(f"{i}. {m['subject']}\n   {m['from']}\n   {m.get('snippet', '')[:160]}")
                for chunk in _chunk_text("\n\n".join(lines)):
                    await msg.reply_text(chunk)
                return
            except Exception as exc:
                await msg.reply_text(f"Gmail API error: {exc}")
                return
        if self.gmail_watcher is None:
            await msg.reply_text("Gmail watcher unavailable.")
            return
        res = await self.gmail_watcher.fetch_recent(query_kind=qkind, limit=6)
        if not res.get("ok"):
            await msg.reply_text(str(res.get("error") or "Gmail check failed."))
            return
        items = res.get("messages") or []
        if not items:
            await msg.reply_text(f"📭 No recent Gmail messages matching '{qkind}'.")
            return
        lines = [f"📩 Recent Gmail ({qkind}):"]
        for i, m in enumerate(items, 1):
            tags = ",".join(m.get("tags") or []) or "mail"
            lines.append(f"{i}. [{tags}] {m['subject']}\n   {m['from']}\n   {m.get('snippet', '')[:160]}")
        for chunk in _chunk_text("\n\n".join(lines)):
            await msg.reply_text(chunk)

    async def _cmd_swarm(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        goal = " ".join(context.args or []).strip()
        if not goal:
            await msg.reply_text("Usage: /swarm <goal description>")
            return
        chat_id = str(update.effective_chat.id if update.effective_chat else "")
        run = await self.swarm.start_swarm(
            goal=goal,
            coordinator_bot_id="optimus",
            source_channel="telegram",
            source_chat_id=chat_id,
        )
        await msg.reply_text(
            f"🛸 Swarm started: `{run['id']}`\n"
            f"Goal: {goal}\n"
            f"Track live in the Desktop UI or run `/swarm_status {run['id']}`."
        )

    async def _cmd_swarm_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        args = context.args or []
        if args:
            run = await self.swarm.get_run(args[0])
            if not run:
                await msg.reply_text("Swarm run not found.")
                return
            lines = [f"🛸 {run['id']} — {run['status']}\nGoal: {run['goal']}"]
            for t in run.get("tasks", []):
                lines.append(f"• @{t['worker_bot_id']} ({t['role']}): {t['status']}")
            await msg.reply_text("\n".join(lines))
            return
        runs = await self.swarm.list_runs(limit=5)
        lines = [f"• {r['id']} [{r['status']}] {r['goal'][:60]}" for r in runs]
        await msg.reply_text("\n".join(lines) or "No swarm runs yet.")

    async def _cmd_swarm_stop(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        args = context.args or []
        if not msg or not args:
            if msg:
                await msg.reply_text("Usage: /swarm_stop <run_id>")
            return
        try:
            run = await self.swarm.stop_swarm(args[0])
            await msg.reply_text(f"Stopped swarm {run['id']}.")
        except Exception as exc:
            await msg.reply_text(f"Error: {exc}")

    async def _cmd_jobhunt(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        chat = update.effective_chat
        if not msg or not chat:
            return
        goal = " ".join(context.args or []).strip() or "job hunt"
        try:
            run = await self.swarm.start_job_hunt_swarm(
                goal=goal,
                source_channel="telegram",
                source_chat_id=str(chat.id),
            )
            await msg.reply_text(
                f"🎯 Job Hunt Swarm launched ({run['id']}) on 100% local Qwen3-4B (5 stages):\n"
                "1. @job-hunter — Gmail Dedup & LinkedIn Triage\n"
                "2. @browser-agent — LinkedIn Easy Apply Batch\n"
                "3. @browser-agent — External ATS Autofill & Keychain Login\n"
                "4. @job-hunter — Tracker Update (applied_jobs.json)\n"
                "5. @job-hunter — Executive Summary & 1-Tap Links"
            )
        except Exception as exc:
            await msg.reply_text(f"Error launching Job Hunt Swarm: {exc}")

    async def _launch_local_swarm_reply(self, msg: Any, chat_id: int, kind: str, arg: str = "") -> None:
        meta = LOCAL_SWARM_META[kind]
        try:
            run = await self.swarm.start_local_swarm(
                kind=kind,
                arg=arg,
                source_channel="telegram",
                source_chat_id=str(chat_id),
            )
            await msg.reply_text(
                f"{meta['emoji']} {meta['title']} launched ({run['id']}) on 100% local Qwen3-4B.\n"
                f"Coordinator: @{meta['bot']}\n"
                "Final report will arrive here on completion."
            )
        except Exception as exc:
            await msg.reply_text(f"Error launching {meta['title']}: {exc}")

    async def _cmd_brief(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg, chat = update.effective_message, update.effective_chat
        if msg and chat:
            await self._launch_local_swarm_reply(msg, chat.id, "briefing", "")

    async def _cmd_prep(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg, chat = update.effective_message, update.effective_chat
        if not msg or not chat:
            return
        company = " ".join(context.args or []).strip()
        if not company:
            await msg.reply_text("Usage: /prep <company>")
            return
        await self._launch_local_swarm_reply(msg, chat.id, "prep", company)

    async def _cmd_ops(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg, chat = update.effective_message, update.effective_chat
        if msg and chat:
            await self._launch_local_swarm_reply(msg, chat.id, "ops", "")

    async def _cmd_watch(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg, chat = update.effective_message, update.effective_chat
        if not msg or not chat:
            return
        arg = " ".join(context.args or []).strip() or "list"
        await self._launch_local_swarm_reply(msg, chat.id, "watch", arg)

    async def _cmd_review(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg, chat = update.effective_message, update.effective_chat
        if not msg or not chat:
            return
        query = " ".join(context.args or []).strip()
        if not query:
            await msg.reply_text("Usage: /review <filename or Drive query>")
            return
        await self._launch_local_swarm_reply(msg, chat.id, "review", query)

    async def _cmd_kb(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg, chat = update.effective_message, update.effective_chat
        if not msg or not chat:
            return
        arg = " ".join(context.args or []).strip() or "list"
        await self._launch_local_swarm_reply(msg, chat.id, "kb", arg)

    async def _cmd_delegate(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        args = context.args or []
        if not msg or len(args) < 2:
            if msg:
                await msg.reply_text("Usage: /delegate <bot_id> <task>")
            return
        bot_id = args[0].lstrip("@").lower()
        task = " ".join(args[1:])
        try:
            res = await self.runner.run_turn(
                bot_id=bot_id,
                user_message=task,
                channel="telegram",
                external_ref=str(update.effective_chat.id if update.effective_chat else "tg"),
            )
            short_model = _short_model_name(res["model_used"])
            for chunk in _chunk_text(f"🤖 @{bot_id} ({short_model}):\n{res['text']}"):
                await msg.reply_text(chunk)
        except Exception as exc:
            await msg.reply_text(f"Error: {exc}")

    async def _cmd_memory(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        if not msg:
            return
        query = " ".join(context.args or []).strip()
        chat_id = str(update.effective_chat.id if update.effective_chat else 0)
        bot_id = self._active_bot_by_chat.get(chat_id, self.cfg_mgr.config.default_bot_id)
        items = (
            await self.memory.recall(bot_id, query, limit=8)
            if query
            else await self.memory.list_memories(bot_id, limit=8)
        )
        txt = "\n".join(f"• {m['content'][:160]}" for m in items) or "No memories found."
        await msg.reply_text(txt)

    async def _cmd_skills(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        all_sk = self.skills.list_all_skills()
        txt = "\n".join(f"• [{s['source']}] {s['name']} ({s['slug']})" for s in all_sk)
        if update.effective_message:
            await update.effective_message.reply_text(txt or "No skills.")

    async def _cmd_cron(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        jobs = await self.scheduler.list_jobs()
        txt = "\n".join(
            f"• {j['name']} (@{j['bot_id']}) `{j['cron_expr']}` {'ON' if j['enabled'] else 'PAUSED'}"
            for j in jobs
        )
        if update.effective_message:
            await update.effective_message.reply_text(txt or "No cron jobs scheduled.")

    async def _on_callback(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        q = update.callback_query
        if not q or not q.data:
            return
        if q.data.startswith(("approve:", "deny:")):
            action, aid = q.data.split(":", 1)
            approved = action == "approve"
            try:
                existing = await self.approvals.db.fetchone(
                    "SELECT * FROM approvals WHERE id = ?", (aid,)
                )
                if existing and existing.get("status") != "pending":
                    await q.answer(f"Already {existing['status']}.")
                    await q.edit_message_text(
                        f"ℹ️ Approval {aid} was already {existing['status']} "
                        f"(via {existing.get('resolved_by') or 'system'})."
                    )
                    return
                updated = await self.approvals.resolve(aid, approved=approved, resolved_by="telegram")
                await q.answer("✅ Approved!" if approved else "❌ Denied")
                await q.edit_message_text(
                    f"{'✅ Approved' if approved else '❌ Denied'} {updated.get('tool_name', '')} ({aid}) via Telegram."
                )
            except Exception as exc:
                await q.answer(f"Approval error: {exc}", show_alert=True)
                await q.edit_message_text(f"Approval error: {exc}")
        else:
            await q.answer()

    async def _on_message(self, update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._guard(update):
            return
        msg = update.effective_message
        chat = update.effective_chat
        if not msg or not chat:
            return

        raw_text = msg.text or msg.caption or ""
        voice_prefix = ""
        media_parts: list[dict[str, Any]] = []

        if msg.photo:
            f = await msg.photo[-1].get_file()
            data = bytes(await f.download_as_bytearray())
            media_parts.append({"data": data, "mime_type": "image/jpeg"})
            if not raw_text:
                raw_text = "Analyze this image."
        elif msg.voice:
            f = await msg.voice.get_file()
            data = bytes(await f.download_as_bytearray())
            if self.voice_transcriber and self.voice_transcriber.status().get("ready"):
                try:
                    transcript = await self.voice_transcriber.transcribe_bytes(data, ".ogg")
                    if transcript:
                        raw_text = f"{raw_text}\n{transcript}".strip() if raw_text else transcript
                        voice_prefix = f"🎙️ Heard: {transcript}\n\n"
                except Exception:
                    transcript = ""
            if not raw_text:
                media_parts.append({"data": data, "mime_type": "audio/ogg"})
                raw_text = "Listen to this voice message and respond."
        elif msg.document:
            f = await msg.document.get_file()
            data = bytes(await f.download_as_bytearray())
            mime = msg.document.mime_type or "application/octet-stream"
            fname = msg.document.file_name or "document"
            if mime.startswith("text/") or fname.lower().endswith((".md", ".txt", ".json", ".py")):
                snippet = data.decode("utf-8", errors="replace")[:12000]
                raw_text = f"{raw_text}\n\n[Attached file: {fname}]\n{snippet}".strip()
            elif mime == "application/pdf" or fname.lower().endswith(".pdf"):
                def _extract_pdf() -> str:
                    from pypdf import PdfReader

                    reader = PdfReader(io.BytesIO(data))
                    pages = [
                        f"--- Page {i} ---\n{(p.extract_text() or '').strip()}"
                        for i, p in enumerate(reader.pages[:12], 1)
                    ]
                    return "\n".join(pages)[:14000]

                try:
                    pdf_text = await asyncio.to_thread(_extract_pdf)
                    raw_text = f"{raw_text}\n\n[Attached PDF: {fname}]\n{pdf_text}".strip()
                except Exception:
                    media_parts.append({"data": data, "mime_type": mime})
                    if not raw_text:
                        raw_text = f"Analyze attached PDF: {fname}"
            else:
                media_parts.append({"data": data, "mime_type": mime})
                if not raw_text:
                    raw_text = f"Analyze attached file: {fname}"

        if not raw_text.strip():
            return

        if not msg.photo and not msg.voice and not msg.document:
            low = raw_text.strip().lower()
            explicit_keywords = {"approve", "approved", "deny", "denied", "reject"}
            reply_keywords = {"yes", "allow", "no"}
            if low in explicit_keywords or low in reply_keywords:
                pending = await self.approvals.list_approvals(status="pending", limit=5)
                if pending:
                    target = None
                    reply_txt = getattr(getattr(msg, "reply_to_message", None), "text", "") or ""
                    m_id = re.search(r"apr_[a-f0-9]+", reply_txt)
                    if m_id:
                        aid = m_id.group(0)
                        target = next((p for p in pending if p.get("id") == aid), None)
                    elif low in explicit_keywords and len(pending) == 1:
                        target = pending[0]
                    if target is not None:
                        approved = low in {"approve", "approved", "yes", "allow"}
                        await self.approvals.resolve(
                            target["id"], approved=approved, resolved_by="telegram"
                        )
                        await msg.reply_text(
                            f"{'✅ Approved' if approved else '❌ Denied'} {target.get('tool_name', '')} ({target['id']}) via Telegram."
                        )
                        return

        stripped_raw = raw_text.strip()
        if stripped_raw.startswith("@"):
            first_tok = stripped_raw.split(None, 1)[0].rstrip(",:;.!?")
            handle = first_tok[1:]
            if handle and handle.lower() != self._bot_username.lower():
                resolved_id, suggestions = self._lookup_bot_handle(handle)
                if resolved_id is None:
                    if suggestions:
                        sugg_txt = ", ".join("@" + s for s in suggestions)
                        await msg.reply_text(
                            f"❓ Unknown bot '@{handle}'. Did you mean {sugg_txt}?\n"
                            "Message was NOT forwarded to @optimus for safety. Please resend with the exact @bot handle."
                        )
                    else:
                        avail = ", ".join("@" + b["id"] for b in self.bots.list_bots())
                        await msg.reply_text(
                            f"❓ Unknown bot '@{handle}'. Available bots: {avail}\n"
                            "Message was NOT forwarded to @optimus for safety. Please resend with an exact @bot handle."
                        )
                    return

        if not msg.photo and not msg.voice and not msg.document and is_job_hunt_trigger(raw_text):
            try:
                run = await self.swarm.start_job_hunt_swarm(
                    goal=raw_text.strip(),
                    source_channel="telegram",
                    source_chat_id=str(chat.id),
                )
                await msg.reply_text(
                    f"🎯 Job Hunt Swarm launched ({run['id']}) on 100% local Qwen3-4B (5 stages):\n"
                    "1. @job-hunter — Gmail Dedup & LinkedIn Triage\n"
                    "2. @browser-agent — LinkedIn Easy Apply Batch\n"
                    "3. @browser-agent — External ATS Autofill & Keychain Login\n"
                    "4. @job-hunter — Tracker Update (applied_jobs.json)\n"
                    "5. @job-hunter — Executive Summary & 1-Tap Links"
                )
            except Exception as exc:
                await msg.reply_text(f"Error launching Job Hunt Swarm: {exc}")
            return

        if not msg.photo and not msg.voice and not msg.document:
            ls_match = match_local_swarm_trigger(raw_text)
            if ls_match:
                ls_kind, ls_arg = ls_match
                await self._launch_local_swarm_reply(msg, chat.id, ls_kind, ls_arg)
                return

        target_bots, cleaned_text = self._resolve_target_bots(
            chat.id, getattr(msg, "message_thread_id", None), raw_text
        )
        await chat.send_action("typing")
        prior_notes: list[str] = []
        ext_ref_base = f"{chat.id}:{getattr(msg, 'message_thread_id', '')}"
        for idx_bot, bot_id in enumerate(target_bots):
            try:
                prompt_text = cleaned_text or raw_text
                if prior_notes:
                    prompt_text = (
                        f"{prompt_text}\n\n[Previous Mate replies in this thread]\n"
                        + "\n\n".join(prior_notes)
                    )
                res = await self.runner.run_turn(
                    bot_id=bot_id,
                    user_message=prompt_text,
                    channel="telegram",
                    external_ref=ext_ref_base,
                    media_parts=(media_parts or None) if idx_bot == 0 else None,
                )
                prior_notes.append(f"@{bot_id}: {res['text']}")
                bot_obj = self.bots.get_bot(bot_id)
                avatar = (bot_obj.get("avatar") if bot_obj else None) or "🤖"
                prefix = voice_prefix if idx_bot == 0 else ""
                header = f"{avatar} @{bot_id}\n{prefix}"
                for chunk in _chunk_text(header + res["text"]):
                    await msg.reply_text(chunk)
                for att in res.get("attachments") or []:
                    ap = Path(att["path"])
                    if not ap.is_file():
                        continue
                    with open(ap, "rb") as fh:
                        if att["kind"] == "photo":
                            await msg.reply_photo(photo=fh, caption=ap.name)
                        else:
                            await msg.reply_document(document=fh, filename=ap.name)
            except Exception as exc:
                await msg.reply_text(f"Error from @{bot_id}: {exc}")
