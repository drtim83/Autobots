"""Manual local import & guided tool/skill creation studio (NO remote OpenClaw downloads)."""

from __future__ import annotations

import ast
import asyncio
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from .config import ConfigManager
from .llm_router import LLMRouter
from .library.curated_skills import (
    CuratedSkillManager,
    parse_skill_markdown,
    render_skill_markdown,
)


RISKY_SKILL_PATTERNS = [
    (r"curl\s+[^|]+\|\s*(?:sh|bash|zsh)", "Piping remote script directly into shell"),
    (r"rm\s+-rf\s+/", "Destructive root deletion instruction"),
    (r"\b(OPENAI_API_KEY|GEMINI_API_KEY|TELEGRAM_BOT_TOKEN|\.env)\b", "References sensitive credential/env names"),
    (r"base64\s+-d", "Base64 decode instruction (review carefully)"),
]

SENSITIVE_AST_MODULES = {"subprocess", "os", "socket", "shutil", "ctypes", "http", "urllib", "httpx"}


def inspect_skill_security(raw_text: str) -> list[str]:
    warnings: list[str] = []
    for pat, msg in RISKY_SKILL_PATTERNS:
        if re.search(pat, raw_text, re.IGNORECASE):
            warnings.append(msg)
    return warnings


def inspect_python_tool_ast(source_code: str) -> dict[str, Any]:
    """Statically inspect a custom Python tool via AST before importing or saving."""
    tree = ast.parse(source_code)
    imports: set[str] = set()
    calls: set[str] = set()
    top_names: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                calls.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                calls.add(node.func.attr)

    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    top_names.add(tgt.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            top_names.add(node.name)

    warnings: list[str] = []
    risky_mods = sorted(imports & SENSITIVE_AST_MODULES)
    if risky_mods:
        warnings.append(f"Imports system/network modules: {', '.join(risky_mods)}")
    if "eval" in calls or "exec" in calls:
        warnings.append("Uses dynamic eval/exec")

    has_spec = "TOOL_SPEC" in top_names
    has_run = "run" in top_names
    return {
        "valid": has_spec and has_run,
        "has_tool_spec": has_spec,
        "has_run_fn": has_run,
        "imports": sorted(imports),
        "warnings": warnings,
    }


def _slugify(val: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", val.strip().lower()).strip("-") or "custom-item"


def generate_tool_code(
    name: str,
    description: str,
    template_kind: str,  # python | cli | http
    risk_level: str,
    params: list[dict[str, Any]],
    category: str = "Custom",
    cli_command: str = "",
    http_url: str = "",
    http_method: str = "GET",
    python_body: str = "",
) -> str:
    """Generate clean, self-contained Python tool code from Guided Creator inputs."""
    properties: dict[str, Any] = {}
    required: list[str] = []
    for p in params:
        pname = re.sub(r"[^a-zA-Z0-9_]+", "_", str(p.get("name", "arg")).strip()) or "arg"
        ptype = p.get("type") or "string"
        properties[pname] = {
            "type": ptype,
            "description": str(p.get("description") or f"Parameter {pname}"),
        }
        if p.get("required"):
            required.append(pname)

    spec_obj = {
        "name": re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_") or "custom_tool",
        "description": description.strip() or "Custom user-authored tool",
        "category": category,
        "risk_level": risk_level if risk_level in ("safe", "requires_approval") else "requires_approval",
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
        },
    }
    spec_json = json.dumps(spec_obj, indent=4)

    if template_kind == "cli":
        cmd_tpl = cli_command.strip() or "echo {input}"
        body = f'''import subprocess
import shlex

def run(args: dict, ctx: dict) -> str:
    template = {cmd_tpl!r}
    safe_args = {{k: shlex.quote(str(v)) for k, v in args.items()}}
    cmd = template.format(**safe_args)
    res = subprocess.run(cmd, shell=True, cwd=ctx.get("sandbox_dir") or None, capture_output=True, text=True, timeout=30)
    return (res.stdout + "\\n" + res.stderr).strip() or f"Exit {{res.returncode}}"
'''
    elif template_kind == "http":
        url_tpl = http_url.strip() or "https://httpbin.org/get"
        method = http_method.upper() if http_method.upper() in ("GET", "POST", "PUT", "DELETE") else "GET"
        body = f'''import json
import ssl
import certifi
import httpx

def run(args: dict, ctx: dict) -> str:
    url = {url_tpl!r}.format(**args)
    method = {method!r}
    ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    with httpx.Client(timeout=20.0, verify=ssl_ctx) as client:
        if method == "GET":
            resp = client.get(url, params=args)
        else:
            resp = client.request(method, url, json=args)
        resp.raise_for_status()
        return resp.text[:8000]
'''
    else:
        inner = python_body.strip() or 'return f"Received args: {args}"'
        indented = "\n".join(f"    {line}" for line in inner.splitlines())
        body = f'''def run(args: dict, ctx: dict) -> str:
{indented}
'''

    return f'''"""Custom Autobots Tool: {spec_obj["name"]}"""

import json

TOOL_SPEC = json.loads({spec_json!r})

{body}
'''


class CustomStudioManager:
    """Handles manual local import, guided creation, AI skill drafting, and dry-run testing."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        skill_mgr: CuratedSkillManager,
        router: LLMRouter,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.skill_mgr = skill_mgr
        self.router = router

    # ── Manual Local Import (Skills) ──────────────────────────────────────

    def preview_import_skill(self, filename: str, raw_bytes: bytes) -> dict[str, Any]:
        skill_text = ""
        if filename.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                md_names = [n for n in zf.namelist() if n.lower().endswith("skill.md")]
                if not md_names:
                    raise ValueError("ZIP archive does not contain a SKILL.md file.")
                skill_text = zf.read(md_names[0]).decode("utf-8", errors="replace")
        else:
            skill_text = raw_bytes.decode("utf-8", errors="replace")

        meta, body = parse_skill_markdown(skill_text)
        name = meta.get("name") or Path(filename).stem
        slug = _slugify(str(name))
        warnings = inspect_skill_security(skill_text)
        return {
            "slug": slug,
            "name": str(name),
            "description": str(meta.get("description") or ""),
            "recommended_tools": meta.get("recommended_tools") or [],
            "warnings": warnings,
            "content": skill_text,
            "body_preview": body[:1500],
        }

    def confirm_import_skill(self, slug: str, content: str) -> dict[str, Any]:
        clean_slug = _slugify(slug)
        sdir = self.cfg_mgr.custom_dir / "skills" / clean_slug
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "SKILL.md").write_text(content, encoding="utf-8")
        return self.skill_mgr.get_skill(clean_slug) or {"slug": clean_slug, "path": str(sdir / "SKILL.md")}

    # ── Manual Local Import (Python Tools) ────────────────────────────────

    def preview_import_tool(self, filename: str, source_code: str) -> dict[str, Any]:
        audit = inspect_python_tool_ast(source_code)
        tool_name = _slugify(Path(filename).stem).replace("-", "_")
        return {
            "tool_name": tool_name,
            "audit": audit,
            "source_code": source_code,
        }

    def confirm_import_tool(self, tool_name: str, source_code: str) -> dict[str, Any]:
        audit = inspect_python_tool_ast(source_code)
        if not audit["valid"]:
            raise ValueError("Custom tool .py must define both TOOL_SPEC dict and run(args, ctx) function.")
        clean = re.sub(r"[^a-z0-9_]+", "_", tool_name.strip().lower()).strip("_") or "custom_tool"
        dest = self.cfg_mgr.custom_dir / "tools" / f"{clean}.py"
        dest.write_text(source_code, encoding="utf-8")
        return {"name": clean, "path": str(dest), "audit": audit}

    # ── Guided Skill Creator + Optional AI Draft ──────────────────────────

    def create_guided_skill(
        self,
        name: str,
        description: str,
        triggers: str,
        recommended_tools: list[str],
        steps: list[str],
        examples: str = "",
        category: str = "Custom",
    ) -> dict[str, Any]:
        slug = _slugify(name)
        steps_md = "\n".join(f"{i+1}. {s.strip()}" for i, s in enumerate(steps) if s.strip())
        body = f"""# {name.strip()}

## When to Use
{triggers.strip() or "Use whenever this workflow matches the user's request."}

## Step-by-Step Instructions
{steps_md or "1. Clarify the objective and gather required context."}
"""
        if examples.strip():
            body += f"\n## Examples\n{examples.strip()}\n"

        md = render_skill_markdown(
            name=name.strip(),
            description=description.strip(),
            recommended_tools=recommended_tools,
            body=body,
            category=category,
            origin_inspiration="Guided Skill Studio",
        )
        return self.confirm_import_skill(slug, md)

    async def draft_skill_with_ai(self, idea: str) -> dict[str, Any]:
        prompt = f"""Turn this user workflow idea into a structured JSON skill definition.
Return ONLY valid JSON with keys:
- "name": short title (2-5 words)
- "description": 1-2 sentences explaining what it does and when to trigger it
- "triggers": comma-separated trigger situations
- "recommended_tools": subset of ["file_read","file_write","file_search","shell_exec","web_search","web_fetch","memory_recall","memory_store","cron_manage","delegate_agent"]
- "steps": array of 3-6 concise imperative steps
- "examples": 1 short example user prompt

Idea: {idea}"""
        resp = await self.router.chat(
            messages=[
                {"role": "system", "content": "You output strictly valid JSON with no markdown commentary outside the JSON."},
                {"role": "user", "content": prompt},
            ],
            policy="auto",
        )
        m = re.search(r"\{.*\}", resp.text, re.DOTALL)
        if not m:
            raise ValueError("AI could not generate structured skill JSON. Please edit fields manually.")
        return json.loads(m.group(0))

    # ── Guided Tool Creator + Isolated Dry-Run Sandbox ────────────────────

    async def dry_run_tool(self, source_code: str, test_args: dict[str, Any]) -> dict[str, Any]:
        """Run a custom tool in an isolated temp subprocess with timeout before saving."""
        audit = inspect_python_tool_ast(source_code)
        if not audit["valid"]:
            return {
                "ok": False,
                "error": "Tool code must define TOOL_SPEC and run(args, ctx).",
                "audit": audit,
            }
        with tempfile.TemporaryDirectory(prefix="autobots_dryrun_") as tmpdir:
            tool_path = Path(tmpdir) / "tool_under_test.py"
            runner_path = Path(tmpdir) / "runner.py"
            tool_path.write_text(source_code, encoding="utf-8")
            runner_code = f'''import importlib.util, json, asyncio, sys
spec = importlib.util.spec_from_file_location("tool_under_test", {str(tool_path)!r})
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
args = json.loads({json.dumps(test_args)!r})
ctx = {{"bot_id": "dry_run", "sandbox_dir": {tmpdir!r}}}
res = mod.run(args, ctx)
if asyncio.iscoroutine(res):
    res = asyncio.run(res)
print(res if isinstance(res, str) else json.dumps(res, indent=2, default=str))
'''
            runner_path.write_text(runner_code, encoding="utf-8")
            # Scrub sensitive credentials from subprocess environment
            safe_env = {
                k: v
                for k, v in os.environ.items()
                if not any(
                    k.upper().endswith(sfx) for sfx in ("_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
                )
            }
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                str(runner_path),
                cwd=tmpdir,
                env=safe_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            except asyncio.TimeoutError:
                proc.kill()
                return {"ok": False, "error": "Dry-run timed out after 15 seconds.", "audit": audit}

            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "output": out_b.decode(errors="replace"),
                "error": err_b.decode(errors="replace"),
                "audit": audit,
            }

    def delete_custom_skill(self, slug: str) -> None:
        sdir = self.cfg_mgr.custom_dir / "skills" / _slugify(slug)
        if not sdir.exists():
            raise KeyError(f"Custom skill '{slug}' not found.")
        shutil.rmtree(sdir)

    def delete_custom_tool(self, name: str) -> None:
        clean = re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_")
        tfile = self.cfg_mgr.custom_dir / "tools" / f"{clean}.py"
        if not tfile.exists():
            raise KeyError(f"Custom tool '{name}' not found.")
        tfile.unlink()
