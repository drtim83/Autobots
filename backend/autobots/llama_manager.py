"""Local llama.cpp (llama-server) lifecycle and GGUF model manager."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import certifi
import httpx
import psutil

from .config import ConfigManager


class LlamaManager:
    """Starts, stops, monitors, and discovers models for local llama-server."""

    def __init__(self, cfg_mgr: ConfigManager) -> None:
        self.cfg_mgr = cfg_mgr
        self._process: subprocess.Popen[bytes] | None = None
        self._current_model: str = ""
        self._log_handle: Any = None
        self._lock = asyncio.Lock()

    def find_binary(self) -> str:
        custom = self.cfg_mgr.config.llama_binary
        if custom and Path(custom).expanduser().is_file():
            return str(Path(custom).expanduser())
        for candidate in (
            shutil.which("llama-server"),
            "/opt/homebrew/bin/llama-server",
            "/usr/local/bin/llama-server",
        ):
            if candidate and Path(candidate).is_file():
                return candidate
        return ""

    def list_local_models(self) -> list[dict[str, Any]]:
        """Scan common local directories for usable LLM/embedding GGUF models."""
        scan_dirs = [
            self.cfg_mgr.models_dir,
            Path.home() / ".cache" / "huggingface" / "hub",
            Path.home() / ".lmstudio",
            Path.home() / "llama.cpp" / "models",
            Path.home() / ".llama-app",
        ]
        for extra in self.cfg_mgr.config.extra_model_dirs:
            scan_dirs.append(Path(extra).expanduser())

        seen: set[Path] = set()
        models: list[dict[str, Any]] = []
        for root in scan_dirs:
            if not root.exists():
                continue
            try:
                for path in root.rglob("*.gguf"):
                    resolved = path.resolve()
                    if resolved in seen:
                        continue
                    name = resolved.name.lower()
                    # Skip llama.cpp vocab-only fixtures and vision projector sidecars
                    if name.startswith("ggml-vocab-") or name.startswith("mmproj"):
                        continue
                    seen.add(resolved)
                    stat = resolved.stat()
                    size_mb = round(stat.st_size / (1024 * 1024), 1)
                    if size_mb < 10:
                        continue
                    is_embedding = "embed" in name or "bge" in name
                    models.append(
                        {
                            "name": resolved.name,
                            "path": str(resolved),
                            "size_mb": size_mb,
                            "size_gb": round(size_mb / 1024, 2),
                            "is_embedding": is_embedding,
                            "source_dir": str(root),
                        }
                    )
            except OSError:
                continue
        models.sort(key=lambda m: (m["is_embedding"], m["size_mb"]))
        return models

    def _is_process_alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    async def is_healthy(self) -> bool:
        cfg = self.cfg_mgr.config
        url = f"http://{cfg.llama_host}:{cfg.llama_port}/health"
        try:
            async with httpx.AsyncClient(timeout=2.0, verify=certifi.where()) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get("status") in ("ok", "loading model", None) or resp.status_code == 200
        except Exception:
            return False
        return False

    async def status(self) -> dict[str, Any]:
        cfg = self.cfg_mgr.config
        vm = psutil.virtual_memory()
        proc_ram_mb = 0.0
        running = self._is_process_alive()
        pid = self._process.pid if running and self._process else None
        if pid:
            try:
                proc_ram_mb = round(psutil.Process(pid).memory_info().rss / (1024 * 1024), 1)
            except Exception:
                pass
        healthy = await self.is_healthy()
        return {
            "binary_found": bool(self.find_binary()),
            "binary_path": self.find_binary(),
            "running": running or healthy,
            "managed_by_autobots": running,
            "healthy": healthy,
            "pid": pid,
            "model_path": self._current_model or cfg.default_local_model,
            "host": cfg.llama_host,
            "port": cfg.llama_port,
            "ctx_size": cfg.llama_ctx_size,
            "gpu_layers": cfg.llama_gpu_layers,
            "process_ram_mb": proc_ram_mb,
            "system_ram_total_gb": round(vm.total / (1024**3), 1),
            "system_ram_used_pct": vm.percent,
            "system_ram_available_gb": round(vm.available / (1024**3), 2),
        }

    async def start(
        self,
        model_path: str | None = None,
        ctx_size: int | None = None,
        gpu_layers: int | None = None,
        port: int | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            binary = self.find_binary()
            if not binary:
                raise RuntimeError(
                    "llama-server binary not found. Install llama.cpp in Setup & Prerequisites."
                )

            cfg = self.cfg_mgr.config
            target_model = model_path or cfg.default_local_model
            if not target_model:
                chat_models = [m for m in self.list_local_models() if not m["is_embedding"]]
                if not chat_models:
                    raise RuntimeError("No local .gguf chat model found. Download one in Setup.")
                target_model = chat_models[0]["path"]

            model_file = Path(target_model).expanduser()
            if not model_file.is_file():
                raise FileNotFoundError(f"GGUF model not found: {model_file}")

            await self._stop_unlocked()

            use_ctx = ctx_size or cfg.llama_ctx_size
            use_ngl = gpu_layers if gpu_layers is not None else cfg.llama_gpu_layers
            use_port = port or cfg.llama_port

            self.cfg_mgr.save_config(
                {
                    "default_local_model": str(model_file),
                    "llama_ctx_size": use_ctx,
                    "llama_gpu_layers": use_ngl,
                    "llama_port": use_port,
                }
            )

            log_path = self.cfg_mgr.logs_dir / "llama-server.log"
            self._log_handle = open(log_path, "ab")

            cmd = [
                binary,
                "-m",
                str(model_file),
                "--host",
                cfg.llama_host,
                "--port",
                str(use_port),
                "-c",
                str(use_ctx),
                "-ngl",
                str(use_ngl),
                "--jinja",
            ]
            # Enable embeddings endpoint if model is an embedding model or general usage
            if "embed" in model_file.name.lower():
                cmd.append("--embedding")

            env = os.environ.copy()
            self._process = subprocess.Popen(
                cmd,
                stdout=self._log_handle,
                stderr=subprocess.STDOUT,
                env=env,
            )
            self._current_model = str(model_file)

        # Wait briefly for health endpoint (up to 15s)
        for _ in range(30):
            if not self._is_process_alive():
                tail = ""
                try:
                    tail = (self.cfg_mgr.logs_dir / "llama-server.log").read_text(
                        encoding="utf-8", errors="ignore"
                    )[-800:]
                except Exception:
                    pass
                raise RuntimeError(f"llama-server exited early:\n{tail}")
            if await self.is_healthy():
                break
            await asyncio.sleep(0.5)

        return await self.status()

    async def _stop_unlocked(self) -> None:
        if self._process is not None:
            if self._process.poll() is None:
                self._process.terminate()
                try:
                    self._process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._process.kill()
            self._process = None
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except Exception:
                pass
            self._log_handle = None
        self._current_model = ""

    async def stop(self) -> dict[str, Any]:
        async with self._lock:
            await self._stop_unlocked()
        return await self.status()
