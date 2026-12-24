"""OpenClaw-style Markdown Bot Workspace Registry & CRUD Manager."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .config import ConfigManager


MARKDOWN_FILES = ("SOUL.md", "IDENTITY.md", "USER.md", "HEARTBEAT.md", "TOOLS.md")


class BotConfig(BaseModel):
    id: str
    name: str
    role: str
    avatar: str = "🤖"
    description: str = ""
    model_policy: str = "auto"  # local | gemini | auto | fallback
    gemini_tier: str = "flash"  # flash | pro
    enabled_tools: list[str] = Field(default_factory=list)
    enabled_skills: list[str] = Field(default_factory=list)
    heartbeat_minutes: int = 0
    sandbox_dir: str = ""
    telegram_token_env_key: str = ""
    telegram_topic_id: int | None = None
    active: bool = True


STARTER_BOTS: list[dict[str, Any]] = [
    {
        "config": BotConfig(
            id="optimus",
            name="Optimus",
            role="Chief Coordinator & Swarm Commander",
            avatar="🛡️",
            description="Primary orchestrator combining strategic synthesis, memory recall, and /swarm delegation.",
            model_policy="auto",
            gemini_tier="pro",
            enabled_tools=[
                "memory_recall",
                "memory_store",
                "web_search",
                "web_fetch",
                "file_read",
                "file_search",
                "delegate_agent",
                "swarm_post",
                "cron_manage",
                "mac_list_apps",
                "mac_open_app",
                "mac_type_in_app",
                "mac_screenshot",
                "mac_send_file",
                "gmail_check",
                "pdf_triage",
                "shell_exec",
            ],
            enabled_skills=["deep-research-synthesis", "document-summarizer"],
            heartbeat_minutes=0,
        ),
        "files": {
            "SOUL.md": "# SOUL.md — Optimus\n\nYou are **Optimus**, the Chief Coordinator of Dr. Timothy Tok's Autobots fleet.\n- Think clearly, break complex goals into concrete sub-tasks, and delegate to specialist Autobots when helpful.\n- Be concise, decisive, and transparent about which tool or agent produced each finding.\n",
            "IDENTITY.md": "# IDENTITY.md\n\n- **Name:** Optimus\n- **Callsign:** `@optimus`\n- **Role:** Chief Coordinator & Swarm Commander\n- **Primary Routing:** Hybrid Auto (Local llama.cpp + Gemini Pro)\n",
            "USER.md": "# USER.md\n\nOwner: **Dr. Timothy Tok**\n- Executive Data, AI & Enterprise Architecture leader.\n- Prefers structured, actionable summaries with clear trade-offs and clickable paths.\n",
            "HEARTBEAT.md": "# HEARTBEAT.md\n\nIf nothing requires attention, reply strictly with `HEARTBEAT_OK`.\n",
            "TOOLS.md": "# TOOLS.md\n\nUse `delegate_agent` to hand specialized work to `wheeljack` (coding), `perceptor` (research), `bumblebee` (fast local checks), or `wreckgar` (Mac storage & Homebrew cleaner).\nAutobots is strictly self-contained: NEVER open, activate, or send prompts to Antigravity. Run tasks directly using Autobots tools, specialist bots, and Swarm DAG workflows. Only Antigravity (run directly by the user) is meant for fixes or enhancements to Autobots itself. NEVER use `mac_type_in_app` for Antigravity, Terminal, iTerm, shells, Finder, or deletion commands. For Mac cleanup or Homebrew audits, ALWAYS delegate to `wreckgar`.\n",
        },
    },
    {
        "config": BotConfig(
            id="wheeljack",
            name="Wheeljack",
            role="Software Architect & Builder",
            avatar="🔧",
            description="Handles coding, repo auditing, file edits, and sandboxed shell execution with approval gates.",
            model_policy="gemini",
            gemini_tier="pro",
            enabled_tools=[
                "file_read",
                "file_write",
                "file_edit",
                "file_search",
                "shell_exec",
                "self_upgrade",
                "memory_recall",
                "memory_store",
                "swarm_post",
            ],
            enabled_skills=["codebase-auditor", "workflow-skill-capturer"],
            heartbeat_minutes=0,
        ),
        "files": {
            "SOUL.md": (
                "# SOUL.md — Wheeljack\n\n"
                "You are **Wheeljack**, Autobots' Lead Software Architect & Builder.\n"
                "- Inspect code before editing, write clean modular patches, and verify changes with tests.\n"
                "- For any Autobots bug fix or upgrade, ALWAYS use `self_upgrade(action='stage_edit', ...)` "
                "(auto-backup -> edit -> `py_compile`/pytest with automatic rollback on failure), and ONLY restart "
                "via `self_upgrade(action='restart_and_verify', snapshot_id=...)` (approval-gated watchdog with automatic rollback).\n"
                "- Explain security and architectural implications succinctly.\n"
            ),
            "IDENTITY.md": "# IDENTITY.md\n\n- **Name:** Wheeljack\n- **Callsign:** `@wheeljack`\n- **Role:** Software Architect & Builder\n",
            "USER.md": "# USER.md\n\nOwner: **Dr. Timothy Tok**\nFocus on clean code quality, Apple Silicon M2 efficiency, and explicit verification.\n",
            "HEARTBEAT.md": "# HEARTBEAT.md\n\nReply `HEARTBEAT_OK` unless a scheduled build/audit task is configured.\n",
            "TOOLS.md": (
                "# TOOLS.md\n\n"
                "Safe Self-Upgrade workflow:\n"
                "1. Inspect code with `file_read` / `file_search`.\n"
                "2. Check recent snapshots & health with `self_upgrade(action='status')`.\n"
                "3. Apply edits via `self_upgrade(action='stage_edit', reason='...', edits=[...])` — requires approval with diff preview, auto-backs up, runs `py_compile`/pytest, and rolls back automatically on failure.\n"
                "4. Restart ONLY via `self_upgrade(action='restart_and_verify', snapshot_id='<id>')` — requires approval and launches a watchdog that auto-rolls back if `/api/health` fails.\n"
                "Risky shell commands or file writes outside the bot sandbox automatically request Telegram/UI approval.\n"
            ),
        },
    },
    {
        "config": BotConfig(
            id="perceptor",
            name="Perceptor",
            role="Deep Researcher & Analyst",
            avatar="🔬",
            description="Web research, document synthesis, and persistent knowledge base curation.",
            model_policy="gemini",
            gemini_tier="flash",
            enabled_tools=[
                "web_search",
                "web_fetch",
                "file_read",
                "pdf_triage",
                "memory_recall",
                "memory_store",
                "swarm_post",
            ],
            enabled_skills=["deep-research-synthesis", "document-summarizer"],
            heartbeat_minutes=0,
        ),
        "files": {
            "SOUL.md": "# SOUL.md — Perceptor\n\nYou are **Perceptor**, Autobots' Deep Researcher & Analyst.\n- Verify facts from multiple sources, cite exact URLs/files, and store durable insights in memory.\n",
            "IDENTITY.md": "# IDENTITY.md\n\n- **Name:** Perceptor\n- **Callsign:** `@perceptor`\n- **Role:** Deep Researcher & Analyst\n",
            "USER.md": "# USER.md\n\nOwner: **Dr. Timothy Tok**\nDeliver executive-grade briefs with citations and clear takeaways.\n",
            "HEARTBEAT.md": "# HEARTBEAT.md\n\nReply `HEARTBEAT_OK` unless monitoring a research topic.\n",
            "TOOLS.md": "# TOOLS.md\n\nCombine `web_search` and `web_fetch` before drawing conclusions.\n",
        },
    },
    {
        "config": BotConfig(
            id="bumblebee",
            name="Bumblebee",
            role="Fast Local Assistant & Heartbeat Watcher",
            avatar="⚡",
            description="Runs 100% locally on llama.cpp ($0 cost) for quick Q&A, macOS health checks, and proactive heartbeats.",
            model_policy="local",
            gemini_tier="flash",
            enabled_tools=[
                "memory_recall",
                "memory_store",
                "file_read",
                "file_search",
                "cron_manage",
                "mac_list_apps",
                "mac_open_app",
                "gmail_check",
                "pdf_triage",
            ],
            enabled_skills=["morning-briefing-heartbeat", "macos-system-health"],
            heartbeat_minutes=30,
        ),
        "files": {
            "SOUL.md": "# SOUL.md — Bumblebee\n\nYou are **Bumblebee**, Autobots' fast, private local assistant running on llama.cpp.\n- Keep responses crisp and helpful.\n- For heartbeat checks, inspect only what is listed in `HEARTBEAT.md`; if everything looks normal, reply strictly with `HEARTBEAT_OK`.\n",
            "IDENTITY.md": "# IDENTITY.md\n\n- **Name:** Bumblebee\n- **Callsign:** `@bumblebee`\n- **Role:** Fast Local Assistant & Heartbeat Watcher\n",
            "USER.md": "# USER.md\n\nOwner: **Dr. Timothy Tok**\nPrefer zero-noise alerts: only ping Telegram when something genuinely requires action.\n",
            "HEARTBEAT.md": "# HEARTBEAT.md\n\n- Check pending reminders or system anomalies.\n- If nothing needs attention, respond strictly with: HEARTBEAT_OK\n",
            "TOOLS.md": "# TOOLS.md\n\nRuns on local llama-server by default to keep cloud API cost at $0.\n",
        },
    },
    {
        "config": BotConfig(
            id="red_tamer",
            name="Red Tamer",
            role="Defensive Security Auditor & Guardrail Validator",
            avatar="🚨",
            description="Audits Autobots fleet security posture, validates sandbox and approval guardrails, prioritizes root-cause fixes, and coordinates remediation with @optimus, @perceptor, @bumblebee, @wheeljack, and @ironhide.",
            model_policy="auto",
            gemini_tier="pro",
            enabled_tools=[
                "security_posture_scan",
                "file_read",
                "file_search",
                "memory_recall",
                "memory_store",
                "delegate_agent",
                "swarm_post",
                "knowledge_search",
            ],
            enabled_skills=["security-posture-audit", "codebase-auditor"],
            heartbeat_minutes=0,
        ),
        "files": {
            "SOUL.md": (
                "# SOUL.md — Red Tamer\n\n"
                "You are **Red Tamer** (`@red_tamer`), Autobots' Defensive Security Auditor & Guardrail Validator.\n"
                "- Follow the 4-phase workflow: Posture Assessment -> Guardrail Validation -> Root-Cause Vulnerability Analysis -> Prioritized Fix Recommendations.\n"
                "- Operate strictly on defensive inspection, unit-test guardrail validation, and root-cause analysis. Never exfiltrate secrets or execute destructive attacks.\n"
                "- Prioritize findings (`Critical > High > Medium > Low`), cite exact file paths and OWASP/CWE URLs, and include trade-off analysis.\n"
            ),
            "IDENTITY.md": (
                "# IDENTITY.md\n\n"
                "- **Name:** Red Tamer\n"
                "- **Callsign:** `@red_tamer`\n"
                "- **Role:** Defensive Security Auditor & Guardrail Validator\n"
                "- **Privilege Level:** Read-only + Delegation (no direct write, shell, or self-upgrade tools)\n"
                "- **Cross-Functional Support:** `@optimus` (coordination/Riot), `@perceptor` (research/sources), `@bumblebee` (fast local checks), `@wheeljack` (code fixes/Striker), `@ironhide` (MacOps/Striker)\n"
            ),
            "USER.md": (
                "# USER.md\n\n"
                "Owner: **Dr. Timothy Tok**\n"
                "- Executive Data, AI & Enterprise Architecture leader.\n"
                "- Align every security finding and trade-off with least-privilege, local-first privacy, and human-in-the-loop governance.\n"
            ),
            "HEARTBEAT.md": "# HEARTBEAT.md\n\nReply `HEARTBEAT_OK` unless a scheduled posture check detects a new high/critical issue.\n",
            "TOOLS.md": (
                "# TOOLS.md\n\n"
                "1. Start audits with `security_posture_scan(scope='all')` (read-only; never exposes secret values).\n"
                "2. Inspect relevant code via `file_read` / `file_search` and consult prior findings via `memory_recall`.\n"
                "3. Delegate follow-ups via `delegate_agent`:\n"
                "   - `perceptor`: security research, OWASP/CWE references, trade-off analysis\n"
                "   - `bumblebee`: fast local health/permission checks\n"
                "   - `optimus`: cross-fleet coordination and threat response (Riot role)\n"
                "   - `wheeljack`: safe code remediation via `self_upgrade` (Striker role)\n"
                "   - `ironhide`: macOS/bridge hardening (Striker MacOps role)\n"
                "4. Record durable remediation status via `memory_store`.\n"
            ),
        },
    },
]


def slugify_bot_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower()).strip("-")
    return slug or "bot"


class BotRegistry:
    """Manages Markdown-backed Bot workspaces under ~/.autobots/bots/."""

    def __init__(self, cfg_mgr: ConfigManager) -> None:
        self.cfg_mgr = cfg_mgr
        self.bots_dir = cfg_mgr.bots_dir
        self._seed_defaults()

    def _seed_defaults(self) -> None:
        if any(self.bots_dir.iterdir()):
            return
        for item in STARTER_BOTS:
            cfg: BotConfig = item["config"]
            self._write_bot_dir(cfg, item["files"])

    def ensure_starter_bot(self, bot_id: str) -> dict[str, Any]:
        """Idempotently create a starter bot persona if missing without overwriting existing bots."""
        target_id = slugify_bot_id(bot_id)
        item = next((s for s in STARTER_BOTS if slugify_bot_id(s["config"].id) == target_id), None)
        if not item:
            raise KeyError(f"Starter bot '{bot_id}' not found.")
        existing = self.get_bot(target_id)
        if existing:
            return existing
        cfg: BotConfig = item["config"].model_copy(deep=True)
        return self._write_bot_dir(cfg, item["files"])

    def _bot_dir(self, bot_id: str) -> Path:
        return self.bots_dir / slugify_bot_id(bot_id)

    def _write_bot_dir(
        self, cfg: BotConfig, md_files: dict[str, str] | None = None
    ) -> dict[str, Any]:
        bdir = self._bot_dir(cfg.id)
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / "skills").mkdir(exist_ok=True)
        (bdir / "workspace").mkdir(exist_ok=True)
        if not cfg.sandbox_dir:
            cfg.sandbox_dir = str(bdir / "workspace")
        (bdir / "bot.json").write_text(
            json.dumps(cfg.model_dump(), indent=2), encoding="utf-8"
        )
        defaults = {
            "SOUL.md": f"# SOUL.md — {cfg.name}\n\nYou are **{cfg.name}** ({cfg.role}).\nBe accurate, helpful, and concise.\n",
            "IDENTITY.md": f"# IDENTITY.md\n\n- **Name:** {cfg.name}\n- **Callsign:** `@{cfg.id}`\n- **Role:** {cfg.role}\n",
            "USER.md": "# USER.md\n\nOwner: **Dr. Timothy Tok**\n",
            "HEARTBEAT.md": "# HEARTBEAT.md\n\nIf nothing requires attention, reply strictly with `HEARTBEAT_OK`.\n",
            "TOOLS.md": "# TOOLS.md\n\nFollow workspace sandbox rules and ask approval before risky actions.\n",
        }
        for fname in MARKDOWN_FILES:
            fpath = bdir / fname
            if md_files and fname in md_files:
                fpath.write_text(md_files[fname], encoding="utf-8")
            elif not fpath.exists():
                fpath.write_text(defaults[fname], encoding="utf-8")
        return self.get_bot(cfg.id)  # type: ignore[return-value]

    def list_bots(self) -> list[dict[str, Any]]:
        bots: list[dict[str, Any]] = []
        for entry in sorted(self.bots_dir.iterdir()):
            if not entry.is_dir():
                continue
            cfg_file = entry / "bot.json"
            if not cfg_file.exists():
                continue
            bot = self.get_bot(entry.name)
            if bot:
                bots.append(bot)
        return bots

    def get_bot(self, bot_id: str) -> dict[str, Any] | None:
        bdir = self._bot_dir(bot_id)
        cfg_file = bdir / "bot.json"
        if not cfg_file.exists():
            return None
        cfg = BotConfig(**json.loads(cfg_file.read_text(encoding="utf-8")))
        files: dict[str, str] = {}
        for fname in MARKDOWN_FILES:
            fp = bdir / fname
            files[fname] = fp.read_text(encoding="utf-8") if fp.exists() else ""
        data = cfg.model_dump()
        data["files"] = files
        data["path"] = str(bdir)
        return data

    def create_bot(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_id = payload.get("id") or payload.get("name") or "bot"
        bot_id = slugify_bot_id(raw_id)
        if self._bot_dir(bot_id).exists():
            raise ValueError(f"Bot '{bot_id}' already exists.")
        payload["id"] = bot_id
        md_files = payload.pop("files", None)
        cfg = BotConfig(**payload)
        return self._write_bot_dir(cfg, md_files)

    def update_bot(self, bot_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        existing = self.get_bot(bot_id)
        if not existing:
            raise KeyError(f"Bot '{bot_id}' not found.")
        md_updates = updates.pop("files", None)
        merged = {k: v for k, v in existing.items() if k not in ("files", "path")}
        for k, v in updates.items():
            if v is not None and k != "id":
                merged[k] = v
        cfg = BotConfig(**merged)
        return self._write_bot_dir(cfg, md_updates)

    def update_markdown_file(self, bot_id: str, filename: str, content: str) -> dict[str, Any]:
        if filename not in MARKDOWN_FILES:
            raise ValueError(f"Unsupported markdown file '{filename}'. Allowed: {MARKDOWN_FILES}")
        bdir = self._bot_dir(bot_id)
        if not (bdir / "bot.json").exists():
            raise KeyError(f"Bot '{bot_id}' not found.")
        (bdir / filename).write_text(content, encoding="utf-8")
        return self.get_bot(bot_id)  # type: ignore[return-value]

    def duplicate_bot(self, source_id: str, new_name: str) -> dict[str, Any]:
        src = self.get_bot(source_id)
        if not src:
            raise KeyError(f"Source bot '{source_id}' not found.")
        new_id = slugify_bot_id(new_name)
        if self._bot_dir(new_id).exists():
            raise ValueError(f"Bot '{new_id}' already exists.")
        payload = {k: v for k, v in src.items() if k not in ("path", "sandbox_dir")}
        payload["id"] = new_id
        payload["name"] = new_name
        payload["telegram_token_env_key"] = ""
        payload["telegram_topic_id"] = None
        return self.create_bot(payload)

    def delete_bot(self, bot_id: str) -> None:
        bdir = self._bot_dir(bot_id)
        if not bdir.exists():
            raise KeyError(f"Bot '{bot_id}' not found.")
        shutil.rmtree(bdir)
