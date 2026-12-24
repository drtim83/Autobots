"""Configuration and secrets management for Autobots."""

from __future__ import annotations

import json
import os
import ssl
from pathlib import Path
from typing import Any

import certifi
from pydantic import BaseModel, Field


CA_ENV_KEYS = (
    "SSL_CERT_FILE",
    "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE",
    "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH",
    "AWS_CA_BUNDLE",
    "PIP_CERT",
)


def sanitize_ssl_env() -> None:
    """Remove missing/stale CA bundle env paths and ensure SSL_CERT_FILE points to certifi."""
    for key in CA_ENV_KEYS:
        val = os.environ.get(key)
        if val and not Path(val).expanduser().is_file():
            os.environ.pop(key, None)
    if not os.environ.get("SSL_CERT_FILE"):
        os.environ["SSL_CERT_FILE"] = certifi.where()


def get_ssl_context() -> ssl.SSLContext:
    """Return an SSLContext honoring a valid SSL_CERT_FILE or falling back to certifi."""
    sanitize_ssl_env()
    return ssl.create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or certifi.where())


def get_autobots_home() -> Path:
    """Return the Autobots runtime data directory (defaults to ~/.autobots)."""
    env_home = os.environ.get("AUTOBOTS_HOME")
    base = Path(env_home).expanduser() if env_home else Path.home() / ".autobots"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_repo_root() -> Path:
    """Return the Autobots source/bundle root directory."""
    env_root = os.environ.get("AUTOBOTS_ROOT")
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parents[2]


class MCPServerConfig(BaseModel):
    """Manually configured Streamable HTTP MCP server entry."""

    name: str
    url: str
    enabled: bool = True
    headers: dict[str, str] = Field(default_factory=dict)


class AppConfig(BaseModel):
    """Persisted non-secret application settings in config.json."""

    host: str = "127.0.0.1"
    port: int = 8787
    llama_host: str = "127.0.0.1"
    llama_port: int = 8080
    llama_binary: str = ""
    llama_ctx_size: int = 8192
    llama_gpu_layers: int = 99
    default_local_model: str = ""
    default_gemini_flash: str = "gemini-3.5-flash-lite"
    default_gemini_pro: str = "gemini-3.5-flash-lite"
    lock_local_llm: bool = False
    local_thinking_enabled: bool = False
    default_bot_id: str = "optimus"
    telegram_allowed_user_ids: list[int] = Field(default_factory=list)
    telegram_pairing_code: str = ""
    telegram_topic_map: dict[str, str] = Field(default_factory=dict)
    allowed_workspace_roots: list[str] = Field(default_factory=list)
    extra_model_dirs: list[str] = Field(default_factory=list)
    trusted_custom_tools: list[str] = Field(default_factory=list)
    mcp_servers: list[MCPServerConfig] = Field(default_factory=list)
    setup_completed: bool = False
    keep_mac_awake: bool = False
    gmail_address: str = ""
    gmail_watcher_enabled: bool = False
    gmail_poll_minutes: int = 15
    whisper_model_path: str = ""


class ConfigManager:
    """Loads and persists config.json and 0600 .env secrets safely."""

    SECRET_KEYS = ("GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "GMAIL_APP_PASSWORD")

    def __init__(self, home: Path | None = None) -> None:
        sanitize_ssl_env()
        self.home = home or get_autobots_home()
        self.config_path = self.home / "config.json"
        self.env_path = self.home / ".env"
        self.models_dir = self.home / "models"
        self.bots_dir = self.home / "bots"
        self.custom_dir = self.home / "custom"
        self.library_dir = self.home / "library"
        self.logs_dir = self.home / "logs"
        for d in (
            self.home,
            self.models_dir,
            self.bots_dir,
            self.custom_dir / "skills",
            self.custom_dir / "tools",
            self.library_dir / "skills",
            self.logs_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
        self._config = self._load_config()

    def _load_config(self) -> AppConfig:
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                cfg = AppConfig(**raw)
            except Exception:
                cfg = AppConfig()
        else:
            cfg = AppConfig()
        # Migrate retired 2.5 defaults to active 3.5-flash-lite
        retired = {"gemini-2.5-flash", "gemini-2.5-pro"}
        if cfg.default_gemini_flash in retired:
            cfg.default_gemini_flash = "gemini-3.5-flash-lite"
        if cfg.default_gemini_pro in retired:
            cfg.default_gemini_pro = "gemini-3.5-flash-lite"
        if not cfg.allowed_workspace_roots:
            cfg.allowed_workspace_roots = [
                str(self.home),
                str(Path.home() / "Documents"),
                str(get_repo_root()),
            ]
        return cfg

    @property
    def config(self) -> AppConfig:
        return self._config

    def save_config(self, updates: dict[str, Any] | AppConfig | None = None) -> AppConfig:
        if isinstance(updates, AppConfig):
            self._config = updates
        elif isinstance(updates, dict):
            data = self._config.model_dump()
            data.update({k: v for k, v in updates.items() if v is not None})
            self._config = AppConfig(**data)
        self.config_path.write_text(
            json.dumps(self._config.model_dump(), indent=2), encoding="utf-8"
        )
        return self._config

    def _read_env_dict(self) -> dict[str, str]:
        result: dict[str, str] = {}
        if not self.env_path.exists():
            return result
        for line in self.env_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            val = v.strip().strip('"').strip("'")
            result[k.strip()] = val
        return result

    def _write_env_dict(self, data: dict[str, str]) -> None:
        lines = [
            "# Autobots local secrets (chmod 0600 — never commit to git)",
            *[f'{k}="{v}"' for k, v in sorted(data.items()) if v],
        ]
        self.env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            os.chmod(self.env_path, 0o600)
        except OSError:
            pass

    def get_secret(self, key: str) -> str:
        env_map = self._read_env_dict()
        if key in env_map and env_map[key]:
            return env_map[key]
        return os.environ.get(key, "")

    def set_secrets(self, secrets: dict[str, str]) -> None:
        env_map = self._read_env_dict()
        for k, v in secrets.items():
            clean_key = k.strip()
            if not clean_key:
                continue
            if v is None:
                continue
            val = v.strip()
            if val:
                env_map[clean_key] = val
            elif clean_key in env_map:
                del env_map[clean_key]
        self._write_env_dict(env_map)

    def get_masked_secrets(self) -> dict[str, dict[str, Any]]:
        env_map = self._read_env_dict()
        keys = set(self.SECRET_KEYS) | {
            k for k in env_map.keys() if k.startswith("TELEGRAM_BOT_TOKEN_")
        }
        masked: dict[str, dict[str, Any]] = {}
        for k in sorted(keys):
            val = env_map.get(k) or os.environ.get(k, "")
            if not val:
                masked[k] = {"configured": False, "preview": ""}
            elif len(val) <= 8:
                masked[k] = {"configured": True, "preview": "****"}
            else:
                masked[k] = {
                    "configured": True,
                    "preview": f"{val[:4]}…{val[-4:]}",
                }
        return masked

    def mask_value(self, val: str) -> str:
        if not val:
            return ""
        return "****" if len(val) <= 8 else f"{val[:4]}…{val[-4:]}"
