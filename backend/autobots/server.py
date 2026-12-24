"""FastAPI REST + WebSocket backend for Autobots Bot Studio."""

from __future__ import annotations

import asyncio
import difflib
import hmac
import html
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __author__, __version__
from .agent_loop import AgentRunner
from .approvals import ApprovalManager
from .bot_registry import BotRegistry
from .config import ConfigManager, get_autobots_home, get_repo_root
from .custom_studio import CustomStudioManager, generate_tool_code
from .db import Database
from .gmail_watcher import GmailWatcher
from .google_workspace import GoogleWorkspaceClient
from .knowledge import MAX_KB_FILE_BYTES, KnowledgeManager
from .library.curated_skills import CuratedSkillManager
from .library.curated_tools import ToolRegistry, get_native_bridge
from .llama_manager import LlamaManager
from .llm_router import LLMRouter
from .macos_service import MacServiceManager
from .memory import MemoryManager
from .microsoft_workspace import MicrosoftWorkspaceClient
from .prerequisites import PrerequisiteManager
from .scheduler import ProactiveScheduler
from .swarm import LOCAL_SWARM_META, SwarmOrchestrator, is_job_hunt_trigger, match_local_swarm_trigger
from .telegram_gateway import TelegramGateway
from .voice_transcriber import VoiceTranscriber
from .workspaces import WorkspaceManager
from .ws_hub import WSHub


class BotCreateReq(BaseModel):
    name: str
    role: str
    avatar: str = "🤖"
    description: str = ""
    model_policy: str = "auto"
    gemini_tier: str = "flash"
    enabled_tools: list[str] = Field(default_factory=list)
    enabled_skills: list[str] = Field(default_factory=list)
    heartbeat_minutes: int = 0
    telegram_topic_id: int | None = None
    active: bool = True
    files: dict[str, str] | None = None


class BotUpdateReq(BaseModel):
    name: str | None = None
    role: str | None = None
    avatar: str | None = None
    description: str | None = None
    model_policy: str | None = None
    gemini_tier: str | None = None
    enabled_tools: list[str] | None = None
    enabled_skills: list[str] | None = None
    heartbeat_minutes: int | None = None
    telegram_topic_id: int | None = None
    active: bool | None = None


class MarkdownUpdateReq(BaseModel):
    content: str


class ChatReq(BaseModel):
    message: str
    session_id: str | None = None
    policy_override: str | None = None


class SwarmStartReq(BaseModel):
    goal: str
    coordinator_bot_id: str = "optimus"
    worker_bot_ids: list[str] | None = None
    max_steps: int = 12


class LlamaStartReq(BaseModel):
    model_path: str | None = None
    ctx_size: int | None = None
    gpu_layers: int | None = None
    port: int | None = None


class WorkspaceCreateReq(BaseModel):
    name: str
    icon: str = "🚀"
    description: str = ""
    brief: str = ""
    default_bot_id: str = "optimus"
    bot_ids: list[str] | None = None


class WorkspaceUpdateReq(BaseModel):
    name: str | None = None
    icon: str | None = None
    description: str | None = None
    brief: str | None = None
    default_bot_id: str | None = None
    bot_ids: list[str] | None = None


class FolderReq(BaseModel):
    name: str
    sort_order: int = 10


class ThreadCreateReq(BaseModel):
    title: str = "New Thread"
    folder_id: str = ""


class ThreadUpdateReq(BaseModel):
    title: str | None = None
    folder_id: str | None = None
    pinned: bool | None = None


class WorkspaceMessageReq(BaseModel):
    content: str
    policy_override: str | None = None
    max_handoffs: int = 2


class KnowledgeNoteReq(BaseModel):
    scope_type: str = "workspace"
    scope_id: str
    title: str
    content: str


class KnowledgeDriveImportReq(BaseModel):
    scope_type: str = "workspace"
    scope_id: str
    file_id: str
    title: str = ""


class KnowledgeToggleReq(BaseModel):
    enabled: bool


class LlamaDeleteReq(BaseModel):
    path: str


class HfInspectReq(BaseModel):
    query: str


class ServiceToggleReq(BaseModel):
    enabled: bool


class GmailTestReq(BaseModel):
    address: str = ""
    app_password: str = ""


class HfDownloadReq(BaseModel):
    url: str
    filename: str | None = None


class GuidedSkillReq(BaseModel):
    name: str
    description: str
    triggers: str = ""
    recommended_tools: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    examples: str = ""
    category: str = "Custom"
    assign_bots: list[str] = Field(default_factory=list)


class DraftSkillReq(BaseModel):
    idea: str


class GuidedToolBuildReq(BaseModel):
    name: str
    description: str
    template_kind: str = "python"  # python | cli | http
    risk_level: str = "requires_approval"
    category: str = "Custom"
    params: list[dict[str, Any]] = Field(default_factory=list)
    cli_command: str = ""
    http_url: str = ""
    http_method: str = "GET"
    python_body: str = ""
    assign_bots: list[str] = Field(default_factory=list)


class ToolDryRunReq(BaseModel):
    source_code: str
    test_args: dict[str, Any] = Field(default_factory=dict)


class ImportSkillConfirmReq(BaseModel):
    slug: str
    content: str
    assign_bots: list[str] = Field(default_factory=list)


class ImportToolConfirmReq(BaseModel):
    tool_name: str
    source_code: str
    assign_bots: list[str] = Field(default_factory=list)


class MemoryAddReq(BaseModel):
    bot_id: str = "shared"
    content: str
    tags: str = ""
    importance: int = 6


class CronCreateReq(BaseModel):
    bot_id: str = "optimus"
    name: str
    cron_expr: str
    prompt: str = ""
    target_type: str = "bot"
    workflow_id: str = ""
    enabled: bool = True


class CronUpdateReq(BaseModel):
    name: str | None = None
    cron_expr: str | None = None
    bot_id: str | None = None
    prompt: str | None = None
    enabled: bool | None = None
    target_type: str | None = None
    workflow_id: str | None = None


class CronToggleReq(BaseModel):
    enabled: bool


class SwarmWorkflowCreateReq(BaseModel):
    name: str
    description: str = ""
    coordinator_bot_id: str = "optimus"
    nodes: list[dict[str, Any]] | None = None
    edges: list[dict[str, Any]] | None = None
    source_format: str = "autobots"


class SwarmWorkflowUpdateReq(BaseModel):
    name: str | None = None
    description: str | None = None
    coordinator_bot_id: str | None = None
    nodes: list[dict[str, Any]] | None = None
    edges: list[dict[str, Any]] | None = None


class SwarmWorkflowRunReq(BaseModel):
    goal: str = ""


class SwarmTaskUpdateReq(BaseModel):
    worker_bot_id: str | None = None
    role: str | None = None
    instruction: str | None = None
    step_type: str | None = None
    tool_name: str | None = None
    tool_args: dict[str, Any] | None = None
    model_policy: str | None = None
    condition_expr: str | None = None


class SettingsUpdateReq(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)
    restart_telegram: bool = False


class PrereqTestReq(BaseModel):
    value: str | None = None


class MicrosoftConfigReq(BaseModel):
    client_id: str
    client_secret: str = ""
    tenant: str = "common"


