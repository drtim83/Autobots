"""macOS LaunchAgent (start-at-login) and caffeinate (keep-awake) management."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from .config import ConfigManager, get_repo_root


class MacServiceManager:
    """Manages ~/Library/LaunchAgents plist and macOS caffeinate keep-awake process."""

    LAUNCHD_LABEL = "com.drtim83.autobots"

    def __init__(self, cfg_mgr: ConfigManager, plist_path: Path | None = None) -> None:
        self.cfg_mgr = cfg_mgr
        self.plist_path = plist_path or (
            Path.home() / "Library" / "LaunchAgents" / f"{self.LAUNCHD_LABEL}.plist"
        )
        self._caffeinate_proc: subprocess.Popen[bytes] | None = None

    def _resolve_runtime_paths(self) -> tuple[str, str, str]:
        managed_python = self.cfg_mgr.home / ".venv" / "bin" / "python"
        repo_python = get_repo_root() / ".venv" / "bin" / "python"
        if managed_python.is_file():
            python_exec = str(managed_python)
        elif repo_python.is_file():
            python_exec = str(repo_python)
        else:
            python_exec = "/usr/bin/python3"

        runtime_root = self.cfg_mgr.home / "runtime"
        app_resources = Path("/Applications/Autobots.app/Contents/Resources")
        if (runtime_root / "backend" / "autobots").is_dir():
            root_path = str(runtime_root)
        elif (app_resources / "backend" / "autobots").is_dir():
            root_path = str(app_resources)
        else:
            root_path = str(get_repo_root())
        python_path = str(Path(root_path) / "backend")
        return python_exec, root_path, python_path

    def build_launch_agent_plist(self) -> str:
        python_exec, root_path, python_path = self._resolve_runtime_paths()
        log_path = str(self.cfg_mgr.logs_dir / "launchd.log")
        cfg = self.cfg_mgr.config
        env_map = {
            "AUTOBOTS_HOME": str(self.cfg_mgr.home),
            "AUTOBOTS_ROOT": root_path,
            "PYTHONPATH": python_path,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        }
        env_xml = "\n".join(
            f"        <key>{escape(k)}</key>\n        <string>{escape(v)}</string>"
            for k, v in env_map.items()
        )
        args = [
            python_exec,
            "-B",
            "-m",
            "uvicorn",
            "autobots.server:create_app",
            "--factory",
            "--host",
            cfg.host or "127.0.0.1",
            "--port",
            str(cfg.port or 8787),
        ]
        args_xml = "\n".join(f"        <string>{escape(a)}</string>" for a in args)
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n'
            "<dict>\n"
            "    <key>Label</key>\n"
            f"    <string>{escape(self.LAUNCHD_LABEL)}</string>\n"
            "    <key>ProgramArguments</key>\n"
            "    <array>\n"
            f"{args_xml}\n"
            "    </array>\n"
            "    <key>EnvironmentVariables</key>\n"
            "    <dict>\n"
            f"{env_xml}\n"
            "    </dict>\n"
            "    <key>RunAtLoad</key>\n"
            "    <true/>\n"
            "    <key>KeepAlive</key>\n"
            "    <true/>\n"
            "    <key>StandardOutPath</key>\n"
            f"    <string>{escape(log_path)}</string>\n"
            "    <key>StandardErrorPath</key>\n"
            f"    <string>{escape(log_path)}</string>\n"
            "</dict>\n"
            "</plist>\n"
        )

    def get_launch_agent_status(self) -> dict[str, Any]:
        if sys.platform != "darwin":
            return {
                "supported": False,
                "installed": False,
                "loaded": False,
                "plist_path": "",
                "label": self.LAUNCHD_LABEL,
            }
        installed = self.plist_path.is_file()
        loaded = False
        try:
            uid = os.getuid()
            res = subprocess.run(
                ["launchctl", "print", f"gui/{uid}/{self.LAUNCHD_LABEL}"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            loaded = res.returncode == 0
        except Exception:
            loaded = False
        return {
            "supported": True,
            "installed": installed,
            "loaded": loaded,
            "plist_path": str(self.plist_path),
            "label": self.LAUNCHD_LABEL,
        }

    def set_launch_agent(self, enabled: bool) -> dict[str, Any]:
        if sys.platform != "darwin":
            st = self.get_launch_agent_status()
            st["warning"] = "LaunchAgent is only supported on macOS."
            return st
        uid = os.getuid()
        domain_target = f"gui/{uid}/{self.LAUNCHD_LABEL}"
        if enabled:
            self.plist_path.parent.mkdir(parents=True, exist_ok=True)
            self.plist_path.write_text(self.build_launch_agent_plist(), encoding="utf-8")
            subprocess.run(["launchctl", "bootout", domain_target], capture_output=True, timeout=5)
            boot = subprocess.run(
                ["launchctl", "bootstrap", f"gui/{uid}", str(self.plist_path)],
                capture_output=True,
                text=True,
                timeout=5,
            )
            st = self.get_launch_agent_status()
            if boot.returncode != 0 and not st["loaded"]:
                st["warning"] = (boot.stderr or boot.stdout).strip()
            return st

        subprocess.run(["launchctl", "bootout", domain_target], capture_output=True, timeout=5)
        if self.plist_path.exists():
            self.plist_path.unlink()
        return self.get_launch_agent_status()

    def _is_caffeinate_running(self) -> bool:
        return self._caffeinate_proc is not None and self._caffeinate_proc.poll() is None

    def set_caffeinate(self, enabled: bool) -> dict[str, Any]:
        if sys.platform != "darwin":
            return {
                "supported": False,
                "running": False,
                "pid": None,
                "keep_mac_awake": False,
                "warning": "caffeinate is only supported on macOS.",
            }
        self.cfg_mgr.save_config({"keep_mac_awake": bool(enabled)})
        if enabled:
            if not self._is_caffeinate_running():
                try:
                    self._caffeinate_proc = subprocess.Popen(
                        ["caffeinate", "-s", "-i"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except Exception as exc:
                    return {
                        "running": False,
                        "pid": None,
                        "keep_mac_awake": True,
                        "error": str(exc),
                    }
        else:
            self.shutdown()
        return self.get_caffeinate_status()

    def get_caffeinate_status(self) -> dict[str, Any]:
        if sys.platform != "darwin":
            return {
                "supported": False,
                "running": False,
                "pid": None,
                "keep_mac_awake": False,
            }
        running = self._is_caffeinate_running()
        return {
            "supported": True,
            "running": running,
            "pid": self._caffeinate_proc.pid if running and self._caffeinate_proc else None,
            "keep_mac_awake": bool(self.cfg_mgr.config.keep_mac_awake),
        }

    def status(self) -> dict[str, Any]:
        return {
            "launch_agent": self.get_launch_agent_status(),
            "caffeinate": self.get_caffeinate_status(),
        }

    def shutdown(self) -> None:
        if self._is_caffeinate_running() and self._caffeinate_proc is not None:
            try:
                self._caffeinate_proc.terminate()
                self._caffeinate_proc.wait(timeout=2)
            except Exception:
                try:
                    self._caffeinate_proc.kill()
                except Exception:
                    pass
        self._caffeinate_proc = None
