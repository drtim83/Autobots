"""Safe Self-Upgrade manager for @wheeljack: backup, diff preview, verify, restart & auto-rollback."""

from __future__ import annotations

import difflib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import ConfigManager, get_repo_root

BLOCKED_FILENAMES = (".env", "secret", "token", "key", "pass", "cred", ".db", ".sqlite", ".keychain")
MAX_FILE_BYTES = 512 * 1024


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _snapshot_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def _health_ok(url: str, timeout_s: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            return 200 <= getattr(resp, "status", 0) < 300
    except Exception:
        return False


def _restore_manifest(snapshot_dir: Path) -> list[str]:
    manifest_path = snapshot_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Snapshot manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    restored: list[str] = []
    for entry in manifest.get("files") or []:
        target = Path(str(entry["path"]))
        existed = bool(entry.get("existed", True))
        backup_file = str(entry.get("backup_file") or "")
        if not existed:
            if target.exists():
                target.unlink()
            restored.append(f"deleted:{target}")
        else:
            src = snapshot_dir / backup_file
            if not src.is_file():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
            restored.append(str(target))
    return restored


def run_watchdog_once(
    snapshot_dir: Path,
    health_url: str,
    restart_cmd: list[str],
    timeout_s: float = 20.0,
    poll_interval_s: float = 1.5,
    log_path: Path | None = None,
) -> dict[str, Any]:
    """Restart Autobots service, poll healthcheck, and auto-rollback + restart on failure."""

    def _append_log(msg: str) -> None:
        if log_path is None:
            return
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"[{_utc_now()}] {msg}\n")
        except OSError:
            pass

    def _exec_restart() -> tuple[int, str]:
        try:
            proc = subprocess.run(
                restart_cmd,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            detail = (proc.stderr or proc.stdout or "").strip()[:400]
            return proc.returncode, detail
        except Exception as exc:
            return 1, str(exc)

    def _wait_healthy(limit_s: float) -> bool:
        deadline = time.monotonic() + max(0.2, limit_s)
        while time.monotonic() < deadline:
            if _health_ok(health_url, timeout_s=min(2.5, max(0.5, limit_s))):
                return True
            time.sleep(max(0.05, poll_interval_s))
        return _health_ok(health_url, timeout_s=1.0)

    rc, err_detail = _exec_restart()
    _append_log(f"restart rc={rc} cmd={restart_cmd} detail={err_detail}")
    healthy = rc == 0 and _wait_healthy(timeout_s)

    if healthy:
        result = {
            "status": "verified",
            "rolled_back": False,
            "health_url": health_url,
            "checked_at": _utc_now(),
        }
        (snapshot_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        _append_log(f"watchdog verified snapshot={snapshot_dir.name}")
        return result

    reason = f"restart failed (rc={rc}): {err_detail}" if rc != 0 else f"healthcheck failed after {timeout_s}s at {health_url}"
    restored = _restore_manifest(snapshot_dir)
    rec_rc, rec_detail = _exec_restart()
    recovery_ok = rec_rc == 0 and _wait_healthy(timeout_s)
    result = {
        "status": "rolled_back",
        "rolled_back": True,
        "error": reason,
        "restored_files": restored,
        "recovery_ok": recovery_ok,
        "recovery_detail": rec_detail,
        "checked_at": _utc_now(),
    }
    (snapshot_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    _append_log(f"watchdog rolled_back snapshot={snapshot_dir.name} reason={reason} recovery_ok={recovery_ok}")
    return result


class SelfUpgradeManager:
    """Manages jailed, backed-up, verified code upgrades with approval-gated restart & rollback."""

    def __init__(self, cfg_mgr: ConfigManager, repo_root: Path | None = None) -> None:
        self.cfg_mgr = cfg_mgr
        self.repo_root = (repo_root or get_repo_root()).resolve()
        self.backups_dir = self.cfg_mgr.home / "backups" / "self_upgrade"
        self.log_path = self.cfg_mgr.logs_dir / "self_upgrade.log"

    def allowed_roots(self) -> list[Path]:
        return [
            (self.repo_root / "backend" / "autobots").resolve(),
            (self.repo_root / "tests").resolve(),
            (self.cfg_mgr.home / "custom" / "tools").resolve(),
        ]

    def _resolve_code_path(self, raw_path: str) -> Path:
        raw = (raw_path or "").strip()
        if not raw:
            raise ValueError("Empty file path.")
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = self.repo_root / candidate
        resolved = candidate.resolve()

        name_low = resolved.name.lower()
        if any(tok in name_low for tok in BLOCKED_FILENAMES):
            raise PermissionError(f"Blocked sensitive/non-code filename '{resolved.name}'.")

        roots = self.allowed_roots()
        if not any(resolved == root or root in resolved.parents for root in roots):
            allowed_str = ", ".join(str(r) for r in roots)
            raise PermissionError(
                f"Path '{resolved}' is outside allowed self-upgrade code roots ({allowed_str})."
            )
        return resolved

    def _default_health_url(self) -> str:
        port = int(self.cfg_mgr.config.port or 8787)
        return f"http://127.0.0.1:{port}/api/health"

    def _list_snapshots(self, limit: int = 10) -> list[dict[str, Any]]:
        if not self.backups_dir.is_dir():
            return []
        snaps: list[dict[str, Any]] = []
        for d in sorted(self.backups_dir.iterdir(), reverse=True):
            mp = d / "manifest.json"
            if not d.is_dir() or not mp.is_file():
                continue
            try:
                m = json.loads(mp.read_text(encoding="utf-8"))
                rp = d / "result.json"
                if rp.is_file():
                    m["watchdog_result"] = json.loads(rp.read_text(encoding="utf-8"))
                snaps.append(
                    {
                        "snapshot_id": m.get("snapshot_id", d.name),
                        "created_at": m.get("created_at", ""),
                        "reason": m.get("reason", ""),
                        "file_count": len(m.get("files") or []),
                        "verified": m.get("verified"),
                        "watchdog_result": m.get("watchdog_result"),
                    }
                )
            except Exception:
                continue
            if len(snaps) >= limit:
                break
        return snaps

    def _resolve_snapshot_dir(self, snapshot_id: str = "") -> Path:
        if not self.backups_dir.is_dir():
            raise FileNotFoundError("No self-upgrade snapshots found.")
        sid = (snapshot_id or "").strip()
        if sid:
            safe_id = Path(sid).name
            sdir = (self.backups_dir / safe_id).resolve()
            if not sdir.is_dir() or self.backups_dir.resolve() not in sdir.parents:
                raise FileNotFoundError(f"Snapshot '{sid}' not found.")
            return sdir
        for d in sorted(self.backups_dir.iterdir(), reverse=True):
            if d.is_dir() and (d / "manifest.json").is_file():
                return d
        raise FileNotFoundError("No self-upgrade snapshots found.")

    def status(self) -> dict[str, Any]:
        hurl = self._default_health_url()
        return {
            "repo_root": str(self.repo_root),
            "allowed_roots": [str(r) for r in self.allowed_roots()],
            "health_url": hurl,
            "health_ok": _health_ok(hurl, timeout_s=2.0),
            "snapshots": self._list_snapshots(limit=10),
        }

    def preview_changes(self, edits: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
        if not isinstance(edits, list) or not edits:
            raise ValueError("Provide a non-empty list of edits.")
        prepared: list[dict[str, Any]] = []
        diffs: list[str] = []
        for idx, ed in enumerate(edits):
            if not isinstance(ed, dict):
                raise ValueError(f"Edit #{idx + 1} must be an object.")
            target_path = self._resolve_code_path(str(ed.get("path") or ""))
            existed = target_path.is_file()
            old_text = target_path.read_text(encoding="utf-8") if existed else ""

            if ed.get("content") is not None:
                new_text = str(ed["content"])
            elif ed.get("target") is not None and ed.get("replacement") is not None:
                if not existed:
                    raise FileNotFoundError(f"Cannot patch missing file: {target_path}")
                needle = str(ed["target"])
                if not needle or needle not in old_text:
                    raise ValueError(f"Target snippet not found in {target_path}.")
                new_text = old_text.replace(needle, str(ed["replacement"]), 1)
            else:
                raise ValueError(f"Edit #{idx + 1} requires either 'content' or 'target'+'replacement'.")

            if len(new_text.encode("utf-8")) > MAX_FILE_BYTES:
                raise ValueError(f"Updated file exceeds {MAX_FILE_BYTES // 1024} KB limit: {target_path}")

            rel_label = str(target_path)
            diff_lines = list(
                difflib.unified_diff(
                    old_text.splitlines(keepends=True),
                    new_text.splitlines(keepends=True),
                    fromfile=f"a/{target_path.name}",
                    tofile=f"b/{target_path.name}",
                    n=2,
                )
            )
            diffs.append(f"--- {rel_label}\n" + "".join(diff_lines)[:2000])
            prepared.append(
                {
                    "path": target_path,
                    "existed": existed,
                    "old_text": old_text,
                    "new_text": new_text,
                }
            )
        return prepared, "\n\n".join(diffs)[:6000]

    def verify(
        self,
        paths: list[str] | None = None,
        run_tests: bool = False,
        test_target: str = "",
    ) -> dict[str, Any]:
        py_files: list[Path] = []
        if paths:
            for p in paths:
                rp = self._resolve_code_path(str(p))
                if rp.is_file() and rp.suffix == ".py":
                    py_files.append(rp)
        else:
            for root in (self.repo_root / "backend" / "autobots", self.cfg_mgr.home / "custom" / "tools"):
                if root.is_dir():
                    py_files.extend(sorted(root.rglob("*.py")))

        compile_errors: list[str] = []
        if py_files:
            proc = subprocess.run(
                [sys.executable, "-m", "py_compile", *[str(f) for f in py_files]],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode != 0:
                compile_errors.append((proc.stderr or proc.stdout or "py_compile failed").strip()[:1000])

        out: dict[str, Any] = {
            "compiled_count": len(py_files),
            "compile_ok": len(compile_errors) == 0,
            "compile_errors": compile_errors,
            "tests_ok": None,
            "tests_output": "",
        }
        if not run_tests or compile_errors:
            return out

        probe = subprocess.run(
            [sys.executable, "-m", "pytest", "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if probe.returncode != 0:
            out["pytest_skipped"] = "pytest not installed in runtime venv"
            return out

        target_arg = str(test_target or "tests/test_workspaces_knowledge.py").strip()
        target_path = self._resolve_code_path(target_arg)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(self.repo_root / "backend")
        tproc = subprocess.run(
            [sys.executable, "-m", "pytest", str(target_path), "-q"],
            cwd=str(self.repo_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        out["tests_ok"] = tproc.returncode == 0
        out["tests_output"] = ((tproc.stdout or "") + "\n" + (tproc.stderr or "")).strip()[:2000]
        return out

    def apply_with_backup(
        self,
        edits: list[dict[str, Any]],
        reason: str = "",
        run_tests: bool = True,
        test_target: str = "",
        rollback_on_test_fail: bool = True,
    ) -> dict[str, Any]:
        prepared, diff_preview = self.preview_changes(edits)
        snapshot_id = f"upg_{_snapshot_stamp()}_{uuid.uuid4().hex[:6]}"
        snap_dir = self.backups_dir / snapshot_id
        files_dir = snap_dir / "files"
        files_dir.mkdir(parents=True, exist_ok=True)

        manifest_files: list[dict[str, Any]] = []
        for idx, item in enumerate(prepared):
            tp: Path = item["path"]
            rel_backup = f"files/{idx}"
            if item["existed"]:
                shutil.copy2(tp, snap_dir / rel_backup)
            manifest_files.append(
                {
                    "path": str(tp),
                    "backup_file": rel_backup if item["existed"] else "",
                    "existed": item["existed"],
                }
            )

        manifest = {
            "snapshot_id": snapshot_id,
            "created_at": _utc_now(),
            "reason": (reason or "self-upgrade").strip(),
            "files": manifest_files,
            "diff_preview": diff_preview,
            "verified": False,
        }
        (snap_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        modified_paths: list[str] = []
        for item in prepared:
            tp = item["path"]
            tp.parent.mkdir(parents=True, exist_ok=True)
            tp.write_text(item["new_text"], encoding="utf-8")
            modified_paths.append(str(tp))

        py_paths = [p for p in modified_paths if p.endswith(".py")]
        verify_res = self.verify(paths=py_paths, run_tests=run_tests, test_target=test_target)
        failed_compile = not verify_res.get("compile_ok", False)
        failed_tests = rollback_on_test_fail and verify_res.get("tests_ok") is False

        if failed_compile or failed_tests:
            restored = _restore_manifest(snap_dir)
            err_msg = (
                "py_compile failed" if failed_compile else "pytest failed"
            )
            return {
                "ok": False,
                "rolled_back": True,
                "snapshot_id": snapshot_id,
                "error": err_msg,
                "restored_files": restored,
                "verify": verify_res,
            }

        manifest["verified"] = True
        manifest["verify"] = verify_res
        (snap_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return {
            "ok": True,
            "rolled_back": False,
            "snapshot_id": snapshot_id,
            "files": modified_paths,
            "diff": diff_preview,
            "verify": verify_res,
        }

    def restore_snapshot(self, snapshot_id: str = "") -> dict[str, Any]:
        snap_dir = self._resolve_snapshot_dir(snapshot_id)
        restored = _restore_manifest(snap_dir)
        return {
            "ok": True,
            "snapshot_id": snap_dir.name,
            "restored_files": restored,
        }

    def schedule_restart_with_watchdog(
        self,
        snapshot_id: str = "",
        health_url: str = "",
        restart_cmd: list[str] | None = None,
    ) -> dict[str, Any]:
        snap_dir = self._resolve_snapshot_dir(snapshot_id)
        sid = snap_dir.name
        hurl = health_url or self._default_health_url()
        if restart_cmd is None:
            if platform.system().lower() == "linux" and shutil.which("systemctl"):
                restart_cmd = ["sudo", "-n", "systemctl", "restart", "autobots"]
            else:
                return {
                    "ok": False,
                    "snapshot_id": sid,
                    "watchdog_launched": False,
                    "error": "Automatic service restart is only configured on Linux systemd hosts (autobots.service). Restart manually on macOS.",
                }

        backend_path = str(self.repo_root / "backend")
        watchdog_path = snap_dir / "watchdog.py"
        watchdog_code = (
            "import sys, time\n"
            "from pathlib import Path\n"
            f"sys.path.insert(0, {backend_path!r})\n"
            "from autobots.self_upgrade import run_watchdog_once\n"
            "time.sleep(1.5)\n"
            "run_watchdog_once(\n"
            f"    snapshot_dir=Path({str(snap_dir)!r}),\n"
            f"    health_url={hurl!r},\n"
            f"    restart_cmd={restart_cmd!r},\n"
            "    timeout_s=20.0,\n"
            "    poll_interval_s=1.5,\n"
            f"    log_path=Path({str(self.log_path)!r}),\n"
            ")\n"
        )
        watchdog_path.write_text(watchdog_code, encoding="utf-8")

        short_id = sid.replace("_", "-")[-18:]
        if platform.system().lower() == "linux" and shutil.which("systemd-run"):
            unit_name = f"autobots-upgrade-{short_id}"
            proc = subprocess.run(
                [
                    "sudo",
                    "-n",
                    "systemd-run",
                    f"--unit={unit_name}",
                    "--collect",
                    sys.executable,
                    str(watchdog_path),
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0:
                return {
                    "ok": True,
                    "snapshot_id": sid,
                    "watchdog_launched": True,
                    "mode": "systemd-run",
                    "unit": unit_name,
                    "health_url": hurl,
                }

        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as log_fh:
            subprocess.Popen(
                [sys.executable, str(watchdog_path)],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=log_fh,
            )
        return {
            "ok": True,
            "snapshot_id": sid,
            "watchdog_launched": True,
            "mode": "detached-popen",
            "health_url": hurl,
        }