class AutobotsRuntime:
    """Dependency container for all Autobots subsystems."""

    def __init__(self, home: Path | None = None) -> None:
        self.cfg_mgr = ConfigManager(home or get_autobots_home())
        self.db = Database(self.cfg_mgr.home / "autobots.db")
        self.ws_hub = WSHub()
        self.llama_mgr = LlamaManager(self.cfg_mgr)
        self.prereq_mgr = PrerequisiteManager(self.cfg_mgr, self.llama_mgr, self.ws_hub)
        self.router = LLMRouter(self.cfg_mgr, self.llama_mgr)
        self.memory = MemoryManager(self.db, self.router)
        self.approvals = ApprovalManager(self.db, self.ws_hub)
        self.bots = BotRegistry(self.cfg_mgr)
        self.skills = CuratedSkillManager(self.cfg_mgr)
        self.mac_service = MacServiceManager(self.cfg_mgr)
        self.gmail_watcher = GmailWatcher(self.cfg_mgr)
        self.google_workspace = GoogleWorkspaceClient(self.cfg_mgr)
        self.microsoft_workspace = MicrosoftWorkspaceClient(self.cfg_mgr)
        self.voice_transcriber = VoiceTranscriber(self.cfg_mgr)
        self.knowledge = KnowledgeManager(
            self.cfg_mgr, self.db, google_workspace=self.google_workspace
        )
        self.tools = ToolRegistry(
            self.cfg_mgr,
            self.db,
            self.memory,
            self.approvals,
            gmail_watcher=self.gmail_watcher,
            google_workspace=self.google_workspace,
            microsoft_workspace=self.microsoft_workspace,
            knowledge_mgr=self.knowledge,
        )
        self.studio = CustomStudioManager(self.cfg_mgr, self.skills, self.router)
        self.runner = AgentRunner(
            self.cfg_mgr,
            self.db,
            self.bots,
            self.skills,
            self.tools,
            self.memory,
            self.router,
            self.ws_hub,
        )
        self.workspaces = WorkspaceManager(
            self.db, self.bots, self.runner, self.knowledge, self.ws_hub
        )
        self.swarm = SwarmOrchestrator(
            self.db, self.bots, self.runner, self.router, self.ws_hub
        )
        self.workspaces.swarm = self.swarm
        self.scheduler = ProactiveScheduler(
            self.db,
            self.bots,
            self.runner,
            self.llama_mgr,
            self.ws_hub,
            cfg_mgr=self.cfg_mgr,
            gmail_watcher=self.gmail_watcher,
            swarm=self.swarm,
        )
        self.telegram = TelegramGateway(
            self.cfg_mgr,
            self.bots,
            self.runner,
            self.swarm,
            self.approvals,
            self.llama_mgr,
            self.memory,
            self.skills,
            self.scheduler,
            mac_service=self.mac_service,
            gmail_watcher=self.gmail_watcher,
            google_workspace=self.google_workspace,
            microsoft_workspace=self.microsoft_workspace,
            voice_transcriber=self.voice_transcriber,
        )

        self._llama_warmup_task: asyncio.Task[Any] | None = None

    async def startup(self, start_background: bool = True) -> None:
        await self.db.connect()
        await self.workspaces.ensure_default_workspaces()
        await self.swarm.ensure_builtin_templates()
        if start_background:
            self.scheduler.start()
            if self.cfg_mgr.config.keep_mac_awake:
                self.mac_service.set_caffeinate(True)
            if self.cfg_mgr.get_secret("TELEGRAM_BOT_TOKEN"):
                await self.telegram.start()
            if (
                self.cfg_mgr.config.lock_local_llm
                and self.llama_mgr.find_binary()
                and self.cfg_mgr.config.default_local_model
            ):
                async def _warm_local() -> None:
                    try:
                        if not await self.llama_mgr.is_healthy():
                            await self.llama_mgr.start()
                    except Exception:
                        pass

                self._llama_warmup_task = asyncio.create_task(_warm_local())

    async def shutdown(self) -> None:
        if self._llama_warmup_task and not self._llama_warmup_task.done():
            self._llama_warmup_task.cancel()
        self.mac_service.shutdown()
        await self.telegram.stop()
        await self.scheduler.stop()
        await self.llama_mgr.stop()
        await self.db.close()


