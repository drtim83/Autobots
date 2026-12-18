"""Pre-installation prerequisite checks, curated GGUF downloader, and connection testers."""

from __future__ import annotations

import asyncio
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import psutil

from .config import ConfigManager, get_ssl_context
from .llama_manager import LlamaManager
from .ws_hub import WSHub


CURATED_GGUF_CATALOG: list[dict[str, Any]] = [
    {
        "id": "qwen2.5-3b-instruct-q4_k_m",
        "name": "Qwen 2.5 3B Instruct (Q4_K_M)",
        "filename": "qwen2.5-3b-instruct-q4_k_m.gguf",
        "size_gb": 2.0,
        "ram_required_gb": 4.0,
        "recommended_for_8gb": True,
        "kind": "chat",
        "description": "Fast, capable 3B tool-calling & reasoning model ideal for 8 GB Apple Silicon Macs.",
        "url": "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
    },
    {
        "id": "qwen2.5-1.5b-instruct-q4_k_m",
        "name": "Qwen 2.5 1.5B Instruct (Q4_K_M)",
        "filename": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "size_gb": 1.1,
        "ram_required_gb": 2.5,
        "recommended_for_8gb": True,
        "kind": "chat",
        "description": "Ultra-lightweight model for instant $0 heartbeats and low-RAM background checks.",
        "url": "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
    },
    {
        "id": "llama-3.2-3b-instruct-q4_k_m",
        "name": "Llama 3.2 3B Instruct (Q4_K_M)",
        "filename": "Llama-3.2-3B-Instruct-Q4_K_M.gguf",
        "size_gb": 2.0,
        "ram_required_gb": 4.0,
        "recommended_for_8gb": True,
        "kind": "chat",
        "description": "Balanced Meta Llama 3B model for general chat and summarization.",
        "url": "https://huggingface.co/bartowski/Llama-3.2-3B-Instruct-GGUF/resolve/main/Llama-3.2-3B-Instruct-Q4_K_M.gguf",
    },
    {
        "id": "nomic-embed-text-v1.5-q4_k_m",
        "name": "Nomic Embed Text v1.5 (Q4_K_M)",
        "filename": "nomic-embed-text-v1.5.Q4_K_M.gguf",
        "size_gb": 0.08,
        "ram_required_gb": 0.5,
        "recommended_for_8gb": True,
        "kind": "embedding",
        "description": "Tiny local embedding model (~84 MB) for semantic memory recall alongside FTS5.",
        "url": "https://huggingface.co/nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/main/nomic-embed-text-v1.5.Q4_K_M.gguf",
    },
]


