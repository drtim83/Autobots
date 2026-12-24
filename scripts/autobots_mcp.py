#!/usr/bin/env python3
"""Zero-dependency stdio MCP server exposing local llama.cpp (Qwen3-4B),
Nomic Embed Text v1.5, and Autobots VM Knowledge Base / Swarms to Antigravity.

Reads configuration dynamically from ~/.autobots/ (no hardcoded secrets or PII):
  - ~/.autobots/config.json      (default_local_model, llama_ctx_size, llama_gpu_layers)
  - ~/.autobots/relay.json       (vm_host, vm_user, ssh_key)
  - ~/.autobots/mac_bridge.token (X-Autobots-Token for local Mac bridge on :8789)
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

AUTOBOTS_HOME = Path.home() / ".autobots"
BRIDGE_URL = os.environ.get("AUTOBOTS_BROWSER_BRIDGE_URL", "http://127.0.0.1:8789").rstrip("/")
LLM_URL = os.environ.get("AUTOBOTS_LOCAL_LLM_URL", "http://127.0.0.1:8080").rstrip("/")
EMBED_URL = os.environ.get("AUTOBOTS_EMBED_URL", "http://127.0.0.1:8081").rstrip("/")
VM_API_LOCAL_URL = os.environ.get("AUTOBOTS_API_URL", "http://127.0.0.1:8787").rstrip("/")
_raw_strict_hk = os.environ.get("AUTOBOTS_SSH_STRICT_HOST_KEY", "accept-new").strip().lower()
SSH_STRICT_HOST_KEY = _raw_strict_hk if _raw_strict_hk in {"yes", "accept-new", "ask"} else "accept-new"

SUPPORTED_PROTOCOL_VERSIONS = {"2024-11-05", "2025-03-26"}
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "autobots-local", "version": "1.0.0"}

SENSITIVE_TOKENS = (".env", "token", "secret", "key", "cred", "pass")
SENSITIVE_DIRS = {".ssh", ".aws", ".oci", ".gnupg"}
SENSITIVE_AUTOBOTS_FILES = {
    ".env",
    "mac_bridge.token",
    "google_token.json",
    "google_client_secret.json",
    "ms_tokens.json",
    "ms_client_config.json",
    "relay.json",
    "autobots.db",
    "autobots.db-wal",
    "autobots.db-shm",
}
DEFAULT_FALLBACK_MODEL = "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"


def _log(msg: str) -> None:
    sys.stderr.write(f"[autobots-mcp] {msg}\n")
    sys.stderr.flush()


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _bridge_token() -> str:
    p = AUTOBOTS_HOME / "mac_bridge.token"
    if not p.is_file():
        return ""
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _resolve_default_model() -> tuple[str, int, int]:
    cfg = _load_json(AUTOBOTS_HOME / "config.json")
    model_path = str(cfg.get("default_local_model") or "").strip()
    if not model_path or not Path(model_path).expanduser().is_file():
        fallback = AUTOBOTS_HOME / "models" / DEFAULT_FALLBACK_MODEL
        if fallback.is_file():
            model_path = str(fallback)
    ctx_size = int(cfg.get("llama_ctx_size") or 8192)
    gpu_layers = int(cfg.get("llama_gpu_layers") if cfg.get("llama_gpu_layers") is not None else 99)
    return model_path, ctx_size, gpu_layers


def _relay_ssh_target() -> tuple[str, str, str]:
    relay = _load_json(AUTOBOTS_HOME / "relay.json")
    vm_host = str(relay.get("vm_host") or "").strip()
    vm_user = str(relay.get("vm_user") or "azureuser").strip()
    ssh_key = str(relay.get("ssh_key") or "").strip()
    if ssh_key:
        ssh_key = str(Path(ssh_key).expanduser())
    return vm_user, vm_host, ssh_key


def _strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>\s*", "", text or "", flags=re.DOTALL).strip()


# ── Local llama.cpp & Mac bridge helpers ─────────────────────────────────


async def _check_http_health(url: str, timeout: float = 1.5, headers: dict[str, str] | None = None) -> tuple[bool, Any]:
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            r = await client.get(url, headers=headers)
            if r.status_code == 200:
                try:
                    return True, r.json()
                except Exception:
                    return True, r.text
            return False, f"HTTP {r.status_code}"
    except Exception as exc:
        return False, type(exc).__name__


async def _bridge_request(method: str, path: str, json_body: dict[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
    tok = _bridge_token()
    if not tok:
        raise RuntimeError("Missing ~/.autobots/mac_bridge.token — cannot authenticate to Mac bridge.")
    headers = {"X-Autobots-Token": tok}
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        r = await client.request(method, f"{BRIDGE_URL}{path}", headers=headers, json=json_body)
        if r.status_code != 200:
            raise RuntimeError(f"Mac bridge {path} returned HTTP {r.status_code}: {r.text[:300]}")
        return r.json()


async def _ensure_llm_running(auto_start: bool = True) -> dict[str, Any]:
    ok, _ = await _check_http_health(f"{LLM_URL}/health", timeout=1.5)
    if ok:
        return {"ok": True, "started_now": False}
    if not auto_start:
        raise RuntimeError("Local llama-server (:8080) is not running and auto_start=false.")
    model_path, ctx_size, gpu_layers = _resolve_default_model()
    if not model_path:
        raise RuntimeError("No default GGUF model found in ~/.autobots/config.json or ~/.autobots/models/.")
    res = await _bridge_request(
        "POST",
        "/llama/start",
        {"model_path": model_path, "ctx_size": ctx_size, "gpu_layers": gpu_layers},
        timeout=75.0,
    )
    if not res.get("healthy"):
        raise RuntimeError(f"Mac bridge attempted to start {model_path}, but :8080 did not become healthy: {res}")
    return {"ok": True, "started_now": True, "model": res.get("active_model_name") or Path(model_path).name}


async def _stop_llm() -> dict[str, Any]:
    return await _bridge_request("POST", "/llama/stop", {}, timeout=20.0)


async def _local_chat(
    prompt: str,
    system_prompt: str = "",
    max_tokens: int = 1024,
    temperature: float = 0.3,
    auto_start: bool = True,
    stop_after: bool = False,
) -> dict[str, Any]:
    t0 = time.monotonic()
    start_info = await _ensure_llm_running(auto_start=auto_start)
    started_now = bool(start_info.get("started_now"))
    try:
        messages: list[dict[str, str]] = []
        if system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt.strip()})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "messages": messages,
            "max_tokens": max(1, min(int(max_tokens or 1024), 4096)),
            "temperature": max(0.0, min(float(temperature if temperature is not None else 0.3), 2.0)),
            "stream": False,
        }
        async with httpx.AsyncClient(timeout=180.0, trust_env=False) as client:
            r = await client.post(f"{LLM_URL}/v1/chat/completions", json=payload)
            if r.status_code != 200:
                raise RuntimeError(f"llama-server returned HTTP {r.status_code}: {r.text[:300]}")
            data = r.json()
        raw = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        text = _strip_think(raw)
        usage = data.get("usage") or {}
        elapsed = round(time.monotonic() - t0, 2)
        return {
            "text": text,
            "model": data.get("model") or start_info.get("model") or "local-llama",
            "usage": usage,
            "elapsed_s": elapsed,
            "started_now": started_now,
        }
    finally:
        if stop_after:
            try:
                await _stop_llm()
            except Exception as exc:
                _log(f"stop_after failed: {exc}")


# ── SSH / VM helpers ─────────────────────────────────────────────────────


async def _run_ssh_python(script: str, stdin_payload: dict[str, Any] | None = None, timeout: float = 60.0) -> str:
    vm_user, vm_host, ssh_key = _relay_ssh_target()
    if not vm_host:
        raise RuntimeError("Missing vm_host in ~/.autobots/relay.json — cannot reach Autobots VM.")
    cmd = ["ssh"]
    if ssh_key and Path(ssh_key).is_file():
        cmd.extend(["-i", ssh_key])
    cmd.extend([
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", f"StrictHostKeyChecking={SSH_STRICT_HOST_KEY}",
        f"{vm_user}@{vm_host}",
        "/home/azureuser/.autobots/.venv/bin/python -c "
        + "\"import base64;exec(base64.b64decode('"
        + base64.b64encode(script.encode("utf-8")).decode("ascii")
        + "'))\"",
    ])
    raw_in = json.dumps(stdin_payload or {}).encode("utf-8")
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(input=raw_in), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"SSH command to {vm_host} timed out after {timeout}s.")
    out = out_b.decode("utf-8", errors="replace").strip()
    err = err_b.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0:
        raise RuntimeError(f"SSH error (exit {proc.returncode}): {err or out}")
    return out


async def _vm_api(method: str, path: str, json_body: dict[str, Any] | None = None, timeout: float = 25.0) -> Any:
    """Call Autobots API on VM (:8787): try local tunnel first (1.5s connect), else SSH."""
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=1.5),
            trust_env=False,
        ) as client:
            r = await client.request(method, f"{VM_API_LOCAL_URL}{path}", json=json_body)
            if r.status_code < 400:
                return r.json()
            raise RuntimeError(f"Autobots API {path} returned HTTP {r.status_code}: {r.text[:300]}")
    except (httpx.ConnectError, httpx.ConnectTimeout):
        pass

    script = (
        "import json, sys, urllib.request, urllib.error\n"
        "p = json.loads(sys.stdin.read())\n"
        "url = 'http://127.0.0.1:8787' + p['path']\n"
        "data = json.dumps(p['body']).encode('utf-8') if p.get('body') is not None else None\n"
        "headers = {'Content-Type': 'application/json'} if data is not None else {}\n"
        "req = urllib.request.Request(url, data=data, headers=headers, method=p['method'])\n"
        "try:\n"
        "    with urllib.request.urlopen(req, timeout=20) as resp:\n"
        "        sys.stdout.write(resp.read().decode('utf-8'))\n"
        "except urllib.error.HTTPError as e:\n"
        "    sys.stderr.write(f'HTTP {e.code}: ' + e.read().decode('utf-8', 'replace')[:400])\n"
        "    sys.exit(1)\n"
    )
    out = await _run_ssh_python(
        script,
        {"method": method.upper(), "path": path, "body": json_body},
        timeout=max(timeout, 25.0),
    )
    return json.loads(out) if out else {}


async def _vm_local_kb(action: str, query: str = "", top_k: int = 5, timeout: float = 45.0) -> str:
    script = (
        "import asyncio, json, sys\n"
        "sys.path.insert(0, '/home/azureuser/autobots-app/backend')\n"
        "sys.path.insert(0, '/home/azureuser/.autobots/custom/tools')\n"
        "import local_kb\n"
        "p = json.loads(sys.stdin.read())\n"
        "res = asyncio.run(local_kb.run({'action': p['action'], 'query': p['query'], 'top_k': p['top_k']}, {}))\n"
        "sys.stdout.write(str(res))\n"
    )
    return await _run_ssh_python(
        script,
        {"action": action, "query": query, "top_k": top_k},
        timeout=timeout,
    )


# ── Tool implementations ─────────────────────────────────────────────────


def _ocr_pdf_file(path: Path, max_pages: int = 30, dpi: int = 180) -> str:
    """Fallback OCR for scanned PDFs using Ghostscript + Tesseract if available."""
    gs = shutil.which("gs")
    tess = shutil.which("tesseract")
    if not gs or not tess:
        return ""
    cap = max(1, min(int(max_pages), 50))
    parts: list[str] = []
    try:
        with tempfile.TemporaryDirectory(prefix="autobots_mcp_ocr_") as tmp:
            out_pat = str(Path(tmp) / "p%03d.png")
            subprocess.run(
                [
                    gs,
                    "-q",
                    "-dNOPAUSE",
                    "-dBATCH",
                    "-dFirstPage=1",
                    f"-dLastPage={cap}",
                    "-sDEVICE=pnggray",
                    f"-r{dpi}",
                    f"-sOutputFile={out_pat}",
                    str(path),
                ],
                capture_output=True,
                timeout=90,
                check=False,
            )
            for img in sorted(Path(tmp).glob("p*.png")):
                try:
                    res = subprocess.run(
                        [tess, str(img), "stdout", "-l", "eng", "--psm", "3"],
                        capture_output=True,
                        text=True,
                        timeout=30,
                        check=False,
                    )
                    txt = (res.stdout or "").strip()
                    if txt:
                        parts.append(txt)
                except Exception:
                    continue
    except Exception:
        return ""
    return "\n\n".join(parts).strip()


def _extract_local_file(path_str: str, max_chars: int = 60000) -> tuple[str, str]:
    target = Path(path_str).expanduser().resolve()
    name_low = target.name.lower()
    parts_low = {p.lower() for p in target.parts}
    if parts_low & SENSITIVE_DIRS:
        raise PermissionError(f"Blocked access to sensitive directory in path '{target}'.")
    if name_low in SENSITIVE_AUTOBOTS_FILES:
        try:
            home_res = AUTOBOTS_HOME.expanduser().resolve()
            if home_res in target.parents or target == home_res:
                raise PermissionError(f"Blocked sensitive Autobots file '{target.name}'.")
        except PermissionError:
            raise
        except OSError:
            pass
    if any(tok in name_low for tok in SENSITIVE_TOKENS):
        raise PermissionError(f"Blocked sensitive filename '{target.name}'.")
    if not target.is_file():
        raise FileNotFoundError(f"File not found: {target}")
    if target.stat().st_size > 30 * 1024 * 1024:
        raise ValueError("File exceeds 30 MB limit.")

    if target.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(target))
        parts: list[str] = []
        for pg in reader.pages:
            try:
                parts.append(pg.extract_text() or "")
            except Exception:
                continue
        text = "\n\n".join(parts).strip()
        if len(text) < 40 and len(reader.pages) > 0:
            ocr_text = _ocr_pdf_file(target, max_pages=min(len(reader.pages), 30), dpi=180)
            if ocr_text:
                text = ocr_text
    else:
        text = target.read_text(encoding="utf-8", errors="replace").strip()
    return target.name, text[:max_chars]


def _chunk_text(text: str, chunk_size: int = 10000, overlap: int = 400) -> list[str]:
    if len(text) <= chunk_size:
        return [text]
    chunks: list[str] = []
    pos = 0
    total = len(text)
    while pos < total and len(chunks) < 8:
        end = min(total, pos + chunk_size)
        if end < total:
            sp = text.rfind("\n\n", pos + chunk_size // 2, end)
            if sp == -1:
                sp = text.rfind("\n", pos + chunk_size // 2, end)
            if sp != -1:
                end = sp
        part = text[pos:end].strip()
        if part:
            chunks.append(part)
        if end >= total:
            break
        pos = max(pos + 1, end - overlap)
    return chunks


async def _tool_local_llm_chat(args: dict[str, Any]) -> str:
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("Missing required parameter 'prompt'.")
    res = await _local_chat(
        prompt=prompt,
        system_prompt=str(args.get("system_prompt") or ""),
        max_tokens=int(args.get("max_tokens") or 1024),
        temperature=float(args.get("temperature") if args.get("temperature") is not None else 0.3),
        auto_start=bool(args.get("auto_start", True)),
        stop_after=bool(args.get("stop_after", False)),
    )
    usage = res.get("usage") or {}
    meta = (
        f"[local:{res['model']} | {res['elapsed_s']}s | "
        f"in={usage.get('prompt_tokens', '?')} out={usage.get('completion_tokens', '?')} tok"
        f"{' | auto-started' if res.get('started_now') else ''}"
        f"{' | stopped' if args.get('stop_after') else ''}]"
    )
    return f"{res['text']}\n\n{meta}"


async def _tool_local_llm_summarize_file(args: dict[str, Any]) -> str:
    file_path = str(args.get("path") or "").strip()
    if not file_path:
        raise ValueError("Missing required parameter 'path'.")
    instruction = str(args.get("instruction") or "Provide a concise, structured summary with key findings and action items.").strip()
    stop_after = bool(args.get("stop_after", False))

    fname, text = _extract_local_file(file_path, max_chars=60000)
    if not text:
        return f"No extractable text found in `{fname}`."

    chunks = _chunk_text(text, chunk_size=10000, overlap=400)
    t0 = time.monotonic()
    await _ensure_llm_running(auto_start=True)
    try:
        if len(chunks) == 1:
            res = await _local_chat(
                prompt=f"File: {fname}\nTask: {instruction}\n\n---\n{chunks[0]}",
                system_prompt="You are a concise, accurate analyst. Base your answer strictly on the provided text.",
                max_tokens=1024,
                temperature=0.2,
                auto_start=False,
                stop_after=False,
            )
            final = res["text"]
        else:
            partials: list[str] = []
            for idx, ch in enumerate(chunks, 1):
                r = await _local_chat(
                    prompt=f"File: {fname} (part {idx}/{len(chunks)})\nExtract key points relevant to: {instruction}\n\n---\n{ch}",
                    system_prompt="Extract concise bullet points strictly from this excerpt. No fluff.",
                    max_tokens=512,
                    temperature=0.2,
                    auto_start=False,
                    stop_after=False,
                )
                partials.append(f"### Part {idx}\n{r['text']}")
            merged = "\n\n".join(partials)
            res = await _local_chat(
                prompt=f"File: {fname}\nTask: {instruction}\nCombine these section notes into one clean final answer:\n\n{merged[:14000]}",
                system_prompt="Synthesize strictly from the notes below. Keep it concise and structured.",
                max_tokens=1200,
                temperature=0.2,
                auto_start=False,
                stop_after=False,
            )
            final = res["text"]
        elapsed = round(time.monotonic() - t0, 2)
        return f"**{fname}** ({len(text)} chars, {len(chunks)} chunk(s), {elapsed}s on local Qwen3-4B)\n\n{final}"
    finally:
        if stop_after:
            try:
                await _stop_llm()
            except Exception as exc:
                _log(f"stop_after failed: {exc}")


async def _tool_local_llm_control(args: dict[str, Any]) -> str:
    action = str(args.get("action") or "status").strip().lower()
    if action == "status":
        bridge_ok, bridge_info = await _check_http_health(f"{BRIDGE_URL}/health", timeout=1.5)
        # /health on bridge returns 401 when alive without auth — check with auth header if token exists
        tok = _bridge_token()
        if not bridge_ok and tok:
            bridge_ok, bridge_info = await _check_http_health(
                f"{BRIDGE_URL}/health", timeout=1.5, headers={"X-Autobots-Token": tok}
            )
        llm_ok, llm_info = await _check_http_health(f"{LLM_URL}/health", timeout=1.5)
        emb_ok, emb_info = await _check_http_health(f"{EMBED_URL}/health", timeout=1.5)
        model_path, ctx_size, gpu_layers = _resolve_default_model()
        return json.dumps(
            {
                "bridge_8789": {"online": bridge_ok, "detail": bridge_info},
                "llama_chat_8080": {"online": llm_ok, "detail": llm_info},
                "nomic_embed_8081": {"online": emb_ok, "detail": emb_info},
                "default_model": Path(model_path).name if model_path else "",
                "ctx_size": ctx_size,
                "gpu_layers": gpu_layers,
            },
            indent=2,
        )
    if action == "start":
        res = await _ensure_llm_running(auto_start=True)
        return json.dumps(res, indent=2)
    if action == "stop":
        res = await _stop_llm()
        return json.dumps(res, indent=2)
    if action == "models":
        res = await _bridge_request("GET", "/llama/models", timeout=15.0)
        return json.dumps(res, indent=2)
    raise ValueError(f"Unknown action '{action}'. Use: status, start, stop, models.")


async def _tool_kb_search(args: dict[str, Any]) -> str:
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("Missing required parameter 'query'.")
    top_k = max(1, min(int(args.get("top_k") or 5), 10))
    synthesize = bool(args.get("synthesize", False))
    stop_after = bool(args.get("stop_after", False))

    hits = await _vm_local_kb("search", query=query, top_k=top_k, timeout=45.0)
    if not synthesize:
        return hits
    res = await _local_chat(
        prompt=f"Question: {query}\n\nRetrieved chunks:\n{hits[:12000]}",
        system_prompt=(
            "Answer strictly from the retrieved chunks with inline `[filename, chunk #]` citations. "
            "If the chunks do not contain the answer, say so clearly."
        ),
        max_tokens=1024,
        temperature=0.2,
        auto_start=True,
        stop_after=stop_after,
    )
    return f"{res['text']}\n\n[synthesized locally in {res['elapsed_s']}s | {res['model']}]"


async def _tool_kb_manage(args: dict[str, Any]) -> str:
    action = str(args.get("action") or "list").strip().lower()
    query = str(args.get("query") or "").strip()
    if action in ("list", "delete"):
        if action == "delete" and not query:
            raise ValueError("Missing 'query' (filename) for delete.")
        return await _vm_local_kb(action, query=query, timeout=45.0)
    if action in ("index", "reindex"):
        target = query or "downloads"
        data = await _vm_api("POST", "/api/swarm/local", {"kind": "kb", "arg": f"{action} {target}"}, timeout=25.0)
        run = data.get("run") or data
        return json.dumps(
            {
                "ok": True,
                "swarm_run_id": run.get("id"),
                "status": run.get("status"),
                "note": f"Started KB {action} ({target}). Poll progress with autobots_swarm_status(run_id='{run.get('id')}').",
            },
            indent=2,
        )
    raise ValueError(f"Unknown kb_manage action '{action}'. Use: list, index, reindex, delete.")


async def _tool_autobots_run_swarm(args: dict[str, Any]) -> str:
    kind = str(args.get("kind") or "").strip().lower()
    arg = str(args.get("arg") or "").strip()
    wait = bool(args.get("wait", False))
    if kind == "job_hunt":
        data = await _vm_api("POST", "/api/swarm/job-hunt", {"goal": arg or "job hunt"}, timeout=25.0)
    elif kind in ("briefing", "ops", "prep", "watch", "review", "kb"):
        data = await _vm_api("POST", "/api/swarm/local", {"kind": kind, "arg": arg}, timeout=25.0)
    else:
        raise ValueError(f"Invalid swarm kind '{kind}'. Use: briefing, ops, prep, watch, review, kb, job_hunt.")
    run = data.get("run") or data
    run_id = str(run.get("id") or "")
    if not wait or not run_id:
        return json.dumps({"ok": True, "swarm_run_id": run_id, "status": run.get("status"), "kind": kind, "arg": arg}, indent=2)

    deadline = time.monotonic() + 180.0
    last = run
    while time.monotonic() < deadline:
        await asyncio.sleep(3.0)
        last = await _vm_api("GET", f"/api/swarm/{run_id}", timeout=20.0)
        status = str(last.get("status") or "")
        if status in ("completed", "failed", "stopped", "cancelled", "error"):
            return json.dumps(
                {
                    "swarm_run_id": run_id,
                    "status": status,
                    "final_summary": last.get("final_summary") or "",
                },
                indent=2,
            )
    return json.dumps(
        {
            "swarm_run_id": run_id,
            "status": last.get("status") or "running",
            "note": "Still running after 180s. Poll later with autobots_swarm_status.",
        },
        indent=2,
    )


async def _tool_autobots_swarm_status(args: dict[str, Any]) -> str:
    run_id = str(args.get("run_id") or "").strip()
    if run_id:
        run = await _vm_api("GET", f"/api/swarm/{run_id}", timeout=20.0)
        return json.dumps(
            {
                "id": run.get("id"),
                "goal": run.get("goal"),
                "status": run.get("status"),
                "final_summary": run.get("final_summary") or "",
                "created_at": run.get("created_at"),
                "completed_at": run.get("completed_at"),
            },
            indent=2,
        )
    data = await _vm_api("GET", "/api/swarm", timeout=20.0)
    runs = (data.get("runs") or [])[:10]
    compact = [
        {
            "id": r.get("id"),
            "status": r.get("status"),
            "goal": str(r.get("goal") or "")[:80],
            "created_at": r.get("created_at"),
        }
        for r in runs
    ]
    return json.dumps({"runs": compact}, indent=2)


# ── Tool registry ────────────────────────────────────────────────────────

TOOLS: list[dict[str, Any]] = [
    {
        "name": "local_llm_chat",
        "description": "Run a prompt on the local MacBook Qwen3-4B (llama.cpp :8080) at zero cloud cost. Auto-starts via Mac bridge if stopped.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "User prompt to run locally."},
                "system_prompt": {"type": "string", "description": "Optional system instruction."},
                "max_tokens": {"type": "integer", "description": "Max output tokens (default 1024)."},
                "temperature": {"type": "number", "description": "Sampling temperature (default 0.3)."},
                "auto_start": {"type": "boolean", "description": "Auto-start llama-server if offline (default true)."},
                "stop_after": {"type": "boolean", "description": "Stop llama-server afterward to free RAM (default false)."},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "local_llm_summarize_file",
        "description": "Summarize or extract info from a local PDF/text/log/markdown file (up to 60k chars) using local Qwen3-4B map-reduce.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute or ~ path to the local file."},
                "instruction": {"type": "string", "description": "Optional focus/extraction prompt."},
                "stop_after": {"type": "boolean", "description": "Stop llama-server afterward to free RAM (default false)."},
            },
            "required": ["path"],
        },
    },
    {
        "name": "local_llm_control",
        "description": "Check status, list models, start, or stop local llama-server (:8080) via Mac bridge without stopping Nomic embedder (:8081).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "start", "stop", "models"]},
            },
            "required": ["action"],
        },
    },
    {
        "name": "kb_search",
        "description": "Hybrid semantic (Nomic v1.5) + FTS5 search over the Autobots Knowledge Base on the VM (indexed PDFs/docs).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Question or search terms."},
                "top_k": {"type": "integer", "description": "Max chunks to return (default 5, max 10)."},
                "synthesize": {"type": "boolean", "description": "If true, synthesize a cited answer using local Qwen3-4B (default false)."},
                "stop_after": {"type": "boolean", "description": "If synthesize=true, stop llama-server afterward (default false)."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "kb_manage",
        "description": "List, delete, index, or reindex documents in the Autobots Knowledge Base (e.g. query='downloads' or filename).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "index", "reindex", "delete"]},
                "query": {"type": "string", "description": "Target for index/reindex/delete (e.g. 'downloads', filename, 'all')."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "autobots_run_swarm",
        "description": "Launch a 100% local-LLM Autobots Swarm on the VM (briefing, ops, prep, watch, review, kb, job_hunt).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["briefing", "ops", "prep", "watch", "review", "kb", "job_hunt"]},
                "arg": {"type": "string", "description": "Optional argument (company, URL, filename, kb command, etc.)."},
                "wait": {"type": "boolean", "description": "Wait up to 180s for completion (default false)."},
            },
            "required": ["kind"],
        },
    },
    {
        "name": "autobots_swarm_status",
        "description": "Get status and summary of a specific Autobots Swarm run, or list the 10 most recent runs if run_id is omitted.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "Optional swarm run ID (e.g. swarm_abc123)."},
            },
        },
    },
]

TOOL_HANDLERS = {
    "local_llm_chat": _tool_local_llm_chat,
    "local_llm_summarize_file": _tool_local_llm_summarize_file,
    "local_llm_control": _tool_local_llm_control,
    "kb_search": _tool_kb_search,
    "kb_manage": _tool_kb_manage,
    "autobots_run_swarm": _tool_autobots_run_swarm,
    "autobots_swarm_status": _tool_autobots_swarm_status,
}


# ── JSON-RPC 2.0 stdio transport ─────────────────────────────────────────


def _send(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


async def _handle_request(req: dict[str, Any]) -> None:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    # Notifications have no id and expect no response.
    if req_id is None:
        return

    if method == "initialize":
        client_ver = str(params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION)
        proto = client_ver if client_ver in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
        _send({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        })
        return

    if method == "ping":
        _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        return

    if method == "tools/list":
        _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        return

    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        handler = TOOL_HANDLERS.get(name)
        if handler is None:
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {name}"},
            })
            return
        try:
            text = await handler(arguments)
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": text}],
                    "isError": False,
                },
            })
        except Exception as exc:
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            })
        return

    _send({
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    })


async def main() -> None:
    loop = asyncio.get_running_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError as exc:
            _send({
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            })
            continue
        if isinstance(msg, dict):
            await _handle_request(msg)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
