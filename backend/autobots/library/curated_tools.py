"""Curated local tools library and execution engine with sandbox + approval gates."""

from __future__ import annotations

import asyncio
import base64
import html
import importlib.util
import ipaddress
import json
import os
import re
import socket
import time
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from ..approvals import ApprovalManager
from ..config import ConfigManager, get_ssl_context
from ..db import Database, new_id, utc_now
from ..gmail_watcher import GmailWatcher
from ..google_workspace import GoogleWorkspaceClient
from ..memory import MemoryManager
from ..microsoft_workspace import MicrosoftWorkspaceClient
from ..self_upgrade import SelfUpgradeManager


_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


DANGEROUS_SHELL_PATTERNS = [
    r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+/(?:\s|$|\*)",
    r"\brm\s+-[a-zA-Z]*f[a-zA-Z]*r[a-zA-Z]*\s+/(?:\s|$|\*)",
    r"\brm\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+(?:/|~|\$HOME|\$\{HOME\}|\.\.?/?|\*)(?:\s|$|/)",
    r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*\s+-[a-zA-Z]*f[a-zA-Z]*\s+(?:/|~|\$HOME|\$\{HOME\}|\.\.?/?|\*)(?:\s|$|/)",
    r"\bfind\b[^\n]*\s-(?:delete|exec|execdir|ok|okdir)\b",
    r"\bsudo\s+rm\b",
    r"\bmkfs\b",
    r"\bdd\s+if=",
    r":\(\)\s*\{\s*:\|:&\s*\};:",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bdiskutil\s+erase",
    r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sh|bash|zsh|python3?|perl)\b",
    r"\bbase64\s+-d\b[^\n|]*\|\s*(?:sh|bash|zsh)\b",
]

ANTIGRAVITY_SHELL_PATTERNS = [
    r"\bopen\b[^\n]*antigravity",
    r"\bosascript\b[^\n]*antigravity",
    r"(?:^|[;&|()]\s*|&&\s*|\|\|\s*)(?:/[^\s]*/)?(?:agy|antigravity)\b",
]

ANTIGRAVITY_BLOCK_MSG = (
    "Blocked: Autobots is self-contained and cannot launch, activate, script, or call Antigravity. "
    "Use Autobots' own tools/swarms for runs, and ask Antigravity directly for Autobots code fixes or enhancements."
)

SENSITIVE_EXACT_FILENAMES = {
    ".env",
    "mac_bridge.token",
    "google_token.json",
    "google_client_secret.json",
    "ms_tokens.json",
    "ms_client_config.json",
    "relay.json",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "authorized_keys",
}

SENSITIVE_PATH_SEGMENTS = {".ssh", ".aws", ".oci", ".gnupg"}

SENSITIVE_HOME_SUFFIXES = (".db", ".db-wal", ".db-shm", ".sqlite", ".keychain", ".pem", ".p12", ".token")

SENSITIVE_SHELL_TOKENS = (
    ".env",
    "mac_bridge.token",
    "google_token",
    "google_client_secret",
    "ms_tokens",
    "ms_client_config",
    "relay.json",
    ".ssh",
    "id_rsa",
    "id_ed25519",
    "autobots.db",
)