def create_app(home: Path | None = None, start_background: bool = True) -> FastAPI:
    rt = AutobotsRuntime(home=home)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await rt.startup(start_background=start_background)
        yield
        await rt.shutdown()

    app = FastAPI(
        title="Autobots",
        version=__version__,
        description="Hybrid local llama.cpp + Gemini multi-agent & Telegram platform by Dr. Timothy Tok",
        lifespan=lifespan,
    )
    app.state.rt = rt

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:8787",
            "http://localhost:8787",
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _configured_api_token() -> str:
        return (os.environ.get("AUTOBOTS_API_TOKEN") or rt.cfg_mgr.get_secret("AUTOBOTS_API_TOKEN")).strip()

    def _extract_bearer_or_header_token(headers: Any) -> str:
        tok = (headers.get("x-autobots-token") or "").strip()
        if tok:
            return tok
        auth = (headers.get("authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return ""

    @app.middleware("http")
    async def enforce_optional_api_token(request: Request, call_next: Any) -> Any:
        expected = _configured_api_token()
        if expected and request.url.path.startswith("/api/"):
            exempt = {"/api/health", "/api/google/oauth/callback", "/api/microsoft/oauth/callback"}
            if request.url.path not in exempt:
                provided = _extract_bearer_or_header_token(request.headers)
                if not provided or not hmac.compare_digest(provided, expected):
                    return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        return await call_next(request)

    @app.middleware("http")
    async def validate_host_header(request: Request, call_next: Any) -> Any:
        cfg_host = (rt.cfg_mgr.config.host or "").strip().lower()
        if cfg_host != "0.0.0.0":
            raw_host = (request.headers.get("host") or "").strip().lower()
            if raw_host:
                if raw_host.startswith("["):
                    end = raw_host.find("]")
                    host_only = raw_host[1:end] if end != -1 else raw_host
                else:
                    host_only = raw_host.rsplit(":", 1)[0]
                allowed_hosts = {"127.0.0.1", "localhost", "::1", "testserver"}
                if cfg_host:
                    allowed_hosts.add(cfg_host)
                if host_only not in allowed_hosts:
                    return JSONResponse({"detail": "Forbidden Host header"}, status_code=403)
        return await call_next(request)

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        origin = (ws.headers.get("origin") or "").strip().rstrip("/")
        if origin:
            cfg_host = (rt.cfg_mgr.config.host or "127.0.0.1").strip().lower()
            cfg_port = int(rt.cfg_mgr.config.port or 8787)
            allowed_origins = {
                "http://127.0.0.1:8787",
                "http://localhost:8787",
                "http://127.0.0.1:5173",
                "http://localhost:5173",
                f"http://{cfg_host}:{cfg_port}",
            }
            if origin.lower() not in allowed_origins:
                await ws.close(code=1008)
                return
        expected_tok = _configured_api_token()
        if expected_tok:
            provided_tok = (
                (ws.query_params.get("token") or "").strip()
                or _extract_bearer_or_header_token(ws.headers)
            )
            if not provided_tok or not hmac.compare_digest(provided_tok, expected_tok):
                await ws.close(code=1008)
                return
        await rt.ws_hub.connect(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            await rt.ws_hub.disconnect(ws)

    # ── Health & System ───────────────────────────────────────────────────

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        ax_trusted: bool | None = None
        relay_connected = False
        bridge_url, bridge_token = get_native_bridge(rt.cfg_mgr)
        if bridge_url and bridge_token:
            try:
                async with httpx.AsyncClient(trust_env=False, timeout=0.6) as client:
                    resp = await client.get(
                        f"{bridge_url}/status",
                        headers={"X-Autobots-Token": bridge_token},
                    )
                    if resp.status_code == 200:
                        relay_connected = True
                        ax_trusted = bool(resp.json().get("accessibility_trusted"))
            except Exception:
                relay_connected = False
                ax_trusted = None
        return {
            "ok": True,
            "name": "Autobots",
            "version": __version__,
            "author": __author__,
            "home": str(rt.cfg_mgr.home),
            "telegram": rt.telegram.status,
            "llama": await rt.llama_mgr.status(),
            "mac_relay_connected": relay_connected,
            "macos_accessibility_trusted": ax_trusted,
        }

    @app.post("/api/macos/accessibility/prompt")
    async def prompt_macos_accessibility() -> dict[str, Any]:
        bridge_url, bridge_token = get_native_bridge(rt.cfg_mgr)
        if not bridge_url or not bridge_token:
            raise HTTPException(status_code=503, detail="Native macOS bridge is not active.")
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=5.0) as client:
                resp = await client.post(
                    f"{bridge_url}/accessibility/prompt",
                    headers={"X-Autobots-Token": bridge_token},
                )
            return resp.json()
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Native macOS bridge error: {exc}")

    # ── Prerequisites & Downloads ─────────────────────────────────────────

    @app.get("/api/prerequisites")
    async def get_prerequisites() -> dict[str, Any]:
        return await rt.prereq_mgr.check_all()

    @app.post("/api/prerequisites/install-llama")
    async def install_llama() -> dict[str, Any]:
        return await rt.prereq_mgr.install_llama_cpp()

    @app.post("/api/prerequisites/download-model/{catalog_id}")
    async def download_model(catalog_id: str) -> dict[str, Any]:
        try:
            return rt.prereq_mgr.start_model_download(catalog_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/prerequisites/cancel-download/{catalog_id}")
    async def cancel_download(catalog_id: str) -> dict[str, Any]:
        return rt.prereq_mgr.cancel_model_download(catalog_id)

    @app.post("/api/prerequisites/test-gemini")
    async def test_gemini(req: PrereqTestReq) -> dict[str, Any]:
        return await rt.prereq_mgr.test_gemini(req.value)

    @app.post("/api/gemini/models")
    async def list_gemini_models(req: PrereqTestReq) -> dict[str, Any]:
        return await rt.prereq_mgr.list_gemini_models(req.value)

    @app.post("/api/prerequisites/test-telegram")
    async def test_telegram(req: PrereqTestReq) -> dict[str, Any]:
        return await rt.prereq_mgr.test_telegram(req.value)

    # ── Local llama-server Manager ────────────────────────────────────────

    def _mac_llama_bridge() -> tuple[str, str]:
        url = os.environ.get("AUTOBOTS_BROWSER_BRIDGE_URL", "http://127.0.0.1:8789").strip().rstrip("/")
        tok_path = rt.cfg_mgr.home / "mac_bridge.token"
        token = tok_path.read_text(encoding="utf-8").strip() if tok_path.is_file() else ""
        return url, token

    async def _fetch_mac_health_summary() -> dict[str, Any]:
        burl, btok = _mac_llama_bridge()
        if not btok:
            return {"online": False}
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=2.5) as client:
                r = await client.get(f"{burl}/mac/health", headers={"X-Autobots-Token": btok})
            if r.status_code != 200:
                return {"online": False}
            d = r.json()
            return {
                "online": True,
                "chip": str(d.get("chip") or "Apple Silicon"),
                "ram_total_gb": d.get("ram_total_gb", 0),
                "ram_available_gb": d.get("ram_available_gb", 0),
                "ram_used_pct": d.get("ram_used_pct", 0),
                "disk_summary": str(d.get("disk_summary") or ""),
                "battery_short": str(d.get("battery_short") or ""),
                "llama_healthy": bool(d.get("llama_healthy")),
                "llama_model": str(d.get("llama_model") or ""),
                "llama_ram_mb": d.get("llama_ram_mb", 0),
                "embed_healthy": bool(d.get("embed_healthy")),
                "embed_model": str(d.get("embed_model") or "nomic-embed-text-v1.5.Q4_K_M.gguf"),
                "embed_ram_mb": d.get("embed_ram_mb", 0),
            }
        except Exception:
            return {"online": False}

    @app.get("/api/llama/status")
    async def llama_status() -> dict[str, Any]:
        st = await rt.llama_mgr.status()
        st["mac"] = await _fetch_mac_health_summary()
        return st

    @app.get("/api/llama/models")
    async def llama_models() -> dict[str, Any]:
        vm_models = rt.llama_mgr.list_local_models()
        vm_has_chat = any(not m.get("is_embedding") for m in vm_models)
        merged: list[dict[str, Any]] = []
        seen_names: set[str] = set()

        # When running on Cloud VM without local llama-server (or without VM chat models),
        # prefer Mac Relay models FIRST so the selector defaults to the active Mac chat model.
        if not rt.llama_mgr.find_binary() or not vm_has_chat:
            burl, btok = _mac_llama_bridge()
            if btok:
                try:
                    async with httpx.AsyncClient(trust_env=False, timeout=3.0) as client:
                        resp = await client.get(
                            f"{burl}/llama/models",
                            headers={"X-Autobots-Token": btok},
                        )
                    if resp.status_code == 200:
                        for rm in (resp.json() or {}).get("models") or []:
                            rn = str(rm.get("name") or "").lower()
                            if rn and rn not in seen_names:
                                merged.append(rm)
                                seen_names.add(rn)
                except Exception:
                    pass

        for vm in vm_models:
            vn = str(vm.get("name") or "").lower()
            if vn and vn not in seen_names:
                merged.append(vm)
                seen_names.add(vn)

        # Put non-embedding chat models FIRST (preserving Mac default order), embedding models last
        models = [m for m in merged if not m.get("is_embedding")] + [m for m in merged if m.get("is_embedding")]

        if not models and await rt.llama_mgr.is_healthy():
            active_name = await rt.llama_mgr.get_running_model_name()
            models = [
                {
                    "name": f"{active_name or 'Mac Local LLM'} [Mac Relay]",
                    "path": active_name or "mac-relay",
                    "size_mb": 0,
                    "size_gb": 0,
                    "is_embedding": False,
                    "source_dir": "Mac Relay (SSH -R 8080)",
                    "relayed": True,
                }
            ]
        return {
            "models": models,
            "downloads": rt.prereq_mgr._download_status,
        }

    @app.post("/api/llama/models/delete")
    async def llama_delete_model(req: LlamaDeleteReq) -> dict[str, Any]:
        try:
            return await rt.llama_mgr.delete_model(req.path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/llama/hf/inspect")
    async def llama_hf_inspect(req: HfInspectReq) -> dict[str, Any]:
        try:
            return await rt.prereq_mgr.inspect_huggingface_models(req.query)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/llama/hf/download")
    async def llama_hf_download(req: HfDownloadReq) -> dict[str, Any]:
        try:
            return rt.prereq_mgr.start_custom_hf_download(req.url, req.filename)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/llama/start")
    async def llama_start(req: LlamaStartReq) -> dict[str, Any]:
        if not rt.llama_mgr.find_binary():
            burl, btok = _mac_llama_bridge()
            if btok:
                try:
                    async with httpx.AsyncClient(trust_env=False, timeout=50.0) as client:
                        resp = await client.post(
                            f"{burl}/llama/start",
                            headers={"X-Autobots-Token": btok},
                            json={
                                "model_path": req.model_path,
                                "ctx_size": req.ctx_size or 8192,
                                "gpu_layers": req.gpu_layers if req.gpu_layers is not None else 99,
                            },
                        )
                    if resp.status_code != 200:
                        raise HTTPException(status_code=resp.status_code, detail=resp.text[:300])
                    return await rt.llama_mgr.status()
                except HTTPException:
                    raise
                except Exception as exc:
                    raise HTTPException(status_code=400, detail=f"Mac relay switch failed: {exc}")
        try:
            return await rt.llama_mgr.start(
                model_path=req.model_path,
                ctx_size=req.ctx_size,
                gpu_layers=req.gpu_layers,
                port=req.port,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/llama/stop")
    async def llama_stop() -> dict[str, Any]:
        if not rt.llama_mgr.find_binary():
            burl, btok = _mac_llama_bridge()
            if btok:
                try:
                    async with httpx.AsyncClient(trust_env=False, timeout=10.0) as client:
                        await client.post(f"{burl}/llama/stop", headers={"X-Autobots-Token": btok})
                    return await rt.llama_mgr.status()
                except Exception as exc:
                    raise HTTPException(status_code=400, detail=f"Mac relay stop failed: {exc}")
        return await rt.llama_mgr.stop()

    # ── Bots CRUD & Chat ──────────────────────────────────────────────────

    @app.get("/api/bots")
    async def list_bots() -> dict[str, Any]:
        return {"bots": rt.bots.list_bots()}

    @app.get("/api/bots/{bot_id}")
    async def get_bot(bot_id: str) -> dict[str, Any]:
        b = rt.bots.get_bot(bot_id)
        if not b:
            raise HTTPException(status_code=404, detail="Bot not found")
        return b

    @app.post("/api/bots")
    async def create_bot(req: BotCreateReq) -> dict[str, Any]:
        try:
            return rt.bots.create_bot(req.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.put("/api/bots/{bot_id}")
    async def update_bot(bot_id: str, req: BotUpdateReq) -> dict[str, Any]:
        try:
            return rt.bots.update_bot(bot_id, req.model_dump(exclude_none=True))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.put("/api/bots/{bot_id}/files/{filename}")
    async def update_bot_file(bot_id: str, filename: str, req: MarkdownUpdateReq) -> dict[str, Any]:
        try:
            return rt.bots.update_markdown_file(bot_id, filename, req.content)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/bots/{bot_id}/duplicate")
    async def duplicate_bot(bot_id: str, req: dict[str, str]) -> dict[str, Any]:
        try:
            return rt.bots.duplicate_bot(bot_id, req.get("name", f"{bot_id}-copy"))
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.delete("/api/bots/{bot_id}")
    async def delete_bot(bot_id: str) -> dict[str, Any]:
        try:
            rt.bots.delete_bot(bot_id)
            await rt.knowledge.delete_scope("bot", bot_id)
            return {"deleted": bot_id}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.get("/api/sessions")
    async def list_sessions(bot_id: str | None = None) -> dict[str, Any]:
        return {"sessions": await rt.db.list_sessions(bot_id=bot_id)}

    @app.get("/api/sessions/{session_id}/messages")
    async def list_messages(session_id: str) -> dict[str, Any]:
        return {"messages": await rt.db.list_messages(session_id, limit=80)}

    @app.post("/api/bots/{bot_id}/chat")
    async def chat_with_bot(bot_id: str, req: ChatReq) -> dict[str, Any]:
        effective_bot_id = bot_id
        user_message = req.message
        session_id = req.session_id
        stripped = (req.message or "").strip()
        if stripped.startswith("@"):
            parts = stripped.split(None, 1)
            handle = parts[0][1:].rstrip(",:;.!?")
            if handle:
                q = handle.lower()
                matched_id: str | None = None
                if rt.bots.get_bot(q):
                    matched_id = q
                else:
                    all_bots = rt.bots.list_bots()
                    norm_q = re.sub(r"[-_]+", "", q)
                    if norm_q:
                        norm_matches = [
                            str(b["id"])
                            for b in all_bots
                            if norm_q == re.sub(r"[-_]+", "", str(b.get("id") or "").lower())
                            or norm_q == re.sub(r"[-_]+", "", str(b.get("name") or "").lower())
                        ]
                        if len(norm_matches) == 1:
                            matched_id = norm_matches[0]
                    if matched_id is None:
                        all_ids = [str(b["id"]) for b in all_bots if b.get("id")]
                        suggestions = difflib.get_close_matches(q, all_ids, n=3, cutoff=0.55)
                        hint = (
                            f" Did you mean {', '.join('@' + s for s in suggestions)}?"
                            if suggestions
                            else f" Available bots: {', '.join('@' + i for i in all_ids)}."
                        )
                        raise HTTPException(
                            status_code=400,
                            detail=f"Unknown bot '@{handle}'.{hint} Message was NOT forwarded to @{bot_id}.",
                        )
                effective_bot_id = matched_id
                user_message = parts[1] if len(parts) > 1 else ""
                if effective_bot_id != bot_id:
                    session_id = None
        if is_job_hunt_trigger(user_message):
            run = await rt.swarm.start_job_hunt_swarm(
                goal=user_message.strip(),
                source_channel="web",
            )
            return {
                "session_id": session_id or "",
                "bot_id": "job-hunter",
                "text": (
                    f"🎯 Job Hunt Swarm started (`{run['id']}`) on 100% local Qwen3-4B (5 stages)!\n"
                    "1. **@job-hunter** — Gmail Dedup & LinkedIn Triage\n"
                    "2. **@browser-agent** — LinkedIn Easy Apply Batch\n"
                    "3. **@browser-agent** — External ATS Autofill & Keychain Login\n"
                    "4. **@job-hunter** — Tracker Update (`applied_jobs.json`)\n"
                    "5. **@job-hunter** — Executive Summary & 1-Tap Links\n\n"
                    "Watch live progress in the **Swarm** tab (and Telegram will also receive the final summary)."
                ),
                "model_used": "local/job-hunt-swarm",
                "provider": "local",
                "tool_calls": [],
                "attachments": [],
                "swarm_run_id": run["id"],
            }
        ls_match = match_local_swarm_trigger(user_message)
        if ls_match:
            ls_kind, ls_arg = ls_match
            meta = LOCAL_SWARM_META[ls_kind]
            run = await rt.swarm.start_local_swarm(
                kind=ls_kind,
                arg=ls_arg,
                source_channel="web",
            )
            return {
                "session_id": session_id or "",
                "bot_id": meta["bot"],
                "text": (
                    f"{meta['emoji']} **{meta['title']}** started (`{run['id']}`) on 100% local Qwen3-4B!\n"
                    f"Coordinator: **@{meta['bot']}** | Trigger: `{ls_kind}{(': ' + ls_arg) if ls_arg else ''}`\n\n"
                    "Watch live progress in the **Swarm** tab (and Telegram will also receive the final report)."
                ),
                "model_used": f"local/{ls_kind}-swarm",
                "provider": "local",
                "tool_calls": [],
                "attachments": [],
                "swarm_run_id": run["id"],
            }
        try:
            return await rt.runner.run_turn(
                bot_id=effective_bot_id,
                user_message=user_message,
                channel="web",
                session_id=session_id,
                policy_override=req.policy_override,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # ── Swarm & Approvals ─────────────────────────────────────────────────

    @app.get("/api/swarm")
    async def list_swarms() -> dict[str, Any]:
        return {"runs": await rt.swarm.list_runs()}

    @app.get("/api/swarm/workflows")
    async def list_swarm_workflows() -> dict[str, Any]:
        return {"workflows": await rt.swarm.list_workflows()}

    @app.post("/api/swarm/workflows")
    async def create_swarm_workflow(req: SwarmWorkflowCreateReq) -> dict[str, Any]:
        try:
            return await rt.swarm.create_workflow(
                name=req.name,
                description=req.description,
                coordinator_bot_id=req.coordinator_bot_id,
                nodes=req.nodes,
                edges=req.edges,
                source_format=req.source_format,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/swarm/workflows/import-n8n")
    async def import_swarm_workflow_n8n(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid JSON payload.")
        if isinstance(body, dict) and isinstance(body.get("workflow"), dict):
            payload = body["workflow"]
            default_bot_id = str(body.get("default_bot_id") or "optimus")
            save = bool(body.get("save", True))
        elif isinstance(body, dict) and isinstance(body.get("nodes"), list):
            payload = body
            default_bot_id = "optimus"
            save = True
        else:
            raise HTTPException(
                status_code=400,
                detail="Provide either {'workflow': <n8n json>, 'default_bot_id', 'save'} or a raw n8n workflow JSON object with 'nodes'.",
            )
        try:
            return await rt.swarm.import_n8n(
                payload, default_bot_id=default_bot_id, save=save
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/swarm/workflows/{workflow_id}")
    async def get_swarm_workflow(workflow_id: str) -> dict[str, Any]:
        wf = await rt.swarm.get_workflow(workflow_id)
        if not wf:
            raise HTTPException(status_code=404, detail="Swarm workflow not found")
        return wf

    @app.put("/api/swarm/workflows/{workflow_id}")
    async def update_swarm_workflow(workflow_id: str, req: SwarmWorkflowUpdateReq) -> dict[str, Any]:
        patch = {k: v for k, v in req.model_dump().items() if v is not None}
        try:
            return await rt.swarm.update_workflow(workflow_id, patch)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.delete("/api/swarm/workflows/{workflow_id}")
    async def delete_swarm_workflow(workflow_id: str) -> dict[str, Any]:
        await rt.swarm.delete_workflow(workflow_id)
        return {"deleted": workflow_id}

    @app.post("/api/swarm/workflows/{workflow_id}/duplicate")
    async def duplicate_swarm_workflow(workflow_id: str, request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        name = str((body or {}).get("name") or "").strip() or None
        try:
            return await rt.swarm.duplicate_workflow(workflow_id, name=name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/swarm/workflows/{workflow_id}/reset")
    async def reset_swarm_template(workflow_id: str) -> dict[str, Any]:
        try:
            return await rt.swarm.reset_template(workflow_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.get("/api/swarm/workflows/{workflow_id}/export-n8n")
    async def export_swarm_workflow_n8n(workflow_id: str) -> dict[str, Any]:
        try:
            return await rt.swarm.export_n8n(workflow_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/swarm/workflows/{workflow_id}/run")
    async def run_swarm_workflow(workflow_id: str, req: SwarmWorkflowRunReq) -> dict[str, Any]:
        try:
            return await rt.swarm.start_dag_workflow(
                workflow_id=workflow_id,
                goal=req.goal,
                source_channel="web",
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/swarm/{run_id}")
    async def get_swarm(run_id: str) -> dict[str, Any]:
        run = await rt.swarm.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Swarm run not found")
        return run

    @app.put("/api/swarm/{run_id}/tasks/{task_id}")
    async def update_swarm_task(run_id: str, task_id: str, req: SwarmTaskUpdateReq) -> dict[str, Any]:
        patch = {k: v for k, v in req.model_dump().items() if v is not None}
        try:
            return await rt.swarm.update_run_task(run_id, task_id, patch)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/swarm/{run_id}/tasks/{task_id}/rerun")
    async def rerun_swarm_from_task(run_id: str, task_id: str) -> dict[str, Any]:
        try:
            return await rt.swarm.rerun_from_task(run_id, task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/swarm/job-hunt")
    async def start_job_hunt_swarm_api(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        goal = str((body or {}).get("goal") or "job hunt").strip()
        max_jobs = int((body or {}).get("max_jobs") or 3)
        return await rt.swarm.start_job_hunt_swarm(
            goal=goal,
            source_channel="web",
            max_jobs=max_jobs,
        )

    @app.post("/api/swarm/local")
    async def start_local_swarm_api(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:
            body = {}
        kind = str((body or {}).get("kind") or "").strip().lower()
        arg = str((body or {}).get("arg") or "").strip()
        try:
            run = await rt.swarm.start_local_swarm(
                kind=kind,
                arg=arg,
                source_channel="web",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"ok": True, "run": run}

    @app.post("/api/swarm")
    async def start_swarm(req: SwarmStartReq) -> dict[str, Any]:
        return await rt.swarm.start_swarm(
            goal=req.goal,
            coordinator_bot_id=req.coordinator_bot_id,
            worker_bot_ids=req.worker_bot_ids,
            max_steps=req.max_steps,
            source_channel="web",
        )

    @app.post("/api/swarm/{run_id}/stop")
    async def stop_swarm(run_id: str) -> dict[str, Any]:
        try:
            return await rt.swarm.stop_swarm(run_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.get("/api/approvals")
    async def list_approvals(status: str | None = None) -> dict[str, Any]:
        return {"approvals": await rt.approvals.list_approvals(status=status)}

    @app.post("/api/approvals/{approval_id}/approve")
    async def approve_action(approval_id: str) -> dict[str, Any]:
        try:
            return await rt.approvals.resolve(approval_id, approved=True, resolved_by="web")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/approvals/{approval_id}/deny")
    async def deny_action(approval_id: str) -> dict[str, Any]:
        try:
            return await rt.approvals.resolve(approval_id, approved=False, resolved_by="web")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.get("/api/tool-runs")
    async def list_tool_runs(bot_id: str | None = None) -> dict[str, Any]:
        return {"tool_runs": await rt.db.list_tool_runs(bot_id=bot_id)}

    # ── Curated Library & Custom Studio (No External OpenClaw Downloads) ──

    @app.get("/api/library")
    async def get_library() -> dict[str, Any]:
        return {
            "tools": rt.tools.list_all_tools(),
            "skills": rt.skills.list_all_skills(),
            "external_openclaw_download_enabled": False,
        }

    def _assign_to_bots(bot_ids: list[str], field: str, item_name: str) -> None:
        for bid in bot_ids:
            bot = rt.bots.get_bot(bid)
            if not bot:
                continue
            cur = list(bot.get(field) or [])
            if item_name not in cur:
                cur.append(item_name)
                rt.bots.update_bot(bid, {field: cur})

    @app.post("/api/studio/import/skill/preview")
    async def preview_import_skill(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await file.read()
        try:
            return rt.studio.preview_import_skill(file.filename or "SKILL.md", raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/studio/import/skill/confirm")
    async def confirm_import_skill(req: ImportSkillConfirmReq) -> dict[str, Any]:
        sk = rt.studio.confirm_import_skill(req.slug, req.content)
        _assign_to_bots(req.assign_bots, "enabled_skills", sk["slug"])
        return sk

    @app.post("/api/studio/import/tool/preview")
    async def preview_import_tool(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = (await file.read()).decode("utf-8", errors="replace")
        try:
            return rt.studio.preview_import_tool(file.filename or "custom_tool.py", raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/studio/import/tool/confirm")
    async def confirm_import_tool(req: ImportToolConfirmReq) -> dict[str, Any]:
        try:
            res = rt.studio.confirm_import_tool(req.tool_name, req.source_code)
            _assign_to_bots(req.assign_bots, "enabled_tools", res["name"])
            return res
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/studio/skills/create")
    async def create_guided_skill(req: GuidedSkillReq) -> dict[str, Any]:
        sk = rt.studio.create_guided_skill(
            name=req.name,
            description=req.description,
            triggers=req.triggers,
            recommended_tools=req.recommended_tools,
            steps=req.steps,
            examples=req.examples,
            category=req.category,
        )
        _assign_to_bots(req.assign_bots, "enabled_skills", sk["slug"])
        return sk

    @app.post("/api/studio/skills/draft-ai")
    async def draft_skill_ai(req: DraftSkillReq) -> dict[str, Any]:
        try:
            return await rt.studio.draft_skill_with_ai(req.idea)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/studio/tools/generate")
    async def generate_tool_preview(req: GuidedToolBuildReq) -> dict[str, Any]:
        code = generate_tool_code(
            name=req.name,
            description=req.description,
            template_kind=req.template_kind,
            risk_level=req.risk_level,
            params=req.params,
            category=req.category,
            cli_command=req.cli_command,
            http_url=req.http_url,
            http_method=req.http_method,
            python_body=req.python_body,
        )
        return rt.studio.preview_import_tool(f"{req.name}.py", code)

    @app.post("/api/studio/tools/dry-run")
    async def dry_run_tool(req: ToolDryRunReq) -> dict[str, Any]:
        return await rt.studio.dry_run_tool(req.source_code, req.test_args)

    @app.delete("/api/studio/skills/{slug}")
    async def delete_custom_skill(slug: str) -> dict[str, Any]:
        try:
            rt.studio.delete_custom_skill(slug)
            return {"deleted": slug}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.delete("/api/studio/tools/{tool_name}")
    async def delete_custom_tool(tool_name: str) -> dict[str, Any]:
        try:
            rt.studio.delete_custom_tool(tool_name)
            return {"deleted": tool_name}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    # ── Memory & Cron ─────────────────────────────────────────────────────

    @app.get("/api/memory")
    async def search_memory(bot_id: str | None = None, query: str = "") -> dict[str, Any]:
        if query.strip():
            items = await rt.memory.recall(bot_id, query, limit=30)
        else:
            items = await rt.memory.list_memories(bot_id=bot_id, limit=100)
        return {"memories": items}

    @app.post("/api/memory")
    async def add_memory(req: MemoryAddReq) -> dict[str, Any]:
        return await rt.memory.remember(
            bot_id=req.bot_id,
            content=req.content,
            tags=req.tags,
            importance=req.importance,
        )

    @app.delete("/api/memory/{memory_id}")
    async def delete_memory(memory_id: str) -> dict[str, Any]:
        await rt.memory.delete_memory(memory_id)
        return {"deleted": memory_id}

    @app.get("/api/cron")
    async def list_cron(workflow_id: str | None = None) -> dict[str, Any]:
        return {"jobs": await rt.scheduler.list_jobs(workflow_id=workflow_id)}

    @app.post("/api/cron")
    async def create_cron(req: CronCreateReq) -> dict[str, Any]:
        try:
            return await rt.scheduler.create_job(
                req.bot_id,
                req.name,
                req.cron_expr,
                req.prompt,
                target_type=req.target_type,
                workflow_id=req.workflow_id,
                enabled=req.enabled,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.put("/api/cron/{job_id}")
    async def update_cron(job_id: str, req: CronUpdateReq) -> dict[str, Any]:
        patch = {k: v for k, v in req.model_dump().items() if v is not None}
        try:
            return await rt.scheduler.update_job(job_id, patch)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/cron/{job_id}/toggle")
    async def toggle_cron(job_id: str, req: CronToggleReq) -> dict[str, Any]:
        try:
            return await rt.scheduler.toggle_job(job_id, req.enabled)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/cron/{job_id}/run")
    async def run_cron(job_id: str) -> dict[str, Any]:
        try:
            return await rt.scheduler.run_job_now(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.delete("/api/cron/{job_id}")
    async def delete_cron(job_id: str) -> dict[str, Any]:
        await rt.scheduler.delete_job(job_id)
        return {"deleted": job_id}

    # ── Settings & Documentation ──────────────────────────────────────────

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        return {
            "config": rt.cfg_mgr.config.model_dump(),
            "secrets": rt.cfg_mgr.get_masked_secrets(),
            "telegram": rt.telegram.status,
            "author": __author__,
            "version": __version__,
        }

    @app.put("/api/settings")
    async def update_settings(req: SettingsUpdateReq) -> dict[str, Any]:
        if req.config:
            rt.cfg_mgr.save_config(req.config)
        if req.secrets:
            rt.cfg_mgr.set_secrets(req.secrets)
        if req.restart_telegram or "TELEGRAM_BOT_TOKEN" in req.secrets:
            await rt.telegram.start()
        return await get_settings()

    @app.get("/api/system/service")
    async def get_system_service() -> dict[str, Any]:
        return {
            **rt.mac_service.status(),
            "voice": rt.voice_transcriber.status(),
            "gmail": {
                "address": rt.cfg_mgr.config.gmail_address,
                "watcher_enabled": rt.cfg_mgr.config.gmail_watcher_enabled,
                "poll_minutes": rt.cfg_mgr.config.gmail_poll_minutes,
                "app_password_configured": bool(rt.cfg_mgr.get_secret("GMAIL_APP_PASSWORD")),
            },
            "google_workspace": rt.google_workspace.status(),
            "microsoft_workspace": rt.microsoft_workspace.status(),
        }

    @app.post("/api/system/launch-agent")
    async def toggle_launch_agent(req: ServiceToggleReq) -> dict[str, Any]:
        return rt.mac_service.set_launch_agent(req.enabled)

    @app.post("/api/system/caffeinate")
    async def toggle_caffeinate(req: ServiceToggleReq) -> dict[str, Any]:
        return rt.mac_service.set_caffeinate(req.enabled)

    @app.post("/api/voice/transcribe")
    async def transcribe_voice(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Empty audio upload.")
        if len(raw) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Audio exceeds 5 MB limit.")
        suffix = Path(file.filename or "audio.webm").suffix or ".webm"
        try:
            text = await rt.voice_transcriber.transcribe_bytes(raw, suffix=suffix)
            return {"text": text}
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/gmail/test")
    async def test_gmail(req: GmailTestReq) -> dict[str, Any]:
        return await rt.gmail_watcher.test_connection(
            address=req.address or None,
            app_password=req.app_password or None,
        )

    @app.get("/api/google/status")
    async def google_status() -> dict[str, Any]:
        return rt.google_workspace.status()

    @app.post("/api/google/import-secret")
    async def google_import_secret(req: PrereqTestReq | None = None) -> dict[str, Any]:
        return rt.google_workspace.import_secret_from_downloads(req.value if req else None)

    @app.get("/api/google/oauth/start")
    async def google_oauth_start(request: Request) -> Any:
        st = rt.google_workspace.status()
        if not st["client_secret_found"]:
            html_body = (
                "<html><body style='font-family:-apple-system,sans-serif;max-width:620px;margin:48px auto;line-height:1.5'>"
                "<h2>Google Workspace OAuth Client Secret Needed</h2>"
                "<p>Download your Desktop OAuth <code>client_secret_*.json</code> from Google Cloud Console into "
                "<code>~/Downloads</code>, then refresh this page.</p>"
                "<ol><li>Enable Gmail, Calendar, Drive, Docs, Sheets &amp; Slides APIs in console.cloud.google.com</li>"
                "<li>Configure OAuth Consent Screen &amp; add <code>your-email@gmail.com</code> as Test user</li>"
                "<li>Create OAuth Client ID (Desktop app) &rarr; Download JSON to Downloads</li></ol>"
                "</body></html>"
            )
            return HTMLResponse(html_body, status_code=400)
        cfg = rt.cfg_mgr.config
        redirect_uri = f"http://{cfg.host}:{cfg.port}/api/google/oauth/callback"
        url = rt.google_workspace.build_auth_url(redirect_uri)
        return RedirectResponse(url)

    @app.get("/api/google/oauth/callback")
    async def google_oauth_callback(code: str = "", state: str = "", error: str = "") -> Any:
        if error:
            safe_error = html.escape(error)
            return HTMLResponse(
                f"<html><body style='font-family:-apple-system,sans-serif;margin:48px'><h2>❌ Google Sign-In Error</h2><p>{safe_error}</p></body></html>",
                status_code=400,
            )
        if not code or not state:
            return HTMLResponse(
                "<html><body style='font-family:-apple-system,sans-serif;margin:48px'><h2>Missing OAuth code/state.</h2></body></html>",
                status_code=400,
            )
        try:
            st = await rt.google_workspace.exchange_code(code, state)
            email_lbl = html.escape(str(st.get("email") or "your Google account"))
            return HTMLResponse(
                f"<html><body style='font-family:-apple-system,sans-serif;max-width:560px;margin:48px auto'>"
                f"<h2>✅ Google Workspace Connected!</h2>"
                f"<p>Authorized <strong>{email_lbl}</strong> for Gmail, Calendar, Drive, Docs, Sheets, and Slides.</p>"
                f"<p>You can close this tab and use Telegram (<code>@ratchet check my google calendar</code> or <code>/google</code>).</p>"
                f"</body></html>"
            )
        except Exception as exc:
            safe_exc = html.escape(str(exc))
            return HTMLResponse(
                f"<html><body style='font-family:-apple-system,sans-serif;margin:48px'><h2>❌ OAuth Failed</h2><p>{safe_exc}</p></body></html>",
                status_code=400,
            )

    @app.get("/api/microsoft/status")
    async def microsoft_status() -> dict[str, Any]:
        return rt.microsoft_workspace.status()

    @app.post("/api/microsoft/config")
    async def microsoft_config(req: MicrosoftConfigReq) -> dict[str, Any]:
        try:
            return rt.microsoft_workspace.save_client_config(
                client_id=req.client_id,
                client_secret=req.client_secret,
                tenant=req.tenant,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/microsoft/oauth/start")
    async def microsoft_oauth_start(account: str = "outlook") -> Any:
        st = rt.microsoft_workspace.status()
        if not st["client_configured"]:
            html_body = (
                "<html><body style='font-family:-apple-system,sans-serif;max-width:620px;margin:48px auto;line-height:1.5'>"
                "<h2>Microsoft Graph OAuth Client Needed (Outlook &amp; UTP)</h2>"
                "<p>Save your free Azure App Registration <strong>Application (client) ID</strong> first:</p>"
                "<ol><li>Go to <code>portal.azure.com</code> &rarr; App registrations &rarr; New registration</li>"
                "<li>Supported account types: <strong>Accounts in any organizational directory and personal Microsoft accounts</strong></li>"
                "<li>Redirect URI (Public client / Web): <code>http://127.0.0.1:8787/api/microsoft/oauth/callback</code></li>"
                "<li>POST <code>{\"client_id\": \"YOUR_CLIENT_ID\"}</code> to <code>http://127.0.0.1:8787/api/microsoft/config</code>, then refresh!</li></ol>"
                "</body></html>"
            )
            return HTMLResponse(html_body, status_code=400)
        cfg = rt.cfg_mgr.config
        redirect_uri = f"http://{cfg.host}:{cfg.port}/api/microsoft/oauth/callback"
        url = rt.microsoft_workspace.build_auth_url(redirect_uri, account=account)
        return RedirectResponse(url)

    @app.get("/api/microsoft/oauth/callback")
    async def microsoft_oauth_callback(code: str = "", state: str = "", error: str = "", error_description: str = "") -> Any:
        if error:
            safe_error = html.escape(error)
            safe_desc = html.escape(error_description)
            return HTMLResponse(
                f"<html><body style='font-family:-apple-system,sans-serif;margin:48px'><h2>❌ Microsoft Sign-In Error</h2><p>{safe_error}: {safe_desc}</p></body></html>",
                status_code=400,
            )
        if not code or not state:
            return HTMLResponse(
                "<html><body style='font-family:-apple-system,sans-serif;margin:48px'><h2>Missing OAuth code/state.</h2></body></html>",
                status_code=400,
            )
        try:
            res = await rt.microsoft_workspace.exchange_code(code, state)
            safe_account = html.escape(str(res["account"]))
            safe_email = html.escape(str(res.get("email") or res["account"]))
            return HTMLResponse(
                f"<html><body style='font-family:-apple-system,sans-serif;max-width:560px;margin:48px auto'>"
                f"<h2>✅ Microsoft Account Connected!</h2>"
                f"<p>Authorized <strong>{safe_email}</strong> under slot <code>{safe_account}</code>.</p>"
                f"<p>Close this tab and test <code>/outlook</code> or <code>@ratchet check my {safe_account} emails</code> in Telegram.</p>"
                f"</body></html>"
            )
        except Exception as exc:
            safe_exc = html.escape(str(exc))
            return HTMLResponse(
                f"<html><body style='font-family:-apple-system,sans-serif;margin:48px'><h2>❌ Microsoft OAuth Failed</h2><p>{safe_exc}</p></body></html>",
                status_code=400,
            )

    @app.get("/api/docs/{slug}")
    async def get_doc(slug: str) -> dict[str, Any]:
        root = get_repo_root()
        doc_map = {
            "readme": root / "README.md",
            "prerequisites": root / "docs" / "PREREQUISITES.md",
            "user-guide": root / "docs" / "USER_GUIDE.md",
            "custom-tools": root / "docs" / "CUSTOM_TOOLS_AND_SKILLS_GUIDE.md",
            "security-posture": root / "docs" / "SECURITY_POSTURE_ASSESSMENT.md",
        }
        path = doc_map.get(slug)
        if not path or not path.exists():
            raise HTTPException(status_code=404, detail="Documentation page not found")
        return {"slug": slug, "title": path.name, "content": path.read_text(encoding="utf-8")}

    # ── Collaborative Workspaces & Multi-Mate Threads ─────────────────────

    @app.get("/api/workspaces")
    async def list_workspaces() -> dict[str, Any]:
        return {"workspaces": await rt.workspaces.list_workspaces()}

    @app.post("/api/workspaces")
    async def create_workspace(req: WorkspaceCreateReq) -> dict[str, Any]:
        return await rt.workspaces.create_workspace(
            name=req.name,
            icon=req.icon,
            description=req.description,
            brief=req.brief,
            default_bot_id=req.default_bot_id,
            bot_ids=req.bot_ids,
        )

    @app.get("/api/workspaces/{ws_id}")
    async def get_workspace(ws_id: str) -> dict[str, Any]:
        ws = await rt.workspaces.get_workspace(ws_id)
        if not ws:
            raise HTTPException(status_code=404, detail="Workspace not found")
        return ws

    @app.put("/api/workspaces/{ws_id}")
    async def update_workspace(ws_id: str, req: WorkspaceUpdateReq) -> dict[str, Any]:
        patch = {k: v for k, v in req.model_dump().items() if v is not None}
        ws = await rt.workspaces.update_workspace(ws_id, patch)
        if not ws:
            raise HTTPException(status_code=404, detail="Workspace not found")
        return ws

    @app.delete("/api/workspaces/{ws_id}")
    async def delete_workspace(ws_id: str) -> dict[str, Any]:
        if not await rt.workspaces.delete_workspace(ws_id):
            raise HTTPException(status_code=404, detail="Workspace not found")
        return {"deleted": ws_id}

    @app.post("/api/workspaces/{ws_id}/folders")
    async def create_folder(ws_id: str, req: FolderReq) -> dict[str, Any]:
        if not await rt.workspaces.get_workspace(ws_id):
            raise HTTPException(status_code=404, detail="Workspace not found")
        return await rt.workspaces.create_folder(ws_id, req.name, sort_order=req.sort_order)

    @app.put("/api/folders/{folder_id}")
    async def rename_folder(folder_id: str, req: FolderReq) -> dict[str, Any]:
        fld = await rt.workspaces.rename_folder(folder_id, req.name)
        if not fld:
            raise HTTPException(status_code=404, detail="Folder not found")
        return fld

    @app.delete("/api/folders/{folder_id}")
    async def delete_folder(folder_id: str) -> dict[str, Any]:
        if not await rt.workspaces.delete_folder(folder_id):
            raise HTTPException(status_code=404, detail="Folder not found")
        return {"deleted": folder_id}

    @app.get("/api/workspaces/{ws_id}/threads")
    async def list_threads(ws_id: str) -> dict[str, Any]:
        return {"threads": await rt.workspaces.list_threads(ws_id)}

    @app.post("/api/workspaces/{ws_id}/threads")
    async def create_thread(ws_id: str, req: ThreadCreateReq) -> dict[str, Any]:
        if not await rt.workspaces.get_workspace(ws_id):
            raise HTTPException(status_code=404, detail="Workspace not found")
        return await rt.workspaces.create_thread(ws_id, title=req.title, folder_id=req.folder_id)

    @app.put("/api/threads/{thread_id}")
    async def update_thread(thread_id: str, req: ThreadUpdateReq) -> dict[str, Any]:
        patch = {k: v for k, v in req.model_dump().items() if v is not None}
        thr = await rt.workspaces.update_thread(thread_id, patch)
        if not thr:
            raise HTTPException(status_code=404, detail="Thread not found")
        return thr

    @app.delete("/api/threads/{thread_id}")
    async def delete_thread(thread_id: str) -> dict[str, Any]:
        if not await rt.workspaces.delete_thread(thread_id):
            raise HTTPException(status_code=404, detail="Thread not found")
        return {"deleted": thread_id}

    @app.get("/api/threads/{thread_id}/messages")
    async def list_thread_messages(thread_id: str) -> dict[str, Any]:
        return {"messages": await rt.workspaces.list_messages(thread_id)}

    @app.post("/api/threads/{thread_id}/messages")
    async def send_thread_message(thread_id: str, req: WorkspaceMessageReq) -> dict[str, Any]:
        try:
            return await rt.workspaces.send_message(
                thread_id=thread_id,
                content=req.content,
                policy_override=req.policy_override,
                max_handoffs=req.max_handoffs,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # ── Knowledge Base (RAG + Citations) ──────────────────────────────────

    @app.get("/api/knowledge")
    async def list_knowledge(
        scope_type: str | None = None,
        scope_id: str | None = None,
        include_global: bool = False,
    ) -> dict[str, Any]:
        return {
            "docs": await rt.knowledge.list_docs(
                scope_type=scope_type, scope_id=scope_id, include_global=include_global
            )
        }

    @app.post("/api/knowledge/upload")
    async def upload_knowledge(
        scope_type: str = Form("workspace"),
        scope_id: str = Form(...),
        title: str = Form(""),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        raw = await file.read()
        if len(raw) > MAX_KB_FILE_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds {MAX_KB_FILE_BYTES // (1024 * 1024)} MB limit.",
            )
        try:
            return await rt.knowledge.ingest_bytes(
                scope_type=scope_type,
                scope_id=scope_id,
                filename=file.filename or "upload.txt",
                raw_bytes=raw,
                title=title,
                mime_type=file.content_type or "",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/knowledge/note")
    async def add_knowledge_note(req: KnowledgeNoteReq) -> dict[str, Any]:
        try:
            return await rt.knowledge.ingest_note(
                scope_type=req.scope_type,
                scope_id=req.scope_id,
                title=req.title,
                content=req.content,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/knowledge/import-gdrive")
    async def import_knowledge_gdrive(req: KnowledgeDriveImportReq) -> dict[str, Any]:
        try:
            return await rt.knowledge.ingest_gdrive_file(
                scope_type=req.scope_type,
                scope_id=req.scope_id,
                file_id=req.file_id,
                title=req.title,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    @app.get("/api/knowledge/search")
    async def search_knowledge(
        query: str,
        workspace_id: str = "",
        bot_id: str = "",
        limit: int = 6,
        include_global: bool = True,
    ) -> dict[str, Any]:
        hits = await rt.knowledge.search(
            query=query,
            workspace_id=workspace_id,
            bot_id=bot_id,
            limit=limit,
            include_global=include_global,
        )
        return {"hits": hits}

    @app.patch("/api/knowledge/{doc_id}")
    async def toggle_knowledge_doc(doc_id: str, req: KnowledgeToggleReq) -> dict[str, Any]:
        doc = await rt.knowledge.toggle_doc(doc_id, req.enabled)
        if not doc:
            raise HTTPException(status_code=404, detail="Knowledge doc not found")
        return doc

    @app.delete("/api/knowledge/{doc_id}")
    async def delete_knowledge_doc(doc_id: str) -> dict[str, Any]:
        if not await rt.knowledge.delete_doc(doc_id):
            raise HTTPException(status_code=404, detail="Knowledge doc not found")
        return {"deleted": doc_id}

    # ── Static Frontend SPA Mount ─────────────────────────────────────────
    dist_dir = get_repo_root() / "frontend" / "dist"
    if dist_dir.is_dir():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str) -> Any:
            if full_path.startswith(("api/", "ws")):
                raise HTTPException(status_code=404, detail="Not found")
            dist_root = dist_dir.resolve()
            if ".." in full_path.replace("\\", "/").split("/"):
                raise HTTPException(status_code=403, detail="Forbidden path")
            candidate = (dist_root / full_path).resolve()
            if candidate != dist_root and dist_root not in candidate.parents:
                raise HTTPException(status_code=403, detail="Forbidden path")
            if full_path and dist_root in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(
                dist_root / "index.html",
                headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
            )

    return app
