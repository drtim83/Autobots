"""Regression tests for pre-install bug sweep fixes."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from autobots.config import ConfigManager
from autobots.custom_studio import CustomStudioManager, generate_tool_code
from autobots.library.curated_skills import CuratedSkillManager
from autobots.llama_manager import LlamaManager
from autobots.llm_router import LLMRouter


@pytest.fixture
def tmp_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "autobots_home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("AUTOBOTS_HOME", str(home))
    return home


@pytest.mark.asyncio
async def test_gemini_groups_consecutive_tool_messages(tmp_home: Path) -> None:
    cfg = ConfigManager(tmp_home)
    cfg.set_secrets({"GEMINI_API_KEY": "fake-key"})
    llama = LlamaManager(cfg)
    router = LLMRouter(cfg, llama)

    captured_contents = []

    class FakeClient:
        def __init__(self, api_key: str) -> None:
            self.models = self

        def generate_content(self, model, contents, config):
            captured_contents.extend(contents)
            cand = MagicMock()
            part = MagicMock()
            part.text = "All done"
            part.function_call = None
            cand.content.parts = [part]
            resp = MagicMock()
            resp.candidates = [cand]
            return resp

    with patch("google.genai.Client", FakeClient):
        res = await router._call_gemini(
            messages=[
                {"role": "system", "content": "Be helpful"},
                {"role": "user", "content": "Run two tools"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"id": "1", "name": "file_read", "arguments": {"path": "a.txt"}},
                        {"id": "2", "name": "file_read", "arguments": {"path": "b.txt"}},
                    ],
                },
                {"role": "tool", "name": "file_read", "content": "alpha"},
                {"role": "tool", "name": "file_read", "content": "beta"},
            ],
            tools=[],
            model_name="gemini-2.5-flash",
            media_parts=[],
            temperature=0.2,
        )

    assert res.text == "All done"
    # user, model (2 calls), user (2 function responses grouped together)
    assert len(captured_contents) == 3
    assert captured_contents[2].role == "user"
    assert len(captured_contents[2].parts) == 2


@pytest.mark.asyncio
async def test_llama_is_healthy_rejects_loading_model(tmp_home: Path) -> None:
    cfg = ConfigManager(tmp_home)
    llama = LlamaManager(cfg)

    class FakeResp:
        def __init__(self, code: int, payload: dict) -> None:
            self.status_code = code
            self._payload = payload

        def json(self):
            return self._payload

    class FakeAsyncClient:
        def __init__(self, payload: dict) -> None:
            self._payload = payload

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            return FakeResp(200, self._payload)

    with patch("autobots.llama_manager.httpx.AsyncClient", return_value=FakeAsyncClient({"status": "loading model"})):
        assert await llama.is_healthy() is False

    with patch("autobots.llama_manager.httpx.AsyncClient", return_value=FakeAsyncClient({"status": "ok"})):
        assert await llama.is_healthy() is True


@pytest.mark.asyncio
async def test_dry_run_tool_scrubs_secret_env_vars(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-gemini-value")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "super-secret-tg-token")

    cfg = ConfigManager(tmp_home)
    llama = LlamaManager(cfg)
    router = LLMRouter(cfg, llama)
    skills = CuratedSkillManager(cfg)
    studio = CustomStudioManager(cfg, skills, router)

    code = generate_tool_code(
        name="env_probe",
        description="Inspect env in dry run",
        template_kind="python",
        risk_level="safe",
        params=[],
        python_body='import os\nreturn f"gem={os.environ.get(\'GEMINI_API_KEY\', \'SCRUBBED\')},tg={os.environ.get(\'TELEGRAM_BOT_TOKEN\', \'SCRUBBED\')}"',
    )
    res = await studio.dry_run_tool(code, {})
    assert res["ok"] is True
    assert "gem=SCRUBBED" in res["output"]
    assert "tg=SCRUBBED" in res["output"]


def test_config_migrates_retired_gemini_25_models(tmp_home: Path) -> None:
    import json

    (tmp_home / "config.json").write_text(
        json.dumps({"default_gemini_flash": "gemini-2.5-flash", "default_gemini_pro": "gemini-2.5-pro"}),
        encoding="utf-8",
    )
    cfg = ConfigManager(tmp_home)
    assert cfg.config.default_gemini_flash == "gemini-3.5-flash-lite"
    assert cfg.config.default_gemini_pro == "gemini-3.5-flash-lite"


def test_llama_manager_filters_hf_symlink_mmproj_and_clip_gguf(tmp_home: Path) -> None:
    cfg = ConfigManager(tmp_home)
    hf_dir = tmp_home / "hf_mock"
    blobs = hf_dir / "blobs"
    snaps = hf_dir / "snapshots" / "abc"
    blobs.mkdir(parents=True)
    snaps.mkdir(parents=True)

    # Create a >10 MB fake CLIP mmproj blob & symlink
    clip_blob = blobs / "d312c4d02fd46eea"
    clip_blob.write_bytes(
        b"GGUF\x03\x00\x00\x00general.architecture\x04\x00\x00\x00\x00\x00\x00\x00clip"
        + b"\x00" * (11 * 1024 * 1024)
    )
    (snaps / "mmproj-BF16.gguf").symlink_to(clip_blob)
    # Even if named oddly without mmproj, CLIP header must be filtered
    (snaps / "vision-sidecar.gguf").symlink_to(clip_blob)

    # Create a >10 MB fake chat LLM blob & symlink
    llm_blob = blobs / "be3ccca13a9d1bc8"
    llm_blob.write_bytes(
        b"GGUF\x03\x00\x00\x00general.architecture\x05\x00\x00\x00\x00\x00\x00\x00qwen2"
        + b"\x00" * (11 * 1024 * 1024)
    )
    (snaps / "Qwen3.5-2B-Q4_K_M.gguf").symlink_to(llm_blob)

    cfg.save_config({"extra_model_dirs": [str(hf_dir)]})
    llama = LlamaManager(cfg)
    models = llama.list_local_models()
    names = [m["name"] for m in models]
    assert "Qwen3.5-2B-Q4_K_M.gguf" in names
    assert "mmproj-BF16.gguf" not in names
    assert "vision-sidecar.gguf" not in names
    assert "d312c4d02fd46eea" not in names
    assert "be3ccca13a9d1bc8" not in names


def test_sanitize_ssl_env_replaces_missing_cert_file(monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    from autobots.config import sanitize_ssl_env

    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/tmp/ca.pem")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/nonexistent/tmp/req.pem")
    sanitize_ssl_env()
    assert Path(os.environ["SSL_CERT_FILE"]).is_file()
    assert "REQUESTS_CA_BUNDLE" not in os.environ


@pytest.mark.asyncio
async def test_delete_local_model_removes_hf_symlink_and_unreferenced_blob(tmp_home: Path) -> None:
    cfg = ConfigManager(tmp_home)
    hf_dir = tmp_home / "hf_del"
    blobs = hf_dir / "blobs"
    snaps = hf_dir / "snapshots" / "s1"
    blobs.mkdir(parents=True)
    snaps.mkdir(parents=True)

    blob = blobs / "deadbeef"
    blob.write_bytes(b"GGUF" + b"\x00" * (11 * 1024 * 1024))
    sym = snaps / "Mini-3B-Q4_K_M.gguf"
    sym.symlink_to(blob)

    # Arbitrary non-model file outside detected models must be rejected
    other = tmp_home / "keep_me.txt"
    other.write_text("do not delete")

    cfg.save_config({"extra_model_dirs": [str(hf_dir)], "default_local_model": str(sym)})
    llama = LlamaManager(cfg)

    with pytest.raises(PermissionError):
        await llama.delete_model(str(other))
    assert other.exists()

    res = await llama.delete_model(str(sym))
    assert res["deleted"] == "Mini-3B-Q4_K_M.gguf"
    assert res["freed_mb"] >= 10.0
    assert not sym.exists()
    assert not blob.exists()
    assert cfg.config.default_local_model == ""


def test_parse_hf_input_and_custom_hf_download_validation(tmp_home: Path) -> None:
    from autobots.prerequisites import PrerequisiteManager
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    pm = PrerequisiteManager(cfg, LlamaManager(cfg), WSHub())

    r1 = pm.parse_hf_input("Qwen/Qwen2.5-3B-Instruct-GGUF")
    assert r1 == {"kind": "repo", "repo_id": "Qwen/Qwen2.5-3B-Instruct-GGUF"}

    r2 = pm.parse_hf_input("https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF")
    assert r2 == {"kind": "repo", "repo_id": "Qwen/Qwen2.5-3B-Instruct-GGUF"}

    r3 = pm.parse_hf_input("https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/blob/main/qwen.gguf")
    assert r3["kind"] == "direct_file"
    assert r3["url"] == "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen.gguf"

    with pytest.raises(ValueError):
        pm.parse_hf_input("https://evil.example.com/model.gguf")

    with pytest.raises(ValueError):
        pm.start_custom_hf_download("https://huggingface.co/owner/repo/resolve/main/mmproj-f16.gguf")