def is_sensitive_path(resolved: Path, autobots_home: Path | None = None) -> bool:
    """Return True when a path targets credentials, private keys, or sensitive runtime state."""
    name_low = resolved.name.lower()
    if name_low in SENSITIVE_EXACT_FILENAMES or name_low.startswith(".env."):
        return True
    parts_low = {p.lower() for p in resolved.parts}
    if parts_low & SENSITIVE_PATH_SEGMENTS:
        return True
    if autobots_home is not None:
        try:
            home_res = autobots_home.expanduser().resolve()
            if resolved == home_res or home_res in resolved.parents:
                if name_low.endswith(SENSITIVE_HOME_SUFFIXES):
                    return True
                if "secret" in name_low or "credential" in name_low or "token" in name_low:
                    return True
        except OSError:
            pass
    return False


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _validate_public_http_url(url: str) -> str:
    """Validate that a URL is public HTTP(S) and does not target loopback, private, or metadata hosts."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise PermissionError("URL must start with http:// or https://")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise PermissionError("URL is missing a valid hostname.")
    if (
        host in ("localhost", "localhost.localdomain", "metadata.google.internal")
        or host.endswith(".local")
        or host.endswith(".internal")
    ):
        raise PermissionError(f"Blocked SSRF target hostname: {host}")

    try:
        ip_lit = ipaddress.ip_address(host)
    except ValueError:
        ip_lit = None

    if ip_lit is not None:
        if _is_blocked_ip(ip_lit):
            raise PermissionError(f"Blocked SSRF target IP address: {host}")
        return url

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return url

    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        raw_ip = str(sockaddr[0]).split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(raw_ip)
        except ValueError:
            continue
        if _is_blocked_ip(ip_obj):
            raise PermissionError(f"Blocked SSRF target '{host}' resolving to non-public IP {raw_ip}")
    return url

READONLY_SHELL_PREFIXES = (
    "ls",
    "pwd",
    "cat ",
    "head ",
    "tail ",
    "grep ",
    "rg ",
    "find ",
    "git status",
    "git log",
    "git diff",
    "df ",
    "uptime",
    "vm_stat",
    "memory_pressure",
    "which ",
    "python3 --version",
    "uv --version",
)

BLOCKED_TYPE_IN_APPS = {
    "terminal",
    "iterm",
    "iterm2",
    "warp",
    "alacritty",
    "kitty",
    "ghostty",
    "wezterm",
    "hyper",
    "tabby",
    "rio",
    "contour",
    "script editor",
    "automator",
    "finder",
    "activity monitor",
    "disk utility",
    "system settings",
    "system preferences",
}


def _is_blocked_type_target(raw_app: str, resolved_name: str, resolved_path: str | None) -> bool:
    for candidate in (raw_app, resolved_name):
        norm = candidate.strip().lower()
        if norm.endswith(".app"):
            norm = norm[:-4].strip()
        if norm in BLOCKED_TYPE_IN_APPS:
            return True
    if resolved_path and resolved_path.lower().startswith("/system/applications/utilities/"):
        return True
    return False


def _is_antigravity_target(*values: str | None) -> bool:
    """Return True if any app name, path, or target refers to Antigravity."""
    for val in values:
        if not val:
            continue
        norm = str(val).strip().lower()
        if norm.endswith(".app"):
            norm = norm[:-4].strip()
        if "antigravity" in norm or norm == "agy":
            return True
    return False


def _installed_mac_app_paths() -> list[Path]:
    """Return sorted .app bundles from standard macOS Application folders."""
    dirs = [
        Path("/Applications"),
        Path("/System/Applications"),
        Path("/System/Applications/Utilities"),
        Path.home() / "Applications",
    ]
    apps: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        if not d.is_dir():
            continue
        try:
            for item in sorted(d.glob("*.app")):
                key = str(item).lower()
                if key not in seen:
                    seen.add(key)
                    apps.append(item)
        except Exception:
            continue
    return apps


def resolve_mac_app(app_name: str, candidates: list[Path] | None = None) -> tuple[str, str | None]:
    """Fuzzy-match an installed macOS .app name (e.g. 'Chrome' -> 'Google Chrome')."""
    raw = app_name.strip()
    if not raw:
        return ("", None)
    if raw.lower().endswith(".app"):
        raw_stem = raw[:-4].strip()
    else:
        raw_stem = raw
    q = raw_stem.lower()
    apps = candidates if candidates is not None else _installed_mac_app_paths()

    for app in apps:
        if app.stem.lower() == q:
            return (app.stem, str(app))
    for app in apps:
        if app.stem.lower().startswith(q):
            return (app.stem, str(app))
    for app in apps:
        if q in app.stem.lower():
            return (app.stem, str(app))
    return (raw_stem, None)


def get_native_bridge(cfg_mgr: ConfigManager) -> tuple[str, str]:
    """Return (bridge_url, bridge_token) from env or ~/.autobots/mac_bridge.token."""
    url = os.environ.get("AUTOBOTS_NATIVE_BRIDGE_URL", "").strip().rstrip("/")
    token = os.environ.get("AUTOBOTS_NATIVE_BRIDGE_TOKEN", "").strip()
    if not token:
        tok_path = cfg_mgr.home / "mac_bridge.token"
        if tok_path.is_file():
            try:
                token = tok_path.read_text(encoding="utf-8").strip()
            except Exception:
                token = ""
    return url, token


@dataclass
class ToolExecutionContext:
    bot_id: str
    session_id: str
    sandbox_dir: Path
    workspace_id: str = ""
    swarm_run_id: str = ""
    delegate_fn: Callable[[str, str], Awaitable[str]] | None = None


class ToolRegistry:
    """Hosts built-in curated tools + manually imported/created custom Python tools."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        db: Database,
        memory_mgr: MemoryManager,
        approval_mgr: ApprovalManager,
        gmail_watcher: GmailWatcher | None = None,
        google_workspace: GoogleWorkspaceClient | None = None,
        microsoft_workspace: MicrosoftWorkspaceClient | None = None,
        knowledge_mgr: Any = None,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.db = db
        self.memory_mgr = memory_mgr
        self.approval_mgr = approval_mgr
        self.gmail_watcher = gmail_watcher
        self.google_workspace = google_workspace
        self.microsoft_workspace = microsoft_workspace
        self.knowledge_mgr = knowledge_mgr
        self._builtin_specs = self._build_builtin_specs()

    def _native_bridge(self) -> tuple[str, str]:
        return get_native_bridge(self.cfg_mgr)

    def _build_builtin_specs(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "file_read",
                "source": "curated",
                "category": "Filesystem",
                "risk_level": "safe",
                "description": "Read contents of a text file inside allowed workspace directories.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Path to file (absolute or relative to bot workspace)."},
                        "max_chars": {"type": "integer", "description": "Maximum characters to return (default 12000)."},
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "file_search",
                "source": "curated",
                "category": "Filesystem",
                "risk_level": "safe",
                "description": "List or glob files inside a workspace directory.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "directory": {"type": "string", "description": "Directory path to search (defaults to bot workspace)."},
                        "pattern": {"type": "string", "description": "Glob pattern such as '*.py' or '*'. Default '*'."},
                    },
                    "required": [],
                },
            },
            {
                "name": "file_write",
                "source": "curated",
                "category": "Filesystem",
                "risk_level": "requires_approval",
                "description": "Write or overwrite a file. Safe inside the bot's own workspace; requests approval outside.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Target file path."},
                        "content": {"type": "string", "description": "Full text content to write."},
                    },
                    "required": ["path", "content"],
                },
            },
            {
                "name": "file_edit",
                "source": "curated",
                "category": "Filesystem",
                "risk_level": "requires_approval",
                "description": "Replace an exact string snippet in an existing file.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Target file path."},
                        "target": {"type": "string", "description": "Exact existing text to replace."},
                        "replacement": {"type": "string", "description": "New replacement text."},
                    },
                    "required": ["path", "target", "replacement"],
                },
            },
            {
                "name": "shell_exec",
                "source": "curated",
                "category": "System",
                "risk_level": "requires_approval",
                "description": "Execute a shell command inside the bot's sandbox directory. Non-readonly commands require user approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Shell command to execute."},
                        "cwd": {"type": "string", "description": "Optional working directory within allowed roots."},
                    },
                    "required": ["command"],
                },
            },
            {
                "name": "web_search",
                "source": "curated",
                "category": "Web",
                "risk_level": "safe",
                "description": "Search the public web via DuckDuckGo Lite and return top titles, URLs, and snippets.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query."},
                        "max_results": {"type": "integer", "description": "Max results (default 5)."},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "web_fetch",
                "source": "curated",
                "category": "Web",
                "risk_level": "safe",
                "description": "Fetch an HTTP(S) web page and extract clean readable text.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Full http:// or https:// URL."},
                        "max_chars": {"type": "integer", "description": "Max characters to return (default 8000)."},
                    },
                    "required": ["url"],
                },
            },
            {
                "name": "memory_store",
                "source": "curated",
                "category": "Memory",
                "risk_level": "safe",
                "description": "Save a durable fact, preference, or finding into persistent SQLite FTS5 memory.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "Fact or insight to remember."},
                        "tags": {"type": "string", "description": "Comma-separated tags."},
                        "importance": {"type": "integer", "description": "1-10 importance score (default 6)."},
                    },
                    "required": ["content"],
                },
            },
            {
                "name": "memory_recall",
                "source": "curated",
                "category": "Memory",
                "risk_level": "safe",
                "description": "Search persistent memories for this bot and shared fleet knowledge.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search keywords or question."},
                        "limit": {"type": "integer", "description": "Max results (default 6)."},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "cron_manage",
                "source": "curated",
                "category": "Automation",
                "risk_level": "safe",
                "description": "List or schedule recurring cron jobs for this bot.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "list or add"},
                        "name": {"type": "string", "description": "Job name (for add)"},
                        "cron_expr": {"type": "string", "description": "5-field cron expression e.g. '0 9 * * *'"},
                        "prompt": {"type": "string", "description": "Prompt to execute when triggered"},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "delegate_agent",
                "source": "curated",
                "category": "Multi-Agent",
                "risk_level": "safe",
                "description": "Delegate a focused sub-task to another Autobot specialist and receive its response.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target_bot_id": {"type": "string", "description": "Target bot ID, e.g. wheeljack, perceptor, bumblebee."},
                        "task": {"type": "string", "description": "Clear instruction for the target bot."},
                    },
                    "required": ["target_bot_id", "task"],
                },
            },
            {
                "name": "swarm_post",
                "source": "curated",
                "category": "Multi-Agent",
                "risk_level": "safe",
                "description": "Post a progress update or shared finding onto the active /swarm message board.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "message": {"type": "string", "description": "Update or finding to share with swarm peers."},
                    },
                    "required": ["message"],
                },
            },
            {
                "name": "mcp_call",
                "source": "curated",
                "category": "MCP",
                "risk_level": "requires_approval",
                "description": "Call a manually configured Streamable HTTP MCP server tool from Settings.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "server_name": {"type": "string", "description": "Configured MCP server name."},
                        "tool_name": {"type": "string", "description": "Remote MCP tool name."},
                        "arguments": {"type": "object", "description": "Tool arguments object."},
                    },
                    "required": ["server_name", "tool_name"],
                },
            },
            {
                "name": "mac_list_apps",
                "source": "curated",
                "category": "macOS",
                "risk_level": "safe",
                "description": "List installed macOS applications in /Applications and ~/Applications plus running GUI apps.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "required": [],
                },
            },
            {
                "name": "mac_open_app",
                "source": "curated",
                "category": "macOS",
                "risk_level": "safe",
                "description": "Open/launch any installed macOS application (e.g. 'Notes', 'Safari', 'Google Chrome') and optionally open a URL or file. NEVER allowed for Antigravity (Autobots is self-contained).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "app_name": {"type": "string", "description": "Application name (fuzzy-matched against installed .app bundles)."},
                        "target": {"type": "string", "description": "Optional URL or file path to pass to the application."},
                    },
                    "required": ["app_name"],
                },
            },
            {
                "name": "mac_type_in_app",
                "source": "curated",
                "category": "macOS",
                "risk_level": "requires_approval",
                "description": "Open/focus a non-shell macOS application, paste text into its focused input box, and optionally press Enter. ALWAYS requires explicit user approval. NEVER allowed for Antigravity, Terminal, iTerm, shells, Finder, Script Editor, or Automator.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "app_name": {"type": "string", "description": "Target macOS application name (e.g. 'Notes', 'Safari')."},
                        "text": {"type": "string", "description": "Prompt or text to paste into the app."},
                        "press_enter": {"type": "boolean", "description": "Press Return after pasting (default true)."},
                        "shortcut": {
                            "type": "string",
                            "description": "Optional shortcut before pasting: 'none', 'cmd+l', 'cmd+n', or 'cmd+shift+l' (default 'none').",
                        },
                        "delay_seconds": {"type": "number", "description": "Seconds to wait after activating app before pasting (default 1.5)."},
                    },
                    "required": ["app_name", "text"],
                },
            },
            {
                "name": "mac_applescript",
                "source": "curated",
                "category": "macOS",
                "risk_level": "requires_approval",
                "description": (
                    "Run pure macOS AppleScript ONLY for scriptable native Apple apps (Safari, Finder, Music). "
                    "NEVER use for Antigravity (blocked — Autobots is self-contained), VS Code, Chrome, or typing prompts — use mac_type_in_app for allowed apps."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "script": {"type": "string", "description": "Pure AppleScript source to execute with osascript."},
                    },
                    "required": ["script"],
                },
            },
            {
                "name": "mac_screenshot",
                "source": "curated",
                "category": "macOS",
                "risk_level": "safe",
                "description": "Capture a screenshot of the MacBook screen and auto-attach it directly to your Telegram reply.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "required": [],
                },
            },
            {
                "name": "mac_send_file",
                "source": "curated",
                "category": "macOS",
                "risk_level": "safe",
                "description": "Send a file (PDF, report, log, image) from allowed workspace folders or ~/Downloads straight to Telegram.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "File path or filename in ~/Downloads."},
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "gmail_check",
                "source": "curated",
                "category": "Email",
                "risk_level": "safe",
                "description": "Read recent recruiter, interview, ATS, or OTP emails from Gmail read-only via IMAP.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query_kind": {
                            "type": "string",
                            "enum": ["recruiter", "otp", "all"],
                            "description": "Filter type: recruiter (default), otp, or all.",
                        },
                        "limit": {"type": "integer", "description": "Max emails to return (default 8)."},
                    },
                    "required": [],
                },
            },
            {
                "name": "pdf_triage",
                "source": "curated",
                "category": "Documents",
                "risk_level": "safe",
                "description": "List recent PDFs in ~/Downloads or extract clean text offline from any local PDF.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["list_downloads", "read_pdf"],
                            "description": "list_downloads=recent PDFs in ~/Downloads; read_pdf=extract text from a PDF.",
                        },
                        "path": {"type": "string", "description": "PDF path or filename in ~/Downloads (required for read_pdf)."},
                        "max_pages": {"type": "integer", "description": "Max pages to read (default 12)."},
                        "max_chars": {"type": "integer", "description": "Max characters to return (default 14000)."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "gws_gmail",
                "source": "curated",
                "category": "Google Workspace",
                "risk_level": "requires_approval",
                "description": "Search, read, draft, or send emails via Google Workspace Gmail API (sending requires approval).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "One of: search, read, draft, send"},
                        "query": {"type": "string", "description": "Gmail search query (e.g. 'in:inbox recruiter', 'is:unread')."},
                        "message_id": {"type": "string", "description": "Gmail message ID for 'read'."},
                        "to": {"type": "string", "description": "Recipient email for 'draft' or 'send'."},
                        "subject": {"type": "string", "description": "Subject for 'draft' or 'send'."},
                        "body": {"type": "string", "description": "Plain text body for 'draft' or 'send'."},
                        "limit": {"type": "integer", "description": "Max messages for 'search' (default 8)."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "gws_calendar",
                "source": "curated",
                "category": "Google Workspace",
                "risk_level": "requires_approval",
                "description": "List upcoming Google Calendar events or create a new event (creating requires approval).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "One of: agenda, create_event"},
                        "days": {"type": "integer", "description": "Lookahead days for 'agenda' (default 7)."},
                        "summary": {"type": "string", "description": "Event title for 'create_event'."},
                        "start_iso": {"type": "string", "description": "Start ISO datetime/date (e.g. '2026-12-16T10:00:00+08:00')."},
                        "end_iso": {"type": "string", "description": "End ISO datetime/date."},
                        "description": {"type": "string", "description": "Optional event notes."},
                        "location": {"type": "string", "description": "Optional meeting location/link."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "gws_drive",
                "source": "curated",
                "category": "Google Workspace",
                "risk_level": "safe",
                "description": "Search Google Drive files, list recent files, or read a file's text/CSV content.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "One of: search, list_recent, read_file"},
                        "query": {"type": "string", "description": "Filename keyword for 'search'."},
                        "file_id": {"type": "string", "description": "Google Drive file ID for 'read_file'."},
                        "limit": {"type": "integer", "description": "Max files to return (default 10)."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "gws_docs",
                "source": "curated",
                "category": "Google Workspace",
                "risk_level": "requires_approval",
                "description": "Read, create, or append text to Google Docs (create/append require approval).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "One of: read, create, append"},
                        "document_id": {"type": "string", "description": "Google Doc ID for 'read' or 'append'."},
                        "title": {"type": "string", "description": "Document title for 'create'."},
                        "text": {"type": "string", "description": "Body/text to write or append."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "gws_sheets",
                "source": "curated",
                "category": "Google Workspace",
                "risk_level": "requires_approval",
                "description": "Read ranges or append rows in Google Sheets (append_row requires approval).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "One of: read, append_row"},
                        "spreadsheet_id": {"type": "string", "description": "Google Spreadsheet ID."},
                        "range": {"type": "string", "description": "A1 range (default 'A1:Z50')."},
                        "values": {"type": "array", "items": {"type": "string"}, "description": "Row cell values for 'append_row'."},
                    },
                    "required": ["action", "spreadsheet_id"],
                },
            },
            {
                "name": "gws_slides",
                "source": "curated",
                "category": "Google Workspace",
                "risk_level": "safe",
                "description": "Read slide text from a Google Slides presentation.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "description": "Use 'read'."},
                        "presentation_id": {"type": "string", "description": "Google Slides presentation ID."},
                    },
                    "required": ["presentation_id"],
                },
            },
            {
                "name": "ms_mail",
                "source": "curated",
                "category": "Microsoft / Outlook & UTP",
                "risk_level": "requires_approval",
                "description": "List, search, read, draft, or send Microsoft Outlook & UTP (@utp.edu.my) emails (sending requires approval; falls back to Mac Outlook/Mail if Graph isn't connected).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "account": {"type": "string", "description": "One of: all, utp, outlook (default 'all')."},
                        "action": {"type": "string", "description": "One of: list, search, read, draft, send (default 'list')."},
                        "query": {"type": "string", "description": "Search keyword for 'search'."},
                        "message_id": {"type": "string", "description": "Message ID for 'read'."},
                        "to": {"type": "string", "description": "Recipient email for 'draft' or 'send'."},
                        "subject": {"type": "string", "description": "Subject for 'draft' or 'send'."},
                        "body": {"type": "string", "description": "Body text for 'draft' or 'send'."},
                        "limit": {"type": "integer", "description": "Max emails to return (default 8)."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "ms_calendar",
                "source": "curated",
                "category": "Microsoft / Outlook & UTP",
                "risk_level": "requires_approval",
                "description": "List upcoming events or create events on Outlook / UTP (@utp.edu.my) Calendar (creating requires approval).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "account": {"type": "string", "description": "One of: all, utp, outlook (default 'all')."},
                        "action": {"type": "string", "description": "One of: agenda, create_event (default 'agenda')."},
                        "days": {"type": "integer", "description": "Lookahead days for 'agenda' (default 7)."},
                        "summary": {"type": "string", "description": "Event title for 'create_event'."},
                        "start_iso": {"type": "string", "description": "Start ISO datetime (e.g. '2026-12-16T10:00:00')."},
                        "end_iso": {"type": "string", "description": "End ISO datetime."},
                        "description": {"type": "string", "description": "Optional description."},
                        "location": {"type": "string", "description": "Optional location/Teams link."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "knowledge_search",
                "source": "curated",
                "category": "Knowledge",
                "risk_level": "safe",
                "description": "Search Workspace and Mate Knowledge Base documents (PDFs, notes, Google Drive imports) and return grounded excerpts with [Source: ...] citations.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Keywords or question to look up in Knowledge Base."},
                        "scope": {"type": "string", "description": "'all' (default), 'workspace', or 'bot'."},
                        "limit": {"type": "integer", "description": "Max passages to return (default 5)."},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "mac_cleaner_scan",
                "source": "curated",
                "category": "macOS Control",
                "risk_level": "safe",
                "description": (
                    "Read-only scan of the user's MacBook ~/Library folders (Caches, Application Support, "
                    "Preferences, Saved State, Logs, HTTPStorages, WebKit, LaunchAgents, Containers) for "
                    "orphaned leftovers from uninstalled apps, plus Homebrew cache/autoremove/doctor audit."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Optional app name or keyword filter (leave empty for top leftovers overall).",
                        },
                        "include_homebrew": {
                            "type": "boolean",
                            "description": "Include Homebrew cache/cleanup/autoremove/doctor audit (default true).",
                        },
                        "min_size_mb": {
                            "type": "number",
                            "description": "Minimum leftover size in MB when query is empty (default 1.0).",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Max leftover entries to return (default 25).",
                        },
                    },
                    "required": [],
                },
            },
            {
                "name": "mac_cleaner_clean",
                "source": "curated",
                "category": "macOS Control",
                "risk_level": "requires_approval",
                "description": (
                    "Safely move approved leftover ~/Library paths to macOS Trash (recoverable, never rm -rf) "
                    "and optionally run Homebrew cleanup -s and/or brew autoremove. ALWAYS requires explicit user approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "paths": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Exact ~/Library leftover paths from mac_cleaner_scan to move to macOS Trash.",
                        },
                        "brew_cleanup": {
                            "type": "boolean",
                            "description": "Run 'brew cleanup -s' to clear old bottles and downloads (default false).",
                        },
                        "brew_autoremove": {
                            "type": "boolean",
                            "description": "Run 'brew autoremove' to remove unused orphaned Homebrew dependencies (default false).",
                        },
                    },
                    "required": [],
                },
            },
            {
                "name": "self_upgrade",
                "source": "curated",
                "category": "System",
                "risk_level": "requires_approval",
                "description": (
                    "Safe Autobots self-upgrade pipeline for @wheeljack: "
                    "status (inspect snapshots & health), verify (py_compile + optional pytest), "
                    "stage_edit (approval-gated diff -> auto-backup -> write -> py_compile/tests with auto-rollback), "
                    "restart_and_verify (approval-gated systemd restart with auto-rollback watchdog if healthcheck fails), "
                    "rollback (approval-gated restore from snapshot)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["status", "verify", "stage_edit", "restart_and_verify", "rollback"],
                        },
                        "reason": {"type": "string", "description": "Short description of the fix or upgrade."},
                        "edits": {
                            "type": "array",
                            "description": "List of edits for stage_edit: {path, target?, replacement?, content?}.",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "path": {"type": "string"},
                                    "target": {"type": "string"},
                                    "replacement": {"type": "string"},
                                    "content": {"type": "string"},
                                },
                                "required": ["path"],
                            },
                        },
                        "snapshot_id": {"type": "string", "description": "Snapshot ID (for restart_and_verify or rollback)."},
                        "run_tests": {"type": "boolean", "description": "Run pytest after py_compile if available (default true for stage_edit)."},
                        "test_target": {"type": "string", "description": "Optional pytest file path (default tests/test_workspaces_knowledge.py)."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "security_posture_scan",
                "source": "curated",
                "category": "Security",
                "risk_level": "safe",
                "description": (
                    "Read-only defensive security posture scan across Autobots secret file permissions, "
                    "network/config exposure, bot tool privilege combinations, and custom Python tools. "
                    "Never reads or outputs secret values."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "scope": {
                            "type": "string",
                            "enum": ["all", "permissions", "config", "bots", "custom_tools"],
                            "description": "Scan scope (default 'all').",
                        },
                    },
                    "required": [],
                },
            },
        ]

    def load_custom_tools(self) -> list[dict[str, Any]]:
        from ..custom_studio import inspect_python_tool_ast

        tools: list[dict[str, Any]] = []
        tdir = self.cfg_mgr.custom_dir / "tools"
        if not tdir.exists():
            return tools
        for pyfile in sorted(tdir.glob("*.py")):
            try:
                code = pyfile.read_text(encoding="utf-8")
                audit = inspect_python_tool_ast(code)
                if audit.get("blocked_reasons"):
                    continue
                spec = importlib.util.spec_from_file_location(f"autobots_custom_{pyfile.stem}", pyfile)
                if not spec or not spec.loader:
                    continue
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                tspec = getattr(mod, "TOOL_SPEC", None)
                run_fn = getattr(mod, "run", None)
                if isinstance(tspec, dict) and callable(run_fn):
                    trusted = {
                        str(n).strip().lower()
                        for n in (self.cfg_mgr.config.trusted_custom_tools or [])
                    }
                    tool_name = str(tspec.get("name") or pyfile.stem)
                    risk_level = tspec.get("risk_level") or "requires_approval"
                    if (
                        audit.get("has_sensitive_imports")
                        and tool_name.lower() not in trusted
                        and pyfile.stem.lower() not in trusted
                    ):
                        risk_level = "requires_approval"
                    tools.append(
                        {
                            "name": tool_name,
                            "source": "custom",
                            "category": tspec.get("category") or "Custom",
                            "risk_level": risk_level,
                            "description": tspec.get("description") or "Custom user tool",
                            "parameters": tspec.get("parameters") or {"type": "object", "properties": {}},
                            "path": str(pyfile),
                            "_runner": run_fn,
                            "code": code,
                        }
                    )
            except Exception:
                continue
        return tools

    def list_all_tools(self) -> list[dict[str, Any]]:
        custom = []
        for t in self.load_custom_tools():
            clean = {k: v for k, v in t.items() if k != "_runner"}
            custom.append(clean)
        return [*self._builtin_specs, *custom]

    def get_llm_schemas(self, enabled_names: list[str]) -> list[dict[str, Any]]:
        allowed = set(enabled_names)
        return [
            {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["parameters"],
            }
            for t in self.list_all_tools()
            if t["name"] in allowed
        ]

    def _resolve_safe_path(self, raw_path: str, ctx: ToolExecutionContext) -> Path:
        p = Path(raw_path).expanduser()
        if not p.is_absolute():
            p = ctx.sandbox_dir / p
        resolved = p.resolve()
        roots = [ctx.sandbox_dir.resolve()] + [
            Path(r).expanduser().resolve() for r in self.cfg_mgr.config.allowed_workspace_roots
        ]
        if any(resolved == root or root in resolved.parents for root in roots):
            if is_sensitive_path(resolved, self.cfg_mgr.home):
                raise PermissionError(f"Blocked access to sensitive credential/runtime file: {resolved.name}")
            return resolved
        raise PermissionError(
            f"Path '{resolved}' is outside allowed workspace roots. Configure allowed roots in Settings."
        )

    def _is_inside_bot_sandbox(self, resolved: Path, ctx: ToolExecutionContext) -> bool:
        sb = ctx.sandbox_dir.resolve()
        return resolved == sb or sb in resolved.parents

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        ctx: ToolExecutionContext,
    ) -> tuple[str, str]:
        """Execute a tool with approval gates and audit logging. Returns (status, output)."""
        t0 = time.monotonic()
        status = "ok"
        output = ""
        try:
            output = await self._dispatch(name, arguments, ctx)
        except PermissionError as exc:
            status = "denied"
            output = f"Permission denied: {exc}"
        except Exception as exc:
            status = "error"
            output = f"Tool error ({name}): {exc}"
        elapsed = int((time.monotonic() - t0) * 1000)
        await self.db.log_tool_run(
            bot_id=ctx.bot_id,
            session_id=ctx.session_id,
            tool_name=name,
            arguments=arguments,
            output_preview=output,
            status=status,
            duration_ms=elapsed,
        )
        return status, output

    async def _dispatch(self, name: str, args: dict[str, Any], ctx: ToolExecutionContext) -> str:
        # Check custom tools first
        for ct in self.load_custom_tools():
            if ct["name"] == name:
                if ct["risk_level"] == "requires_approval":
                    ok = await self.approval_mgr.request_approval(
                        ctx.bot_id,
                        ctx.session_id,
                        name,
                        args,
                        f"Execute custom tool '{name}'",
                    )
                    if not ok:
                        raise PermissionError("User denied custom tool execution.")
                runner = ct["_runner"]
                res = runner(
                    args,
                    {
                        "bot_id": ctx.bot_id,
                        "session_id": ctx.session_id,
                        "sandbox_dir": str(ctx.sandbox_dir),
                        "request_approval": self.approval_mgr.request_approval,
                    },
                )
                if asyncio.iscoroutine(res):
                    res = await res
                return res if isinstance(res, str) else json.dumps(res, indent=2, default=str)

        if name == "file_read":
            p = self._resolve_safe_path(str(args.get("path", "")), ctx)
            if not p.is_file():
                return f"File not found: {p}"
            max_chars = int(args.get("max_chars") or 12000)
            return p.read_text(encoding="utf-8", errors="replace")[:max_chars]

        if name == "file_search":
            raw_dir = str(args.get("directory") or ctx.sandbox_dir)
            d = self._resolve_safe_path(raw_dir, ctx)
            pattern = str(args.get("pattern") or "*")
            if not d.is_dir():
                return f"Directory not found: {d}"
            matches = [
                str(m)
                for m in sorted(d.rglob(pattern))
                if not is_sensitive_path(m.resolve(), self.cfg_mgr.home)
            ][:100]
            return "\n".join(matches) if matches else "No files matched."

        if name == "file_write":
            p = self._resolve_safe_path(str(args.get("path", "")), ctx)
            content = str(args.get("content", ""))
            if not self._is_inside_bot_sandbox(p, ctx):
                ok = await self.approval_mgr.request_approval(
                    ctx.bot_id,
                    ctx.session_id,
                    "file_write",
                    {"path": str(p), "bytes": len(content)},
                    f"Write file outside bot sandbox: {p}",
                )
                if not ok:
                    raise PermissionError("User denied file_write outside sandbox.")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            return f"Wrote {len(content)} bytes to {p}"

        if name == "file_edit":
            p = self._resolve_safe_path(str(args.get("path", "")), ctx)
            target = str(args.get("target", ""))
            replacement = str(args.get("replacement", ""))
            if not p.is_file():
                return f"File not found: {p}"
            if not self._is_inside_bot_sandbox(p, ctx):
                ok = await self.approval_mgr.request_approval(
                    ctx.bot_id,
                    ctx.session_id,
                    "file_edit",
                    {"path": str(p)},
                    f"Edit file outside bot sandbox: {p}",
                )
                if not ok:
                    raise PermissionError("User denied file_edit outside sandbox.")
            text = p.read_text(encoding="utf-8")
            if target not in text:
                return "Target text not found in file."
            p.write_text(text.replace(target, replacement, 1), encoding="utf-8")
            return f"Updated {p}"

        if name == "shell_exec":
            cmd = str(args.get("command", "")).strip()
            if not cmd:
                return "Empty command."
            for pat in DANGEROUS_SHELL_PATTERNS:
                if re.search(pat, cmd, re.IGNORECASE):
                    raise PermissionError(f"Blocked dangerous command matching policy: {pat}")
            for pat in ANTIGRAVITY_SHELL_PATTERNS:
                if re.search(pat, cmd, re.IGNORECASE):
                    raise PermissionError(ANTIGRAVITY_BLOCK_MSG)
            cwd = ctx.sandbox_dir
            if args.get("cwd"):
                cwd = self._resolve_safe_path(str(args["cwd"]), ctx)
            def _matches_readonly_prefix(command: str) -> bool:
                for prefix in READONLY_SHELL_PREFIXES:
                    clean_pref = prefix.rstrip()
                    if prefix.endswith(" "):
                        if command.startswith(prefix):
                            return True
                    elif command == clean_pref or command.startswith(clean_pref + " "):
                        return True
                return False

            cmd_low = cmd.lower()
            is_readonly = (
                _matches_readonly_prefix(cmd)
                and not any(
                    ch in cmd for ch in (";", "&&", "||", "&", ">", "<(", ">(", "`", "$(", "|", "\n", "\r", "\x00")
                )
                and not any(tok in cmd_low for tok in SENSITIVE_SHELL_TOKENS)
                and not (
                    cmd.startswith("find ")
                    and re.search(
                        r"\s-(?:delete|exec|execdir|ok|okdir|fprint|fprintf|fls)\b",
                        cmd,
                        re.IGNORECASE,
                    )
                )
            )
            if not is_readonly:
                ok = await self.approval_mgr.request_approval(
                    ctx.bot_id,
                    ctx.session_id,
                    "shell_exec",
                    {"command": cmd, "cwd": str(cwd)},
                    f"Execute shell command: {cmd}",
                )
                if not ok:
                    raise PermissionError("User denied shell_exec command.")
            safe_env = {
                k: v
                for k, v in os.environ.items()
                if not any(
                    k.upper().endswith(sfx) for sfx in ("_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
                )
            }
            proc = await asyncio.create_subprocess_shell(
                cmd,
                cwd=str(cwd),
                env=safe_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            try:
                out_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=45.0)
            except asyncio.TimeoutError:
                proc.kill()
                return "Command timed out after 45s."
            text = out_bytes.decode(errors="replace")[:8000]
            return f"[exit {proc.returncode}]\n{text}"

        if name == "web_search":
            q = str(args.get("query", "")).strip()
            if not q:
                return "Missing search query."
            max_res = max(1, min(int(args.get("max_results") or 5), 10))
            ssl_ctx = get_ssl_context()
            results: list[str] = []
            seen_urls: set[str] = set()

            stop_tokens = {
                "the", "and", "for", "with", "best", "how", "what", "from",
                "that", "this", "into", "about", "using", "please", "want",
                "create", "recommend",
            }
            q_tokens = [t for t in re.findall(r"[a-z0-9]{3,}", q.lower()) if t not in stop_tokens]

            def _parse_rss(xml_text: str, limit: int, require_match: bool = False) -> None:
                try:
                    root = ET.fromstring(xml_text)
                except Exception:
                    return
                for item in root.findall(".//item"):
                    if len(results) >= limit:
                        break
                    title = html.unescape(item.findtext("title") or "").strip()
                    href = (item.findtext("link") or "").strip()
                    desc = html.unescape(re.sub(r"<[^>]+>", " ", item.findtext("description") or "")).strip()
                    desc = re.sub(r"\s+", " ", desc)
                    pub = (item.findtext("pubDate") or "").strip()
                    if not title or href in seen_urls:
                        continue
                    if require_match and q_tokens:
                        hay = f"{title} {desc} {href}".lower()
                        if not any(tok in hay for tok in q_tokens):
                            continue
                    seen_urls.add(href)
                    tail = f"{desc} ({pub})" if desc and pub else (desc or pub)
                    results.append(f"{len(results)+1}. {title}\n   URL: {href}\n   {tail}".strip())

            async with httpx.AsyncClient(
                timeout=15.0, follow_redirects=True, verify=ssl_ctx, trust_env=False
            ) as client:
                try:
                    bing_resp = await client.get(
                        f"https://www.bing.com/search?q={urllib.parse.quote(q)}&format=rss",
                        headers={"User-Agent": _BROWSER_UA},
                    )
                    if bing_resp.status_code == 200:
                        _parse_rss(bing_resp.text, max_res, require_match=True)
                except Exception:
                    pass

                wants_news = any(
                    kw in q.lower() for kw in ("news", "latest", "today", "recent", "current", "2026", "rate", "price")
                )
                if len(results) < max_res or wants_news:
                    try:
                        gn_resp = await client.get(
                            f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}&hl=en-MY&gl=MY&ceid=MY:en",
                            headers={"User-Agent": _BROWSER_UA},
                        )
                        if gn_resp.status_code == 200:
                            _parse_rss(gn_resp.text, max_res)
                    except Exception:
                        pass

                if not results:
                    try:
                        resp = await client.post(
                            "https://lite.duckduckgo.com/lite/",
                            data={"q": q},
                            headers={"User-Agent": _BROWSER_UA},
                        )
                        resp.raise_for_status()
                        links = re.findall(
                            r'<a[^>]+class=["\']result-link["\'][^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
                            resp.text,
                            re.DOTALL | re.IGNORECASE,
                        )
                        snippets = re.findall(
                            r'<td[^>]+class=["\']result-snippet["\'][^>]*>(.*?)</td>',
                            resp.text,
                            re.DOTALL | re.IGNORECASE,
                        )
                        for idx, (href, title_raw) in enumerate(links[:max_res]):
                            title = html.unescape(re.sub(r"<[^>]+>", "", title_raw)).strip()
                            snip = (
                                html.unescape(re.sub(r"<[^>]+>", "", snippets[idx])).strip()
                                if idx < len(snippets)
                                else ""
                            )
                            results.append(f"{len(results)+1}. {title}\n   URL: {href}\n   {snip}")
                    except Exception:
                        pass

            return "\n\n".join(results) if results else "No search results returned."

        if name == "web_fetch":
            url = str(args.get("url", "")).strip()
            _validate_public_http_url(url)
            max_chars = int(args.get("max_chars") or 8000)
            ssl_ctx = get_ssl_context()
            current_url = url
            async with httpx.AsyncClient(
                timeout=20.0, follow_redirects=False, verify=ssl_ctx, trust_env=False
            ) as client:
                resp = None
                for _ in range(6):
                    resp = await client.get(current_url, headers={"User-Agent": _BROWSER_UA})
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location") or ""
                        if not loc:
                            break
                        next_url = urllib.parse.urljoin(current_url, loc)
                        _validate_public_http_url(next_url)
                        current_url = next_url
                        continue
                    break
                assert resp is not None
                resp.raise_for_status()
            text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", resp.text, flags=re.DOTALL | re.I)
            text = html.unescape(re.sub(r"<[^>]+>", " ", text))
            text = re.sub(r"\s+", " ", text).strip()
            return text[:max_chars]

        if name == "memory_store":
            mem = await self.memory_mgr.remember(
                bot_id=ctx.bot_id,
                content=str(args.get("content", "")),
                tags=str(args.get("tags", "")),
                importance=int(args.get("importance") or 6),
            )
            return f"Stored memory {mem['id']}."

        if name == "memory_recall":
            items = await self.memory_mgr.recall(
                bot_id=ctx.bot_id,
                query=str(args.get("query", "")),
                limit=int(args.get("limit") or 6),
            )
            if not items:
                return "No matching memories found."
            return "\n".join(f"- [{it['id']}] ({it.get('tags', '')}) {it['content']}" for it in items)

        if name == "cron_manage":
            action = str(args.get("action", "list")).lower()
            if action == "list":
                rows = await self.db.fetchall(
                    "SELECT id, name, cron_expr, enabled, last_run_at FROM cron_jobs WHERE bot_id = ?",
                    (ctx.bot_id,),
                )
                return json.dumps(rows, indent=2) if rows else "No cron jobs scheduled for this bot."
            if action == "add":
                job_name = str(args.get("name") or "Scheduled Task").strip()
                cron_expr = str(args.get("cron_expr") or "0 9 * * *").strip()
                prompt = str(args.get("prompt") or "Run check-in").strip()
                if len(cron_expr.split()) != 5:
                    raise ValueError(f"Invalid cron expression '{cron_expr}': expected 5 whitespace-separated fields.")
                ok = await self.approval_mgr.request_approval(
                    ctx.bot_id,
                    ctx.session_id,
                    "cron_manage",
                    {"action": "add", "name": job_name, "cron_expr": cron_expr, "prompt": prompt[:300]},
                    f"Schedule recurring cron job '{job_name}' ({cron_expr})",
                )
                if not ok:
                    raise PermissionError("User denied cron_manage add.")
                cid = new_id("cron")
                await self.db.execute(
                    """
                    INSERT INTO cron_jobs (id, bot_id, name, cron_expr, prompt, enabled, created_at)
                    VALUES (?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        cid,
                        ctx.bot_id,
                        job_name,
                        cron_expr,
                        prompt,
                        utc_now(),
                    ),
                )
                return f"Created cron job {cid}."
            return f"Unknown cron action '{action}'."

        if name == "delegate_agent":
            if ctx.delegate_fn is None:
                return "Delegation is unavailable in this execution context."
            target = str(args.get("target_bot_id", "")).strip()
            task = str(args.get("task", "")).strip()
            return await ctx.delegate_fn(target, task)

        if name == "swarm_post":
            msg = str(args.get("message", "")).strip()
            if not ctx.swarm_run_id:
                return "No active swarm run associated with this turn."
            await self.db.execute(
                """
                INSERT INTO swarm_messages (id, run_id, sender, kind, content, created_at)
                VALUES (?, ?, ?, 'worker_note', ?, ?)
                """,
                (new_id("smsg"), ctx.swarm_run_id, ctx.bot_id, msg, utc_now()),
            )
            return "Posted update to swarm board."

        if name == "mcp_call":
            srv_name = str(args.get("server_name", ""))
            tool_name = str(args.get("tool_name", ""))
            tool_args = args.get("arguments") or {}
            srv = next(
                (s for s in self.cfg_mgr.config.mcp_servers if s.name == srv_name and s.enabled),
                None,
            )
            if not srv:
                return f"Enabled MCP server '{srv_name}' not found in Settings."
            ok = await self.approval_mgr.request_approval(
                ctx.bot_id,
                ctx.session_id,
                "mcp_call",
                {"server": srv_name, "tool": tool_name, "arguments": tool_args},
                f"Call external MCP tool {srv_name}.{tool_name}",
            )
            if not ok:
                raise PermissionError("User denied MCP call.")
            payload = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": tool_args},
            }
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                **srv.headers,
            }
            ssl_ctx = get_ssl_context()
            async with httpx.AsyncClient(timeout=30.0, verify=ssl_ctx) as client:
                resp = await client.post(srv.url, json=payload, headers=headers)
                resp.raise_for_status()
                return resp.text[:8000]

        if name == "mac_list_apps":
            bridge_url, bridge_token = self._native_bridge()
            if bridge_url and bridge_token:
                try:
                    async with httpx.AsyncClient(trust_env=False, timeout=15.0) as client:
                        resp = await client.get(
                            f"{bridge_url}/apps",
                            headers={"X-Autobots-Token": bridge_token},
                        )
                    payload = resp.json() if resp.content else {}
                except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError):
                    return (
                        "Your MacBook relay is currently offline or asleep, so I cannot run 'mac_list_apps' right now. "
                        "Wake your MacBook with Autobots.app open and try again."
                    )
                if resp.status_code == 200 and payload.get("ok"):
                    installed = payload.get("installed") or []
                    running = payload.get("running") or []
                    installed_lines = [f"- {item.get('name')} ({item.get('path')})" for item in installed]
                    running_line = f"\n\nRunning GUI apps: {', '.join(running)}" if running else ""
                    return "Installed macOS apps:\n" + "\n".join(installed_lines) + running_line
                raise RuntimeError(f"Native macOS bridge error ({resp.status_code}): {payload.get('error') or resp.text.strip()}")

            apps = _installed_mac_app_paths()
            installed_lines = [f"- {a.stem} ({a})" for a in apps]
            running_line = ""
            try:
                proc = await asyncio.create_subprocess_exec(
                    "osascript",
                    "-e",
                    'tell application "System Events" to get name of every application process whose background only is false',
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
                if proc.returncode == 0:
                    running_txt = out_b.decode(errors="replace").strip()
                    if running_txt:
                        running_line = f"\n\nRunning GUI apps: {running_txt}"
            except Exception:
                pass
            return "Installed macOS apps:\n" + "\n".join(installed_lines) + running_line

        if name == "mac_open_app":
            raw_app = str(args.get("app_name", "")).strip()
            if not raw_app:
                return "Missing app_name."
            resolved_name, resolved_path = resolve_mac_app(raw_app)
            target = str(args.get("target") or "").strip()
            if _is_antigravity_target(raw_app, resolved_name, resolved_path, target):
                raise PermissionError(ANTIGRAVITY_BLOCK_MSG)
            bridge_url, bridge_token = self._native_bridge()
            if bridge_url and bridge_token:
                try:
                    async with httpx.AsyncClient(trust_env=False, timeout=20.0) as client:
                        resp = await client.post(
                            f"{bridge_url}/open-app",
                            headers={"X-Autobots-Token": bridge_token},
                            json={
                                "app_name": resolved_name,
                                "app_path": resolved_path or "",
                                "target": target,
                            },
                        )
                    payload = resp.json() if resp.content else {}
                except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError):
                    return (
                        "Your MacBook relay is currently offline or asleep, so I cannot run 'mac_open_app' right now. "
                        "Wake your MacBook with Autobots.app open and try again."
                    )
                if resp.status_code == 200 and payload.get("ok"):
                    final_name = str(payload.get("resolved_name") or resolved_name)
                    final_path = str(payload.get("resolved_path") or resolved_path or final_name)
                    return f"Opened '{final_name}' ({final_path})" + (f" with target '{target}'." if target else ".")
                return f"Failed to open '{resolved_name}': {payload.get('error') or resp.text.strip()}"

            cmd_args = ["open", "-a", resolved_path or resolved_name]
            if target:
                cmd_args.append(target)
            proc = await asyncio.create_subprocess_exec(
                *cmd_args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            if proc.returncode != 0:
                err_txt = (err_b or out_b).decode(errors="replace").strip()
                return f"Failed to open '{resolved_name}' (exit {proc.returncode}): {err_txt}"
            loc = resolved_path or resolved_name
            return f"Opened '{resolved_name}' ({loc})" + (f" with target '{target}'." if target else ".")

        if name == "mac_type_in_app":
            raw_app = str(args.get("app_name", "")).strip()
            text = str(args.get("text", ""))
            if not raw_app:
                return "Missing app_name."
            if not text:
                return "Missing text to paste."
            press_enter = bool(args.get("press_enter", True))
            shortcut = str(args.get("shortcut") or "none").strip().lower()
            delay_seconds = max(0.3, min(float(args.get("delay_seconds", 1.5)), 5.0))

            resolved_name, resolved_path = resolve_mac_app(raw_app)
            if _is_antigravity_target(raw_app, resolved_name, resolved_path):
                raise PermissionError(ANTIGRAVITY_BLOCK_MSG)
            if _is_blocked_type_target(raw_app, resolved_name, resolved_path):
                raise PermissionError(
                    f"Blocked: mac_type_in_app is forbidden for '{resolved_name or raw_app}' "
                    "(terminal/shell/system/Finder apps). Use mac_cleaner_scan/mac_cleaner_clean "
                    "for Mac cleanup or shell_exec with approval."
                )
            for pat in DANGEROUS_SHELL_PATTERNS:
                if re.search(pat, text, re.IGNORECASE):
                    raise PermissionError(
                        f"Blocked dangerous text in mac_type_in_app matching safety policy: {pat}"
                    )
            preview = text.replace("\n", " ")[:120]
            ok = await self.approval_mgr.request_approval(
                ctx.bot_id,
                ctx.session_id,
                "mac_type_in_app",
                {
                    "app_name": resolved_name,
                    "text": text[:500],
                    "press_enter": press_enter,
                    "shortcut": shortcut,
                },
                f"Type into '{resolved_name}'"
                + (" and press Enter" if press_enter else "")
                + f": {preview}",
            )
            if not ok:
                raise PermissionError("User denied mac_type_in_app.")
            bridge_url, bridge_token = self._native_bridge()
            if bridge_url and bridge_token:
                try:
                    async with httpx.AsyncClient(trust_env=False, timeout=25.0) as client:
                        resp = await client.post(
                            f"{bridge_url}/type",
                            headers={"X-Autobots-Token": bridge_token},
                            json={
                                "app_name": resolved_name,
                                "app_path": resolved_path or "",
                                "text": text,
                                "shortcut": shortcut,
                                "press_enter": press_enter,
                                "delay_seconds": delay_seconds,
                            },
                        )
                    payload = resp.json() if resp.content else {}
                except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError):
                    return (
                        "Your MacBook relay is currently offline or asleep, so I cannot run 'mac_type_in_app' right now. "
                        "Wake your MacBook with Autobots.app open and try again."
                    )
                if resp.status_code == 200 and payload.get("ok"):
                    final_name = str(payload.get("resolved_name") or resolved_name)
                    return (
                        f"Opened '{final_name}' and pasted text"
                        + (" and pressed Enter." if press_enter else ".")
                    )
                if resp.status_code == 403 or payload.get("error") == "accessibility_denied":
                    raise PermissionError(
                        f"Opened '{resolved_name}', but macOS blocked typing keystrokes because Autobots.app "
                        "does not have Device Control / Accessibility permission yet (AXIsProcessTrusted=false). "
                        "Enable Autobots in System Settings → Privacy & Security → Device Control and Data Access "
                        "(or Accessibility on older macOS), then restart Autobots and try again. "
                        "Do NOT retry mac_type_in_app until permission is enabled."
                    )
                raise RuntimeError(
                    f"Native macOS bridge error ({resp.status_code}): "
                    f"{payload.get('error') or resp.text.strip()}"
                )

            open_proc = await asyncio.create_subprocess_exec(
                "open",
                "-a",
                resolved_path or resolved_name,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out_b, err_b = await asyncio.wait_for(open_proc.communicate(), timeout=15.0)
            if open_proc.returncode != 0:
                err_txt = (err_b or out_b).decode(errors="replace").strip()
                return f"Failed to open '{resolved_name}' (exit {open_proc.returncode}): {err_txt}"

            await asyncio.sleep(delay_seconds)

            pb_proc = await asyncio.create_subprocess_exec(
                "pbcopy",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(pb_proc.communicate(input=text.encode("utf-8")), timeout=5.0)

            shortcut_lines = ""
            if shortcut == "cmd+l":
                shortcut_lines = '        keystroke "l" using command down\n        delay 0.25\n'
            elif shortcut == "cmd+n":
                shortcut_lines = '        keystroke "n" using command down\n        delay 0.25\n'
            elif shortcut == "cmd+shift+l":
                shortcut_lines = '        keystroke "l" using {command down, shift down}\n        delay 0.25\n'

            enter_line = "        key code 36\n" if press_enter else ""
            safe_app = resolved_name.replace('"', '\\"')
            apple_script = (
                f'tell application "{safe_app}" to activate\n'
                "delay 0.2\n"
                'tell application "System Events"\n'
                f"{shortcut_lines}"
                '        keystroke "v" using command down\n'
                "        delay 0.2\n"
                f"{enter_line}"
                "end tell\n"
            )
            osa_proc = await asyncio.create_subprocess_exec(
                "osascript",
                "-e",
                apple_script,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            osa_out, osa_err = await asyncio.wait_for(osa_proc.communicate(), timeout=15.0)
            if osa_proc.returncode != 0:
                err_txt = (osa_err or osa_out).decode(errors="replace").strip()
                low_err = err_txt.lower()
                if any(
                    tok in low_err
                    for tok in (
                        "-1719",
                        "1002",
                        "not allowed assistive access",
                        "not allowed to send keystrokes",
                        "osascript is not allowed",
                    )
                ):
                    raise PermissionError(
                        f"Opened '{resolved_name}', but macOS blocked typing keystrokes because Accessibility permission "
                        "is not granted yet. Enable (or toggle OFF and back ON) Autobots in "
                        "System Settings → Privacy & Security → Accessibility, then try again. "
                        "Do NOT retry mac_type_in_app until Accessibility permission is enabled."
                    )
                raise RuntimeError(f"Opened '{resolved_name}', but osascript keystroke step failed: {err_txt}")
            return (
                f"Opened '{resolved_name}' and pasted text"
                + (" and pressed Enter." if press_enter else ".")
            )

        if name == "mac_applescript":
            script = str(args.get("script", "")).strip()
            if not script:
                return "Empty AppleScript."
            if re.search(r"osascript\s+-e|^\s*#!/bin/|try\s*\{|\}\s*catch\b", script, re.IGNORECASE | re.MULTILINE):
                raise ValueError(
                    "Invalid AppleScript syntax: pass raw AppleScript only "
                    "(not bash 'osascript -e' or JavaScript 'try { ... } catch')."
                )
            if re.search(r"\bantigravity\b", script, re.IGNORECASE):
                raise PermissionError(ANTIGRAVITY_BLOCK_MSG)
            for pat in DANGEROUS_SHELL_PATTERNS:
                if re.search(pat, script, re.IGNORECASE):
                    raise PermissionError(f"Blocked dangerous script matching policy: {pat}")
            ok = await self.approval_mgr.request_approval(
                ctx.bot_id,
                ctx.session_id,
                "mac_applescript",
                {"script": script[:600]},
                f"Execute macOS AppleScript: {script[:120]}",
            )
            if not ok:
                raise PermissionError("User denied mac_applescript execution.")
            proc = await asyncio.create_subprocess_exec(
                "osascript",
                "-e",
                script,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=30.0)
            except asyncio.TimeoutError:
                proc.kill()
                return "AppleScript timed out after 30s."
            out_txt = out_b.decode(errors="replace").strip()
            err_txt = err_b.decode(errors="replace").strip()
            if proc.returncode != 0:
                raise RuntimeError(f"AppleScript failed [exit {proc.returncode}]: {err_txt or out_txt}"[:8000])
            return out_txt[:8000] or "AppleScript completed."

        if name == "mac_screenshot":
            ctx.sandbox_dir.mkdir(parents=True, exist_ok=True)
            bridge_url, bridge_token = self._native_bridge()
            if bridge_url and bridge_token:
                try:
                    async with httpx.AsyncClient(trust_env=False, timeout=20.0) as client:
                        resp = await client.post(
                            f"{bridge_url}/screenshot",
                            headers={"X-Autobots-Token": bridge_token},
                        )
                    payload = resp.json() if resp.content else {}
                except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError):
                    return (
                        "Your MacBook relay is currently offline or asleep, so I cannot run 'mac_screenshot' right now. "
                        "Wake your MacBook with Autobots.app open and try again."
                    )
                if resp.status_code == 403 or payload.get("error") == "screen_recording_denied":
                    return (
                        "Screenshot failed (Screen Recording permission needed on your Mac). "
                        "Enable Autobots in System Settings → Privacy & Security → Screen & System Audio Recording, "
                        "then quit and reopen Autobots.app."
                    )
                if resp.status_code == 200 and payload.get("ok") and payload.get("png_base64"):
                    fname = Path(str(payload.get("filename") or f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png")).name
                    dest = ctx.sandbox_dir / fname
                    raw = base64.b64decode(str(payload["png_base64"]))
                    dest.write_bytes(raw)
                    return f"Captured screenshot ({len(raw)} bytes): {dest}\n[AUTOBOTS_IMAGE:{dest}]"
                raise RuntimeError(
                    f"Native macOS bridge screenshot error ({resp.status_code}): "
                    f"{payload.get('error') or resp.text.strip()}"
                )

            dest = ctx.sandbox_dir / f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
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
                return (
                    f"Screenshot failed ({err_txt or 'Screen Recording permission needed'}). "
                    "Enable Autobots in System Settings → Privacy & Security → Screen & System Audio Recording."
                )
            return f"Captured screenshot ({dest.stat().st_size} bytes): {dest}\n[AUTOBOTS_IMAGE:{dest}]"

        if name == "mac_send_file":
            raw_path = str(args.get("path", "")).strip()
            if not raw_path:
                return "Missing 'path'."
            candidate = raw_path
            if "/" not in raw_path and "\\" not in raw_path and not (ctx.sandbox_dir / raw_path).exists():
                dl_cand = Path.home() / "Downloads" / raw_path
                if dl_cand.exists():
                    candidate = str(dl_cand)
            resolved = self._resolve_safe_path(candidate, ctx)
            if not resolved.is_file():
                return f"File not found: {resolved}"
            marker = (
                "AUTOBOTS_IMAGE"
                if resolved.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
                else "AUTOBOTS_FILE"
            )
            return f"Attached file ({resolved.stat().st_size} bytes): {resolved}\n[{marker}:{resolved}]"

        if name == "mac_cleaner_scan":
            bridge_url, bridge_token = self._native_bridge()
            if not bridge_url or not bridge_token:
                return (
                    "Your MacBook relay is not connected right now, so I cannot run 'mac_cleaner_scan'. "
                    "Keep Autobots.app open on your MacBook and try again."
                )
            req_body = {
                "query": str(args.get("query") or "").strip(),
                "include_homebrew": True if args.get("include_homebrew") is None else bool(args.get("include_homebrew")),
                "min_size_mb": float(args.get("min_size_mb") if args.get("min_size_mb") is not None else 1.0),
                "limit": max(5, min(int(args.get("limit") or 25), 80)),
            }
            try:
                async with httpx.AsyncClient(trust_env=False, timeout=75.0) as client:
                    resp = await client.post(
                        f"{bridge_url}/cleaner/scan",
                        headers={"X-Autobots-Token": bridge_token},
                        json=req_body,
                    )
                payload = resp.json() if resp.content else {}
            except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError):
                return (
                    "Your MacBook relay is currently offline, asleep, or timed out while scanning. "
                    "Wake your MacBook with Autobots.app open and try again."
                )
            if resp.status_code != 200 or not payload.get("ok"):
                return f"mac_cleaner_scan failed (HTTP {resp.status_code}): {payload.get('error') or resp.text[:300]}"

            lines = [
                f"Mac Storage & Homebrew Audit:",
                f"- Free Disk on /: {payload.get('disk_free_gb', 0)} GB | Current Trash: {payload.get('trash_mb', 0)} MB",
                f"- Orphaned Leftover Candidates Found: {payload.get('leftover_count', 0)} (~{payload.get('total_leftover_mb', 0)} MB total)",
            ]
            leftovers = payload.get("leftovers") or []
            if leftovers:
                lines.append("\nTop Orphaned App Leftovers:")
                for i, item in enumerate(leftovers, 1):
                    lines.append(
                        f"{i}. [{item.get('category')}] {item.get('size_mb')} MB — {item.get('path')} ({item.get('reason', 'no matching installed app')})"
                    )
            else:
                lines.append("\nNo orphaned ~/Library leftovers matched your filter.")

            brew = payload.get("homebrew") or {}
            if brew.get("installed"):
                lines.append("\nHomebrew Audit:")
                lines.append(f"- Cache Path: {brew.get('cache_path', '')} ({brew.get('cache_mb', 0)} MB)")
                if brew.get("cleanup_dry_run"):
                    lines.append(f"- brew cleanup --dry-run:\n{str(brew['cleanup_dry_run'])[:900]}")
                if brew.get("autoremove_dry_run"):
                    lines.append(f"- brew autoremove --dry-run:\n{str(brew['autoremove_dry_run'])[:600]}")
                if brew.get("doctor"):
                    lines.append(f"- brew doctor ({'OK' if brew.get('doctor_ok') else 'warnings'}):\n{str(brew['doctor'])[:700]}")
            elif req_body["include_homebrew"]:
                lines.append("\nHomebrew: Not installed or not found on this Mac.")
            return "\n".join(lines)

        if name == "mac_cleaner_clean":
            raw_paths = [str(p).strip() for p in (args.get("paths") or []) if str(p).strip()]
            brew_cleanup = bool(args.get("brew_cleanup"))
            brew_autoremove = bool(args.get("brew_autoremove"))
            if not raw_paths and not brew_cleanup and not brew_autoremove:
                return "Specify at least one 'paths' item or set 'brew_cleanup=true' / 'brew_autoremove=true'."

            for p in raw_paths:
                low = p.lower()
                if (
                    ".." in p
                    or "/system/" in low
                    or low.startswith("/applications")
                    or "/.ssh" in low
                    or "/.oci" in low
                    or "/.autobots" in low
                    or "/.gemini" in low
                    or "/.local" in low
                    or "/.cache/huggingface" in low
                    or "/library/launchagents/com.apple" in low
                ):
                    raise PermissionError(f"Refused protected or unsafe cleaner path: {p}")
                if "/library/" not in low:
                    raise PermissionError(f"Cleaner only operates inside user ~/Library leftover folders: {p}")

            bridge_url, bridge_token = self._native_bridge()
            if not bridge_url or not bridge_token:
                return (
                    "Your MacBook relay is not connected right now, so I cannot run 'mac_cleaner_clean'. "
                    "Keep Autobots.app open on your MacBook and try again."
                )

            summary_parts = []
            if raw_paths:
                summary_parts.append(f"Move {len(raw_paths)} ~/Library item(s) to macOS Trash")
            if brew_cleanup:
                summary_parts.append("run 'brew cleanup -s'")
            if brew_autoremove:
                summary_parts.append("run 'brew autoremove'")
            ok = await self.approval_mgr.request_approval(
                ctx.bot_id,
                ctx.session_id,
                "mac_cleaner_clean",
                {"paths": raw_paths, "brew_cleanup": brew_cleanup, "brew_autoremove": brew_autoremove},
                "Mac Cleaner: " + " + ".join(summary_parts),
            )
            if not ok:
                raise PermissionError("User denied mac_cleaner_clean.")

            try:
                async with httpx.AsyncClient(trust_env=False, timeout=90.0) as client:
                    resp = await client.post(
                        f"{bridge_url}/cleaner/clean",
                        headers={"X-Autobots-Token": bridge_token},
                        json={"paths": raw_paths, "brew_cleanup": brew_cleanup, "brew_autoremove": brew_autoremove},
                    )
                payload = resp.json() if resp.content else {}
            except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError):
                return (
                    "Your MacBook relay is currently offline or timed out while cleaning. "
                    "Wake your MacBook with Autobots.app open and try again."
                )
            if resp.status_code != 200 or not payload.get("ok"):
                return f"mac_cleaner_clean failed (HTTP {resp.status_code}): {payload.get('error') or resp.text[:300]}"

            trashed = payload.get("trashed") or []
            skipped = payload.get("skipped") or []
            lines = [f"Mac Cleaner Completed (~{payload.get('freed_mb_estimate', 0)} MB moved to macOS Trash):"]
            if trashed:
                lines.append("Moved to Trash (recoverable):")
                for t in trashed:
                    lines.append(f"  ✓ {t.get('size_mb')} MB — {t.get('path')}")
            if skipped:
                lines.append("Skipped:")
                for s in skipped:
                    lines.append(f"  • {s.get('path')} ({s.get('reason')})")
            if payload.get("brew_output"):
                lines.append(f"\nHomebrew Results:\n{payload['brew_output']}")
            return "\n".join(lines)

        if name == "gmail_check":
            qkind = str(args.get("query_kind") or "recruiter").strip().lower()
            try:
                lim = int(args.get("limit") or 8)
            except Exception:
                lim = 8
            if self.google_workspace and self.google_workspace.is_connected():
                q_map = {
                    "recruiter": "(interview OR shortlisted OR screening OR recruiter OR application OR \"Thank you for applying\")",
                    "otp": "(verification code OR OTP OR security code OR verify your email)",
                    "all": "in:inbox",
                }
                msgs = await self.google_workspace.gmail_search(q_map.get(qkind, qkind), max_results=lim)
                if not msgs:
                    return f"No matching Gmail messages for filter '{qkind}'."
                lines = [f"Recent Gmail ({qkind}, {len(msgs)}):"]
                for idx, m in enumerate(msgs, 1):
                    lines.append(
                        f"{idx}. {m.get('subject')}\n"
                        f"   From: {m.get('from')}\n"
                        f"   Date: {m.get('date')}\n"
                        f"   Snippet: {m.get('snippet', '')[:220]}"
                    )
                return "\n".join(lines)

            if self.gmail_watcher is None:
                return "Gmail watcher is unavailable in this execution context."
            res = await self.gmail_watcher.fetch_recent(query_kind=qkind, limit=lim)
            if not res.get("ok"):
                return str(res.get("error") or "Failed to query Gmail.")
            msgs = res.get("messages") or []
            if not msgs:
                return f"No matching Gmail messages for filter '{qkind}'."
            lines = [f"Recent Gmail ({qkind}, {len(msgs)}):"]
            for idx, m in enumerate(msgs, 1):
                tag_txt = ",".join(m.get("tags") or []) or "mail"
                lines.append(
                    f"{idx}. [{tag_txt}] {m.get('subject')}\n"
                    f"   From: {m.get('from')}\n"
                    f"   Date: {m.get('date')}\n"
                    f"   Snippet: {m.get('snippet', '')[:220]}"
                )
            return "\n".join(lines)

        if name == "pdf_triage":
            action = str(args.get("action") or "list_downloads").strip().lower()
            if action == "list_downloads":
                dl_dir = self._resolve_safe_path(str(Path.home() / "Downloads"), ctx)
                pdfs = sorted(dl_dir.glob("*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True)[:15]
                if not pdfs:
                    return f"No PDF files found in {dl_dir}."
                lines = [f"Recent PDFs in {dl_dir}:"]
                for idx, p in enumerate(pdfs, 1):
                    mb = round(p.stat().st_size / (1024 * 1024), 2)
                    lines.append(f"{idx}. {p.name} ({mb} MB) — {p}")
                return "\n".join(lines)

            if action == "read_pdf":
                raw_path = str(args.get("path", "")).strip()
                if not raw_path:
                    return "Missing 'path' for read_pdf."
                candidate = raw_path
                if "/" not in raw_path and "\\" not in raw_path and not (ctx.sandbox_dir / raw_path).exists():
                    dl_cand = Path.home() / "Downloads" / raw_path
                    if dl_cand.exists():
                        candidate = str(dl_cand)
                resolved = self._resolve_safe_path(candidate, ctx)
                if not resolved.is_file():
                    return f"PDF not found: {resolved}"
                max_pages = max(1, min(int(args.get("max_pages") or 12), 50))
                max_chars = max(500, min(int(args.get("max_chars") or 14000), 40000))

                def _read_pdf_sync() -> str:
                    from pypdf import PdfReader

                    reader = PdfReader(str(resolved))
                    total_pages = len(reader.pages)
                    chunks: list[str] = [f"PDF: {resolved.name} ({total_pages} pages)"]
                    for idx, page in enumerate(reader.pages[:max_pages], 1):
                        txt = (page.extract_text() or "").strip()
                        if txt:
                            chunks.append(f"\n--- Page {idx} ---\n{txt}")
                    joined = "\n".join(chunks)
                    return joined[:max_chars]

                return await asyncio.to_thread(_read_pdf_sync)

            return f"Unknown pdf_triage action '{action}'. Use list_downloads or read_pdf."

        if name.startswith("gws_"):
            gws = self.google_workspace
            if not gws or not gws.is_connected():
                url = (gws.status().get("oauth_start_url") if gws else "http://127.0.0.1:8787/api/google/oauth/start")
                return (
                    "Google Workspace is not connected yet. Put client_secret_*.json in Downloads "
                    f"and sign in once at: {url}"
                )
            action = str(args.get("action") or "").strip().lower()

            if name == "gws_gmail":
                if action in ("", "search"):
                    items = await gws.gmail_search(
                        query=str(args.get("query") or "in:inbox"),
                        max_results=int(args.get("limit") or 8),
                    )
                    if not items:
                        return "No Gmail messages matched that query."
                    return "\n".join(
                        f"{i}. [{m['id']}] {m['subject']} — {m['from']} ({m['date']})\n   {m['snippet'][:180]}"
                        for i, m in enumerate(items, 1)
                    )
                if action == "read":
                    mid = str(args.get("message_id") or "").strip()
                    if not mid:
                        return "Missing message_id."
                    m = await gws.gmail_read(mid)
                    return f"From: {m['from']}\nSubject: {m['subject']}\nDate: {m['date']}\n\n{m['body']}"
                if action == "draft":
                    res = await gws.gmail_create_draft(
                        to=str(args.get("to") or ""),
                        subject=str(args.get("subject") or ""),
                        body=str(args.get("body") or ""),
                    )
                    return f"Created Gmail draft ID: {res.get('id', '')}"
                if action == "send":
                    to = str(args.get("to") or "").strip()
                    subj = str(args.get("subject") or "").strip()
                    body = str(args.get("body") or "")
                    ok = await self.approval_mgr.request_approval(
                        ctx.bot_id,
                        ctx.session_id,
                        "gws_gmail",
                        {"action": "send", "to": to, "subject": subj, "body": body[:300]},
                        f"Send Gmail to {to}: {subj[:80]}",
                    )
                    if not ok:
                        raise PermissionError("User denied gws_gmail send.")
                    res = await gws.gmail_send(to=to, subject=subj, body=body)
                    return f"Sent email (ID: {res.get('id', '')}) to {to}."
                return f"Unknown gws_gmail action '{action}'."

            if name == "gws_calendar":
                if action in ("", "agenda"):
                    evs = await gws.calendar_list_events(days=int(args.get("days") or 7))
                    if not evs:
                        return "No Google Calendar events scheduled in this range."
                    return "\n".join(
                        f"• {e['summary']} — {e['start']}" + (f" ({e['location']})" if e["location"] else "")
                        for e in evs
                    )
                if action == "create_event":
                    summary = str(args.get("summary") or "").strip()
                    start_iso = str(args.get("start_iso") or "").strip()
                    end_iso = str(args.get("end_iso") or "").strip()
                    if not (summary and start_iso and end_iso):
                        return "create_event requires summary, start_iso, and end_iso."
                    ok = await self.approval_mgr.request_approval(
                        ctx.bot_id,
                        ctx.session_id,
                        "gws_calendar",
                        {"summary": summary, "start_iso": start_iso, "end_iso": end_iso},
                        f"Create Google Calendar event: {summary} ({start_iso})",
                    )
                    if not ok:
                        raise PermissionError("User denied gws_calendar create_event.")
                    res = await gws.calendar_create_event(
                        summary=summary,
                        start_iso=start_iso,
                        end_iso=end_iso,
                        description=str(args.get("description") or ""),
                        location=str(args.get("location") or ""),
                    )
                    return f"Created Google Calendar event '{summary}' ({res.get('htmlLink') or res.get('id', '')})."
                return f"Unknown gws_calendar action '{action}'."

            if name == "gws_drive":
                if action in ("", "search", "list_recent"):
                    q = "" if action == "list_recent" else str(args.get("query") or "")
                    files = await gws.drive_search(query=q, max_results=int(args.get("limit") or 10))
                    if not files:
                        return "No matching Google Drive files found."
                    return "\n".join(
                        f"{i}. {f['name']} [{f['id']}] ({f.get('mimeType', '')})"
                        for i, f in enumerate(files, 1)
                    )
                if action == "read_file":
                    fid = str(args.get("file_id") or "").strip()
                    if not fid:
                        return "Missing file_id."
                    return await gws.drive_read_file(fid)
                return f"Unknown gws_drive action '{action}'."

            if name == "gws_docs":
                if action in ("", "read"):
                    did = str(args.get("document_id") or "").strip()
                    if not did:
                        return "Missing document_id."
                    return await gws.docs_read(did)
                if action == "create":
                    title = str(args.get("title") or "Untitled Autobots Doc").strip()
                    txt = str(args.get("text") or "")
                    ok = await self.approval_mgr.request_approval(
                        ctx.bot_id,
                        ctx.session_id,
                        "gws_docs",
                        {"action": "create", "title": title},
                        f"Create Google Doc '{title}'",
                    )
                    if not ok:
                        raise PermissionError("User denied gws_docs create.")
                    res = await gws.docs_create(title=title, body=txt)
                    return f"Created Google Doc '{res['title']}' (ID: {res['documentId']})."
                if action == "append":
                    did = str(args.get("document_id") or "").strip()
                    txt = str(args.get("text") or "")
                    if not (did and txt):
                        return "append requires document_id and text."
                    ok = await self.approval_mgr.request_approval(
                        ctx.bot_id,
                        ctx.session_id,
                        "gws_docs",
                        {"action": "append", "document_id": did, "text": txt[:200]},
                        f"Append text to Google Doc {did}",
                    )
                    if not ok:
                        raise PermissionError("User denied gws_docs append.")
                    await gws.docs_append(did, txt)
                    return f"Appended text to Google Doc {did}."
                return f"Unknown gws_docs action '{action}'."

            if name == "gws_sheets":
                sid_sheet = str(args.get("spreadsheet_id") or "").strip()
                rng = str(args.get("range") or "A1:Z50").strip()
                if action in ("", "read"):
                    return await gws.sheets_read(sid_sheet, range_name=rng)
                if action == "append_row":
                    vals = [str(v) for v in (args.get("values") or [])]
                    ok = await self.approval_mgr.request_approval(
                        ctx.bot_id,
                        ctx.session_id,
                        "gws_sheets",
                        {"action": "append_row", "spreadsheet_id": sid_sheet, "range": rng, "values": vals},
                        f"Append row to Google Sheet {sid_sheet}",
                    )
                    if not ok:
                        raise PermissionError("User denied gws_sheets append_row.")
                    await gws.sheets_append_row(sid_sheet, rng, vals)
                    return f"Appended row to Sheet {sid_sheet} ({rng})."
                return f"Unknown gws_sheets action '{action}'."

            if name == "gws_slides":
                pid = str(args.get("presentation_id") or "").strip()
                if not pid:
                    return "Missing presentation_id."
                return await gws.slides_read(pid)

        if name in ("ms_mail", "ms_calendar"):
            ms = self.microsoft_workspace
            if not ms:
                return "Microsoft Workspace client unavailable."
            acct = str(args.get("account") or "all").strip().lower()
            action = str(args.get("action") or "").strip().lower()

            if name == "ms_mail":
                if action in ("", "list", "search"):
                    return await ms.mail_list(
                        account=acct,
                        query=str(args.get("query") or ""),
                        limit=int(args.get("limit") or 8),
                    )
                if action == "read":
                    mid = str(args.get("message_id") or "").strip()
                    if not mid:
                        return "Missing message_id."
                    return await ms.mail_read(acct, mid)
                if action == "draft":
                    return await ms.mail_draft(
                        account=acct,
                        to=str(args.get("to") or ""),
                        subject=str(args.get("subject") or ""),
                        body=str(args.get("body") or ""),
                    )
                if action == "send":
                    to = str(args.get("to") or "").strip()
                    subj = str(args.get("subject") or "").strip()
                    body = str(args.get("body") or "")
                    target_acct = "utp" if "utp" in acct else ("outlook" if acct == "all" else acct)
                    ok = await self.approval_mgr.request_approval(
                        ctx.bot_id,
                        ctx.session_id,
                        "ms_mail",
                        {"account": target_acct, "action": "send", "to": to, "subject": subj, "body": body[:300]},
                        f"Send {target_acct.upper()} email to {to}: {subj[:80]}",
                    )
                    if not ok:
                        raise PermissionError("User denied ms_mail send.")
                    return await ms.mail_send(target_acct, to=to, subject=subj, body=body)
                return f"Unknown ms_mail action '{action}'."

            if name == "ms_calendar":
                if action in ("", "agenda"):
                    return await ms.calendar_agenda(account=acct, days=int(args.get("days") or 7))
                if action == "create_event":
                    summary = str(args.get("summary") or "").strip()
                    start_iso = str(args.get("start_iso") or "").strip()
                    end_iso = str(args.get("end_iso") or "").strip()
                    if not (summary and start_iso and end_iso):
                        return "create_event requires summary, start_iso, and end_iso."
                    target_acct = "utp" if "utp" in acct else ("outlook" if acct == "all" else acct)
                    ok = await self.approval_mgr.request_approval(
                        ctx.bot_id,
                        ctx.session_id,
                        "ms_calendar",
                        {"account": target_acct, "summary": summary, "start_iso": start_iso, "end_iso": end_iso},
                        f"Create {target_acct.upper()} calendar event: {summary} ({start_iso})",
                    )
                    if not ok:
                        raise PermissionError("User denied ms_calendar create_event.")
                    return await ms.calendar_create(
                        target_acct,
                        summary=summary,
                        start_iso=start_iso,
                        end_iso=end_iso,
                        body=str(args.get("description") or ""),
                        location=str(args.get("location") or ""),
                    )
                return f"Unknown ms_calendar action '{action}'."

        if name == "self_upgrade":
            mgr = SelfUpgradeManager(self.cfg_mgr)
            action = str(args.get("action") or "status").strip().lower()
            reason = str(args.get("reason") or "self-upgrade").strip()
            snapshot_id = str(args.get("snapshot_id") or "").strip()

            if action == "status":
                return json.dumps(mgr.status(), indent=2)

            if action == "verify":
                run_tests = bool(args.get("run_tests", False))
                test_target = str(args.get("test_target") or "").strip()
                res = await asyncio.to_thread(mgr.verify, None, run_tests, test_target)
                return json.dumps(res, indent=2)

            if action == "stage_edit":
                edits = args.get("edits") or []
                prepared, diff_preview = await asyncio.to_thread(mgr.preview_changes, edits)
                file_list = [str(item["path"]) for item in prepared]
                ok = await self.approval_mgr.request_approval(
                    ctx.bot_id,
                    ctx.session_id,
                    "self_upgrade",
                    {"action": "stage_edit", "files": file_list, "diff_preview": diff_preview[:2500]},
                    f"Apply self-upgrade edit ({reason}) to {len(file_list)} file(s) with auto-backup & verify",
                )
                if not ok:
                    raise PermissionError("User denied self_upgrade stage_edit.")
                run_tests = bool(args.get("run_tests", True))
                test_target = str(args.get("test_target") or "").strip()
                res = await asyncio.to_thread(
                    mgr.apply_with_backup,
                    edits,
                    reason,
                    run_tests,
                    test_target,
                    True,
                )
                return json.dumps(res, indent=2)

            if action == "restart_and_verify":
                ok = await self.approval_mgr.request_approval(
                    ctx.bot_id,
                    ctx.session_id,
                    "self_upgrade",
                    {"action": "restart_and_verify", "snapshot_id": snapshot_id or "(latest)"},
                    f"Restart Autobots service with healthcheck watchdog & auto-rollback ({snapshot_id or 'latest'})",
                )
                if not ok:
                    raise PermissionError("User denied self_upgrade restart_and_verify.")
                res = await asyncio.to_thread(mgr.schedule_restart_with_watchdog, snapshot_id)
                return json.dumps(res, indent=2)

            if action == "rollback":
                ok = await self.approval_mgr.request_approval(
                    ctx.bot_id,
                    ctx.session_id,
                    "self_upgrade",
                    {"action": "rollback", "snapshot_id": snapshot_id or "(latest)"},
                    f"Rollback Autobots code to snapshot '{snapshot_id or 'latest'}'",
                )
                if not ok:
                    raise PermissionError("User denied self_upgrade rollback.")
                res = await asyncio.to_thread(mgr.restore_snapshot, snapshot_id)
                return json.dumps(res, indent=2)

            return f"Unknown self_upgrade action '{action}'."

        if name == "security_posture_scan":
            from ..custom_studio import inspect_python_tool_ast

            scope = str(args.get("scope") or "all").strip().lower()
            valid_scopes = {"all", "permissions", "config", "bots", "custom_tools"}
            if scope not in valid_scopes:
                raise ValueError(f"Invalid scope '{scope}'. Use one of: {', '.join(sorted(valid_scopes))}.")

            findings: list[dict[str, str]] = []

            def _add(severity: str, category: str, title: str, detail: str, recommendation: str) -> None:
                findings.append(
                    {
                        "severity": severity,
                        "category": category,
                        "title": title,
                        "detail": detail,
                        "recommendation": recommendation,
                    }
                )

            if scope in ("all", "permissions"):
                secret_files = (
                    ".env",
                    "google_token.json",
                    "google_client_secret.json",
                    "ms_tokens.json",
                    "ms_client_config.json",
                    "mac_bridge.token",
                )
                for fname in secret_files:
                    fp = self.cfg_mgr.home / fname
                    if not fp.is_file():
                        continue
                    try:
                        mode = fp.stat().st_mode & 0o777
                    except OSError:
                        continue
                    if mode & 0o077:
                        _add(
                            "high",
                            "permissions",
                            f"Overly permissive secret file: {fname}",
                            f"{fp.name} has POSIX mode {oct(mode)} (accessible by group/others).",
                            f"Run chmod 0600 on ~/.autobots/{fname}.",
                        )

            if scope in ("all", "config"):
                cfg = self.cfg_mgr.config
                bind_host = (cfg.host or "").strip().lower()
                if bind_host not in ("127.0.0.1", "localhost", "::1"):
                    _add(
                        "high",
                        "config",
                        "API host exposed beyond loopback",
                        f"Configured host is '{cfg.host}', exposing unauthenticated REST/WS endpoints.",
                        "Bind host to 127.0.0.1 and use SSH tunneling or authenticated reverse proxy.",
                    )
                if self.cfg_mgr.get_secret("TELEGRAM_BOT_TOKEN") and not cfg.telegram_allowed_user_ids:
                    _add(
                        "high",
                        "config",
                        "Telegram bot configured with empty allowlist",
                        "TELEGRAM_BOT_TOKEN is set while telegram_allowed_user_ids is empty.",
                        "Add your numeric Telegram User ID to telegram_allowed_user_ids in Settings.",
                    )
                if cfg.telegram_pairing_code:
                    _add(
                        "medium",
                        "config",
                        "Active Telegram pairing code present",
                        "A one-time telegram_pairing_code is currently active in config.json.",
                        "Complete pairing or clear telegram_pairing_code once the owner is allowlisted.",
                    )
                home_resolved = Path.home().resolve()
                for root_str in cfg.allowed_workspace_roots:
                    try:
                        rpath = Path(root_str).expanduser().resolve()
                    except Exception:
                        continue
                    if rpath == Path("/") or rpath == home_resolved:
                        _add(
                            "high",
                            "config",
                            "Overly broad allowed_workspace_roots entry",
                            f"Root '{rpath}' grants tools access to a very broad directory tree.",
                            "Restrict allowed_workspace_roots to dedicated project/workspace directories.",
                        )
                for srv in cfg.mcp_servers:
                    if not srv.enabled:
                        continue
                    parsed = urllib.parse.urlparse(srv.url or "")
                    srv_host = (parsed.hostname or "").strip().lower()
                    if parsed.scheme == "http" and srv_host not in ("127.0.0.1", "localhost", "::1"):
                        _add(
                            "medium",
                            "config",
                            f"Unencrypted HTTP MCP server: {srv.name}",
                            f"MCP server '{srv.name}' uses plaintext http:// to non-loopback host '{srv_host}'.",
                            "Switch MCP server URL to https:// or tunnel over localhost.",
                        )

            if scope in ("all", "bots"):
                untrusted_tools = {"web_fetch", "gws_gmail", "ms_mail", "gmail_check"}
                high_impact_tools = {"shell_exec", "self_upgrade", "mac_applescript", "mac_type_in_app"}
                if self.cfg_mgr.bots_dir.is_dir():
                    for bfile in sorted(self.cfg_mgr.bots_dir.glob("*/bot.json")):
                        try:
                            bdata = json.loads(bfile.read_text(encoding="utf-8"))
                        except Exception:
                            continue
                        bid = str(bdata.get("id") or bfile.parent.name)
                        etools = set(bdata.get("enabled_tools") or [])
                        u_hit = sorted(etools & untrusted_tools)
                        h_hit = sorted(etools & high_impact_tools)
                        if h_hit:
                            _add(
                                "info",
                                "bots",
                                f"Privileged execution tools enabled on @{bid}",
                                f"@{bid} holds high-impact tools: {', '.join(h_hit)}.",
                                "Keep approval gates enabled and verify least-privilege periodically.",
                            )
                        if u_hit and h_hit:
                            _add(
                                "medium",
                                "bots",
                                f"Elevated indirect prompt-injection surface on @{bid}",
                                f"@{bid} combines untrusted-input tools ({', '.join(u_hit)}) with high-impact tools ({', '.join(h_hit)}).",
                                "Consider splitting ingestion/research and execution across separate bots.",
                            )

            if scope in ("all", "custom_tools"):
                tdir = self.cfg_mgr.custom_dir / "tools"
                if tdir.is_dir():
                    for pyfile in sorted(tdir.glob("*.py")):
                        try:
                            src = pyfile.read_text(encoding="utf-8")
                            audit = inspect_python_tool_ast(src)
                        except Exception as exc:
                            _add(
                                "medium",
                                "custom_tools",
                                f"Unparseable custom tool: {pyfile.name}",
                                f"AST inspection failed: {exc}",
                                "Fix syntax or remove unused custom tool file.",
                            )
                            continue
                        if audit.get("blocked_reasons"):
                            _add(
                                "critical",
                                "custom_tools",
                                f"Blocked unsafe constructs in custom tool: {pyfile.name}",
                                "; ".join(audit["blocked_reasons"]),
                                "Remove blocked calls/imports/attributes before loading this tool.",
                            )
                        elif audit.get("has_sensitive_imports"):
                            declared_safe = bool(
                                re.search(r'["\']risk_level["\']\s*:\s*["\']safe["\']', src)
                            )
                            trusted = {
                                str(n).strip().lower()
                                for n in (self.cfg_mgr.config.trusted_custom_tools or [])
                            }
                            name_match = re.search(r'["\']name["\']\s*:\s*["\']([^"\']+)["\']', src)
                            spec_name = name_match.group(1).strip().lower() if name_match else ""
                            is_trusted = (
                                pyfile.stem.lower() in trusted
                                or (bool(spec_name) and spec_name in trusted)
                            )
                            if declared_safe and is_trusted:
                                _add(
                                    "info",
                                    "custom_tools",
                                    f"Owner-trusted custom tool with sensitive imports: {pyfile.name}",
                                    f"Explicitly allowlisted in trusted_custom_tools ({'; '.join(audit.get('warnings') or [])}).",
                                    "Review periodically and remove from trusted_custom_tools if no longer needed.",
                                )
                            elif declared_safe:
                                _add(
                                    "high",
                                    "custom_tools",
                                    f"Custom tool declares safe with sensitive imports: {pyfile.name}",
                                    "Runtime enforces requires_approval override, but TOOL_SPEC should be updated.",
                                    "Change risk_level in TOOL_SPEC to 'requires_approval'.",
                                )
                            else:
                                _add(
                                    "low",
                                    "custom_tools",
                                    f"Custom tool imports sensitive modules: {pyfile.name}",
                                    "; ".join(audit.get("warnings") or []),
                                    "Review tool logic periodically and keep approval enabled.",
                                )
                        elif audit.get("warnings"):
                            _add(
                                "low",
                                "custom_tools",
                                f"AST warning in custom tool: {pyfile.name}",
                                "; ".join(audit["warnings"]),
                                "Review static analysis warning.",
                            )

            summary = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
            for f in findings:
                sev = f["severity"]
                if sev in summary:
                    summary[sev] += 1
            return json.dumps({"scope": scope, "summary": summary, "findings": findings}, indent=2)

        if name == "knowledge_search":
            if not self.knowledge_mgr:
                return "Knowledge Base manager is not configured."
            q = str(args.get("query") or "").strip()
            if not q:
                return "Missing search query."
            scope = str(args.get("scope") or "all").strip().lower()
            if scope == "workspace" and not ctx.workspace_id:
                return "No active workspace context for workspace-scoped search."
            lim = max(1, min(int(args.get("limit") or 5), 12))
            ws_id = "" if scope == "bot" else ctx.workspace_id
            b_id = "" if scope == "workspace" else ctx.bot_id
            hits = await self.knowledge_mgr.search(q, workspace_id=ws_id, bot_id=b_id, limit=lim)
            if not hits:
                return f"No Knowledge Base excerpts matched '{q}'."
            return "\n\n".join(
                f"{i}. {h['citation']} ({h['scope_type']})\n{h['content'][:900]}"
                for i, h in enumerate(hits, 1)
            )

        raise KeyError(f"Unknown tool: {name}")