class PrerequisiteManager:
    """Checks environment prerequisites, downloads GGUFs, and tests cloud keys."""

    def __init__(self, cfg_mgr: ConfigManager, llama_mgr: LlamaManager, ws_hub: WSHub) -> None:
        self.cfg_mgr = cfg_mgr
        self.llama_mgr = llama_mgr
        self.ws_hub = ws_hub
        self._download_tasks: dict[str, asyncio.Task[Any]] = {}
        self._download_status: dict[str, dict[str, Any]] = {}

    def _find_brew(self) -> str:
        for c in (shutil.which("brew"), "/opt/homebrew/bin/brew", "/usr/local/bin/brew"):
            if c and Path(c).is_file():
                return c
        return ""

    def _find_uv(self) -> str:
        for c in (
            shutil.which("uv"),
            "/opt/homebrew/bin/uv",
            str(Path.home() / ".local" / "bin" / "uv"),
        ):
            if c and Path(c).is_file():
                return c
        return ""

    def _get_chip_name(self) -> str:
        if sys.platform == "darwin":
            try:
                out = subprocess.check_output(
                    ["sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=2
                ).strip()
                if out:
                    return out
            except Exception:
                pass
        return platform.processor() or platform.machine()

    async def _fetch_mac_relay_info(self) -> dict[str, Any]:
        tok_path = self.cfg_mgr.home / "mac_bridge.token"
        if not tok_path.is_file():
            return {"online": False, "llama_healthy": False, "llama_model": "", "models": []}
        try:
            token = tok_path.read_text(encoding="utf-8").strip()
        except OSError:
            return {"online": False, "llama_healthy": False, "llama_model": "", "models": []}
        if not token:
            return {"online": False, "llama_healthy": False, "llama_model": "", "models": []}
        headers = {"X-Autobots-Token": token}
        try:
            async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
                hr = await client.get("http://127.0.0.1:8789/mac/health", headers=headers)
                if hr.status_code != 200:
                    return {"online": False, "llama_healthy": False, "llama_model": "", "models": []}
                hd = hr.json()
                models: list[dict[str, Any]] = []
                try:
                    mr = await client.get("http://127.0.0.1:8789/llama/models", headers=headers)
                    if mr.status_code == 200:
                        models = list(mr.json().get("models") or [])
                except Exception:
                    models = []
                return {
                    "online": True,
                    "llama_healthy": bool(hd.get("llama_healthy")),
                    "llama_model": str(hd.get("llama_model") or ""),
                    "models": models,
                    "mac": {
                        "online": True,
                        "chip": str(hd.get("chip") or "Apple Silicon"),
                        "ram_total_gb": hd.get("ram_total_gb", 0),
                        "ram_available_gb": hd.get("ram_available_gb", 0),
                        "ram_used_pct": hd.get("ram_used_pct", 0),
                        "disk_summary": str(hd.get("disk_summary") or ""),
                        "battery_short": str(hd.get("battery_short") or ""),
                        "llama_healthy": bool(hd.get("llama_healthy")),
                        "llama_ram_mb": hd.get("llama_ram_mb", 0),
                        "embed_healthy": bool(hd.get("embed_healthy")),
                        "embed_model": str(hd.get("embed_model") or ""),
                        "embed_ram_mb": hd.get("embed_ram_mb", 0),
                    },
                }
        except Exception:
            return {"online": False, "llama_healthy": False, "llama_model": "", "models": []}

    async def check_all(self) -> dict[str, Any]:
        vm = psutil.virtual_memory()
        ram_gb = round(vm.total / (1024**3), 1)
        brew_path = self._find_brew()
        uv_path = self._find_uv()
        llama_bin = self.llama_mgr.find_binary()
        llama_healthy = await self.llama_mgr.is_healthy()
        models = self.llama_mgr.list_local_models()
        chat_models = [m for m in models if not m.get("is_embedding")]
        from_relay = False
        relay: dict[str, Any] = {"online": False, "llama_healthy": False, "llama_model": "", "models": []}
        if not llama_bin or not chat_models or not brew_path:
            relay = await self._fetch_mac_relay_info()
            if relay.get("models"):
                seen_names = {str(m.get("name") or "").lower() for m in models}
                for rm in relay["models"]:
                    rname = str(rm.get("name") or "").lower()
                    if rname and rname not in seen_names:
                        models.append(rm)
                        seen_names.add(rname)
                        if not rm.get("is_embedding"):
                            from_relay = True
                chat_models = [m for m in models if not m.get("is_embedding")]

        gemini_key = self.cfg_mgr.get_secret("GEMINI_API_KEY")
        tg_token = self.cfg_mgr.get_secret("TELEGRAM_BOT_TOKEN")
        allow_ids = self.cfg_mgr.config.telegram_allowed_user_ids

        relay_online = bool(relay.get("online"))
        llama_ok = bool(llama_bin) or relay_online
        if llama_bin:
            llama_detail = f"{llama_bin} ({'running' if llama_healthy else 'stopped'})"
        elif relay_online:
            status_word = "ONLINE" if (llama_healthy or relay.get("llama_healthy")) else "stopped"
            llama_detail = f"MacBook Relay ({status_word} · {relay.get('llama_model') or 'llama-server'})"
        else:
            llama_detail = "Not found. Click Install via Homebrew or set binary path."

        if from_relay and chat_models:
            names = ", ".join(str(m.get("name") or "") for m in chat_models[:3])
            models_detail = f"{len(chat_models)} MacBook Relay chat model(s) detected: {names}"
        elif models:
            models_detail = f"{len(chat_models)} chat model(s), {len(models) - len(chat_models)} embedding model(s) detected"
        else:
            models_detail = "No local .gguf chat models found yet. Download one from the curated catalog."

        if sys.platform.startswith("linux") and relay_online:
            recommendation = (
                "Cloud VM Controller + MacBook Apple Silicon Relay ONLINE — local GGUFs run on Mac GPU at $0."
            )
        elif ram_gb <= 10:
            recommendation = (
                "8 GB Apple Silicon detected: keep local GGUFs <= 3B-4B Q4_K_M (~2-3 GB) and offload heavy tasks to Gemini."
            )
        else:
            recommendation = (
                "16 GB+ memory detected: can comfortably run 7B-8B Q4_K_M models alongside Gemini."
            )

        checks = [
            {
                "id": "homebrew",
                "name": "Homebrew Package Manager",
                "ok": bool(brew_path) or relay_online,
                "required": False,
                "detail": (
                    brew_path
                    or ("Managed on MacBook Relay (not required on Cloud VM)" if relay_online else "Not found (optional, used to install llama.cpp cleanly)")
                ),
                "install_hint": '/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"',
            },
            {
                "id": "python_uv",
                "name": "Python 3.11+ & uv",
                "ok": bool(uv_path) and sys.version_info >= (3, 11),
                "required": True,
                "detail": f"Python {platform.python_version()} | uv: {uv_path or 'not in PATH'}",
                "install_hint": "brew install uv",
            },
            {
                "id": "llama_cpp",
                "name": "llama.cpp (llama-server)",
                "ok": llama_ok,
                "required": False,
                "detail": llama_detail,
                "install_hint": "brew install llama.cpp",
            },
            {
                "id": "local_models",
                "name": "Local GGUF Models",
                "ok": len(chat_models) > 0,
                "required": False,
                "detail": models_detail,
                "install_hint": "Download Qwen 2.5 3B Q4_K_M (~2.0 GB) below",
            },
            {
                "id": "gemini_api",
                "name": "Google Gemini API Key",
                "ok": bool(gemini_key),
                "required": False,
                "detail": (
                    f"Configured ({self.cfg_mgr.mask_value(gemini_key)})"
                    if gemini_key
                    else "Not configured yet (get a free/paid key at aistudio.google.com)"
                ),
                "install_hint": "Paste GEMINI_API_KEY in Setup or Settings",
            },
            {
                "id": "telegram",
                "name": "Telegram Bot & Owner Allowlist",
                "ok": bool(tg_token) and len(allow_ids) > 0,
                "required": False,
                "detail": (
                    f"Token configured ({self.cfg_mgr.mask_value(tg_token)}), {len(allow_ids)} allowed user ID(s)"
                    if tg_token
                    else "Create a bot via @BotFather and enter your Telegram User ID"
                ),
                "install_hint": "Configure token & user ID in Setup or Settings",
            },
        ]

        ready_llm = len(chat_models) > 0 or bool(gemini_key)
        return {
            "system": {
                "os": platform.platform(),
                "chip": self._get_chip_name(),
                "ram_total_gb": ram_gb,
                "ram_available_gb": round(vm.available / (1024**3), 2),
                "recommendation": recommendation,
                "mac": relay.get("mac") or {"online": False},
            },
            "checks": checks,
            "ready_for_chat": ready_llm,
            "models": models,
            "catalog": self.get_catalog(),
            "downloads": self._download_status,
        }

    def get_catalog(self) -> list[dict[str, Any]]:
        existing = {m["name"].lower(): m["path"] for m in self.llama_mgr.list_local_models()}
        out = []
        for entry in CURATED_GGUF_CATALOG:
            item = dict(entry)
            fn_lower = entry["filename"].lower()
            item["installed"] = fn_lower in existing
            item["installed_path"] = existing.get(fn_lower, "")
            out.append(item)
        return out

    async def install_llama_cpp(self) -> dict[str, Any]:
        brew = self._find_brew()
        if not brew:
            return {"ok": False, "error": "Homebrew not found on this Mac."}
        proc = await asyncio.create_subprocess_exec(
            brew,
            "install",
            "llama.cpp",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        lines: list[str] = []
        assert proc.stdout is not None
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            line = raw.decode(errors="ignore").rstrip()
            lines.append(line)
            await self.ws_hub.broadcast("prereq_log", {"step": "llama_cpp", "line": line})
        rc = await proc.wait()
        return {
            "ok": rc == 0,
            "returncode": rc,
            "binary_path": self.llama_mgr.find_binary(),
            "output": "\n".join(lines[-40:]),
        }

    def start_model_download(self, catalog_id: str) -> dict[str, Any]:
        entry = next((e for e in CURATED_GGUF_CATALOG if e["id"] == catalog_id), None)
        if not entry:
            raise KeyError(f"Unknown catalog model id: {catalog_id}")
        if catalog_id in self._download_tasks and not self._download_tasks[catalog_id].done():
            return {"status": "already_running", "id": catalog_id}

        self._download_status[catalog_id] = {
            "id": catalog_id,
            "filename": entry["filename"],
            "status": "starting",
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "percent": 0.0,
            "error": "",
        }
        task = asyncio.create_task(self._download_worker(entry))
        self._download_tasks[catalog_id] = task
        return {"status": "started", "id": catalog_id}

    def cancel_model_download(self, catalog_id: str) -> dict[str, Any]:
        task = self._download_tasks.get(catalog_id)
        if task and not task.done():
            task.cancel()
            return {"status": "cancelling", "id": catalog_id}
        return {"status": "not_running", "id": catalog_id}

    @staticmethod
    def parse_hf_input(raw: str) -> dict[str, str]:
        """Parse a Hugging Face repo ID, repo URL, or direct .gguf file URL."""
        s = raw.strip()
        if not s:
            raise ValueError("Enter a Hugging Face repo ID (e.g. Qwen/Qwen2.5-3B-Instruct-GGUF) or URL.")

        if s.startswith(("http://", "https://")):
            parsed = urlparse(s)
            if parsed.scheme != "https" or parsed.netloc.lower() not in ("huggingface.co", "www.huggingface.co"):
                raise ValueError("URL must be an https://huggingface.co/... link.")
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) < 2:
                raise ValueError("Invalid Hugging Face URL; expected /<owner>/<repo>.")
            owner, repo = parts[0], parts[1]
            repo_id = f"{owner}/{repo}"
            if len(parts) >= 5 and parts[2] in ("resolve", "blob"):
                rev = parts[3]
                subpath = "/".join(parts[4:])
                if not subpath.lower().endswith(".gguf"):
                    raise ValueError("Direct file URL must point to a .gguf file.")
                filename = Path(subpath).name
                return {
                    "kind": "direct_file",
                    "repo_id": repo_id,
                    "filename": filename,
                    "url": f"https://huggingface.co/{repo_id}/resolve/{rev}/{subpath}",
                }
            return {"kind": "repo", "repo_id": repo_id}

        # Repo ID like owner/repo
        if re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", s):
            return {"kind": "repo", "repo_id": s}

        raise ValueError("Invalid Hugging Face input. Use 'owner/repo' or an https://huggingface.co/... URL.")

    @staticmethod
    def _ram_hint(size_gb: float) -> str:
        if size_gb <= 3.5:
            return "8 GB M2 Friendly"
        if size_gb <= 5.0:
            return "Tight on 8 GB"
        return "16 GB+ Recommended"

    def _hf_headers(self) -> dict[str, str]:
        headers = {"User-Agent": "Autobots/1.0"}
        tok = self.cfg_mgr.get_secret("HF_TOKEN").strip()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        return headers

    async def inspect_huggingface_models(self, repo_or_url: str) -> dict[str, Any]:
        info = self.parse_hf_input(repo_or_url)
        existing = {m["name"].lower(): m["path"] for m in self.llama_mgr.list_local_models()}
        ssl_ctx = get_ssl_context()
        headers = self._hf_headers()

        if info["kind"] == "direct_file":
            fn = info["filename"]
            if "mmproj" in fn.lower() or "clip" in fn.lower() or fn.lower().startswith("ggml-vocab-"):
                raise ValueError(f"'{fn}' is a CLIP/vocab sidecar, not a runnable chat LLM.")
            size_bytes = 0
            async with httpx.AsyncClient(follow_redirects=True, timeout=15.0, verify=ssl_ctx, headers=headers) as client:
                resp = await client.head(info["url"])
                if resp.status_code >= 400:
                    raise ValueError(f"Hugging Face returned HTTP {resp.status_code} for {fn}")
                size_bytes = int(resp.headers.get("content-length") or 0)
            size_gb = round(size_bytes / (1024**3), 2)
            return {
                "repo_id": info["repo_id"],
                "files": [
                    {
                        "filename": fn,
                        "size_bytes": size_bytes,
                        "size_gb": size_gb,
                        "ram_hint": self._ram_hint(size_gb) if size_gb else "Unknown size",
                        "url": info["url"],
                        "installed": fn.lower() in existing,
                    }
                ],
            }

        repo_id = info["repo_id"]
        api_url = f"https://huggingface.co/api/models/{repo_id}?blobs=true"
        async with httpx.AsyncClient(follow_redirects=True, timeout=20.0, verify=ssl_ctx, headers=headers) as client:
            resp = await client.get(api_url)
            if resp.status_code == 404:
                raise ValueError(f"Hugging Face repository '{repo_id}' not found or private (add HF_TOKEN if gated).")
            if resp.status_code >= 400:
                raise ValueError(f"Hugging Face API error: HTTP {resp.status_code}")
            data = resp.json()

        items = data.get("siblings") or [] if isinstance(data, dict) else []
        files: list[dict[str, Any]] = []
        for it in items:
            rpath = str(it.get("rfilename") or "")
            fn = Path(rpath).name
            low = fn.lower()
            if not low.endswith(".gguf"):
                continue
            if low.startswith("ggml-vocab-") or "mmproj" in low or "clip" in low:
                continue
            size_bytes = int(it.get("size") or (it.get("lfs") or {}).get("size") or 0)
            size_gb = round(size_bytes / (1024**3), 2)
            files.append(
                {
                    "filename": fn,
                    "path_in_repo": rpath,
                    "size_bytes": size_bytes,
                    "size_gb": size_gb,
                    "ram_hint": self._ram_hint(size_gb) if size_gb else "Unknown size",
                    "url": f"https://huggingface.co/{repo_id}/resolve/main/{rpath}",
                    "installed": fn.lower() in existing,
                }
            )
        files.sort(key=lambda f: f["size_bytes"])
        return {"repo_id": repo_id, "files": files}

    def start_custom_hf_download(self, url: str, filename: str | None = None) -> dict[str, Any]:
        parsed = self.parse_hf_input(url)
        if parsed["kind"] != "direct_file":
            raise ValueError("Download URL must point directly to a .gguf file on huggingface.co.")
        clean_name = Path(filename or parsed["filename"]).name
        low = clean_name.lower()
        if not low.endswith(".gguf"):
            raise ValueError("Filename must end with .gguf.")
        if "mmproj" in low or "clip" in low or low.startswith("ggml-vocab-"):
            raise ValueError(f"'{clean_name}' is a CLIP/vocab sidecar, not a runnable chat LLM.")

        slug = re.sub(r"[^a-z0-9._-]+", "-", clean_name.lower()).strip("-")
        cid = f"hf-{slug}"
        if cid in self._download_tasks and not self._download_tasks[cid].done():
            return {"status": "already_running", "id": cid, "filename": clean_name}

        kind = "embedding" if ("embed" in low or "bge" in low) else "chat"
        entry = {
            "id": cid,
            "filename": clean_name,
            "url": parsed["url"],
            "kind": kind,
        }
        self._download_status[cid] = {
            "id": cid,
            "filename": clean_name,
            "status": "starting",
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "percent": 0.0,
            "error": "",
        }
        task = asyncio.create_task(self._download_worker(entry))
        self._download_tasks[cid] = task
        return {"status": "started", "id": cid, "filename": clean_name}

    async def _download_worker(self, entry: dict[str, Any]) -> None:
        cid = entry["id"]
        dest = self.cfg_mgr.models_dir / entry["filename"]
        part = self.cfg_mgr.models_dir / f"{entry['filename']}.part"
        try:
            ssl_ctx = get_ssl_context()
            async with httpx.AsyncClient(
                follow_redirects=True, timeout=None, verify=ssl_ctx, headers=self._hf_headers()
            ) as client:
                async with client.stream("GET", entry["url"]) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or 0)
                    downloaded = 0
                    last_pct = -1.0
                    with open(part, "wb") as f:
                        async for chunk in resp.aiter_bytes(chunk_size=1024 * 256):
                            f.write(chunk)
                            downloaded += len(chunk)
                            pct = round((downloaded / total) * 100, 1) if total > 0 else 0.0
                            if pct - last_pct >= 1.0 or downloaded == total:
                                last_pct = pct
                                st = {
                                    "id": cid,
                                    "filename": entry["filename"],
                                    "status": "downloading",
                                    "downloaded_bytes": downloaded,
                                    "total_bytes": total,
                                    "percent": pct,
                                    "error": "",
                                }
                                self._download_status[cid] = st
                                await self.ws_hub.broadcast("download_progress", st)
            part.rename(dest)
            if not self.cfg_mgr.config.default_local_model and entry["kind"] == "chat":
                self.cfg_mgr.save_config({"default_local_model": str(dest)})
            done_st = {
                "id": cid,
                "filename": entry["filename"],
                "status": "completed",
                "downloaded_bytes": dest.stat().st_size,
                "total_bytes": dest.stat().st_size,
                "percent": 100.0,
                "path": str(dest),
                "error": "",
            }
            self._download_status[cid] = done_st
            await self.ws_hub.broadcast("download_progress", done_st)
        except asyncio.CancelledError:
            if part.exists():
                part.unlink(missing_ok=True)
            st = {
                "id": cid,
                "filename": entry["filename"],
                "status": "cancelled",
                "downloaded_bytes": 0,
                "total_bytes": 0,
                "percent": 0.0,
                "error": "Download cancelled",
            }
            self._download_status[cid] = st
            await self.ws_hub.broadcast("download_progress", st)
        except Exception as exc:
            if part.exists():
                part.unlink(missing_ok=True)
            st = {
                "id": cid,
                "filename": entry["filename"],
                "status": "error",
                "downloaded_bytes": 0,
                "total_bytes": 0,
                "percent": 0.0,
                "error": str(exc),
            }
            self._download_status[cid] = st
            await self.ws_hub.broadcast("download_progress", st)

    async def list_gemini_models(self, api_key: str | None = None) -> dict[str, Any]:
        key = (api_key or self.cfg_mgr.get_secret("GEMINI_API_KEY")).strip()
        if not key:
            return {"ok": False, "models": [], "error": "No GEMINI_API_KEY provided."}
        try:
            from google import genai

            def _fetch() -> list[str]:
                client = genai.Client(api_key=key)
                found: list[str] = []
                for m in client.models.list():
                    name = str(getattr(m, "name", "") or "")
                    if name.startswith("models/"):
                        name = name[len("models/") :]
                    if "gemini" not in name.lower():
                        continue
                    actions = [str(a) for a in (getattr(m, "supported_actions", None) or [])]
                    if not actions or "generateContent" in actions:
                        found.append(name)
                return sorted(set(found))

            models = await asyncio.to_thread(_fetch)
            return {"ok": True, "models": models}
        except Exception as exc:
            return {"ok": False, "models": [], "error": str(exc)}

    async def test_gemini(self, api_key: str | None = None) -> dict[str, Any]:
        key = (api_key or self.cfg_mgr.get_secret("GEMINI_API_KEY")).strip()
        if not key:
            return {"ok": False, "error": "No GEMINI_API_KEY provided."}
        try:
            from google import genai

            configured_model = self.cfg_mgr.config.default_gemini_flash

            def _call(model_id: str) -> str:
                client = genai.Client(api_key=key)
                resp = client.models.generate_content(
                    model=model_id,
                    contents="Reply with OK.",
                )
                return (resp.text or "").strip()

            used_model = configured_model
            try:
                text = await asyncio.to_thread(_call, used_model)
            except Exception as first_exc:
                if "404" in str(first_exc) or "NOT_FOUND" in str(first_exc):
                    fallback_candidates = ["gemini-3.5-flash-lite"]
                    listed = await self.list_gemini_models(key)
                    for m in listed.get("models", []):
                        if m not in fallback_candidates:
                            fallback_candidates.append(m)
                    last_err = first_exc
                    text = ""
                    for cand in fallback_candidates[:5]:
                        try:
                            text = await asyncio.to_thread(_call, cand)
                            used_model = cand
                            self.cfg_mgr.save_config(
                                {
                                    "default_gemini_flash": cand,
                                    "default_gemini_pro": cand,
                                }
                            )
                            break
                        except Exception as cand_exc:
                            last_err = cand_exc
                    else:
                        raise last_err
                else:
                    raise

            listed = await self.list_gemini_models(key)
            return {
                "ok": True,
                "model": used_model,
                "reply": text,
                "models": listed.get("models", []),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    async def test_telegram(self, token: str | None = None) -> dict[str, Any]:
        tok = (token or self.cfg_mgr.get_secret("TELEGRAM_BOT_TOKEN")).strip()
        if not tok:
            return {"ok": False, "error": "No TELEGRAM_BOT_TOKEN provided."}
        url = f"https://api.telegram.org/bot{tok}/getMe"
        try:
            ssl_ctx = get_ssl_context()
            async with httpx.AsyncClient(timeout=10.0, verify=ssl_ctx) as client:
                resp = await client.get(url)
                data = resp.json()
                if not data.get("ok"):
                    return {"ok": False, "error": data.get("description", "Telegram API error")}
                bot_info = data["result"]
                return {
                    "ok": True,
                    "username": bot_info.get("username", ""),
                    "first_name": bot_info.get("first_name", ""),
                    "id": bot_info.get("id"),
                }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
