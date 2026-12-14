"""Curated local tools library and execution engine with sandbox + approval gates."""

from __future__ import annotations

import asyncio
import html
import importlib.util
import json
import re
import ssl
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

import certifi
import httpx

from ..approvals import ApprovalManager
from ..config import ConfigManager
from ..db import Database, new_id, utc_now
from ..memory import MemoryManager


DANGEROUS_SHELL_PATTERNS = [
    r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+/(?:\s|$|\*)",
    r"\brm\s+-[a-zA-Z]*f[a-zA-Z]*r[a-zA-Z]*\s+/(?:\s|$|\*)",
    r"\bmkfs\b",
    r"\bdd\s+if=",
    r":\(\)\s*\{\s*:\|:&\s*\};:",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bdiskutil\s+erase",
]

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


@dataclass
class ToolExecutionContext:
    bot_id: str
    session_id: str
    sandbox_dir: Path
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
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.db = db
        self.memory_mgr = memory_mgr
        self.approval_mgr = approval_mgr
        self._builtin_specs = self._build_builtin_specs()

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
        ]

    def load_custom_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        tdir = self.cfg_mgr.custom_dir / "tools"
        if not tdir.exists():
            return tools
        for pyfile in sorted(tdir.glob("*.py")):
            try:
                spec = importlib.util.spec_from_file_location(f"autobots_custom_{pyfile.stem}", pyfile)
                if not spec or not spec.loader:
                    continue
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                tspec = getattr(mod, "TOOL_SPEC", None)
                run_fn = getattr(mod, "run", None)
                if isinstance(tspec, dict) and callable(run_fn):
                    tools.append(
                        {
                            "name": tspec.get("name") or pyfile.stem,
                            "source": "custom",
                            "category": tspec.get("category") or "Custom",
                            "risk_level": tspec.get("risk_level") or "requires_approval",
                            "description": tspec.get("description") or "Custom user tool",
                            "parameters": tspec.get("parameters") or {"type": "object", "properties": {}},
                            "path": str(pyfile),
                            "_runner": run_fn,
                            "code": pyfile.read_text(encoding="utf-8"),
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
                res = runner(args, {"bot_id": ctx.bot_id, "sandbox_dir": str(ctx.sandbox_dir)})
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
            matches = [str(m) for m in sorted(d.rglob(pattern))[:100]]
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
            cwd = ctx.sandbox_dir
            if args.get("cwd"):
                cwd = self._resolve_safe_path(str(args["cwd"]), ctx)
            is_readonly = any(cmd.startswith(prefix) for prefix in READONLY_SHELL_PREFIXES) and not any(
                ch in cmd for ch in (";", "&&", "||", ">", "`", "$(")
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
            proc = await asyncio.create_subprocess_shell(
                cmd,
                cwd=str(cwd),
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
            max_res = int(args.get("max_results") or 5)
            ssl_ctx = ssl.create_default_context(cafile=certifi.where())
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, verify=ssl_ctx) as client:
                resp = await client.post(
                    "https://lite.duckduckgo.com/lite/",
                    data={"q": q},
                    headers={"User-Agent": "Autobots/1.0"},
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
            results = []
            for idx, (href, title_raw) in enumerate(links[:max_res]):
                title = html.unescape(re.sub(r"<[^>]+>", "", title_raw)).strip()
                snip = (
                    html.unescape(re.sub(r"<[^>]+>", "", snippets[idx])).strip()
                    if idx < len(snippets)
                    else ""
                )
                results.append(f"{idx+1}. {title}\n   URL: {href}\n   {snip}")
            return "\n\n".join(results) if results else "No search results returned."

        if name == "web_fetch":
            url = str(args.get("url", "")).strip()
            if not url.startswith(("http://", "https://")):
                return "URL must start with http:// or https://"
            max_chars = int(args.get("max_chars") or 8000)
            ssl_ctx = ssl.create_default_context(cafile=certifi.where())
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, verify=ssl_ctx) as client:
                resp = await client.get(url, headers={"User-Agent": "Autobots/1.0"})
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
                cid = new_id("cron")
                await self.db.execute(
                    """
                    INSERT INTO cron_jobs (id, bot_id, name, cron_expr, prompt, enabled, created_at)
                    VALUES (?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        cid,
                        ctx.bot_id,
                        str(args.get("name") or "Scheduled Task"),
                        str(args.get("cron_expr") or "0 9 * * *"),
                        str(args.get("prompt") or "Run check-in"),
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
            ssl_ctx = ssl.create_default_context(cafile=certifi.where())
            async with httpx.AsyncClient(timeout=30.0, verify=ssl_ctx) as client:
                resp = await client.post(srv.url, json=payload, headers=headers)
                resp.raise_for_status()
                return resp.text[:8000]

        raise KeyError(f"Unknown tool: {name}")
