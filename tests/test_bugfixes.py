"""Regression tests for pre-install bug sweep fixes."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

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


@pytest.mark.asyncio
async def test_lock_local_llm_forces_local_and_blocks_gemini_fallback(tmp_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from autobots.llm_router import LLMRouter

    cfg = ConfigManager(tmp_home)
    cfg.set_secrets({"GEMINI_API_KEY": "AIzaDummyTestKey"})
    cfg.save_config({"lock_local_llm": True})
    llama = LlamaManager(cfg)
    router = LLMRouter(cfg, llama)

    async def fake_unhealthy() -> bool:
        return False

    monkeypatch.setattr(llama, "is_healthy", fake_unhealthy)

    # Even with gemini/pro policy and heavy tools, lock_local_llm forces ("local", "local/llama.cpp")
    prov, model = await router.choose_provider(
        policy="pro",
        messages=[{"role": "user", "content": "x" * 7000}],
        tools=[{"name": f"t{i}"} for i in range(10)],
        gemini_tier="pro",
    )
    assert prov == "local"
    assert model == "local/llama.cpp"

    async def fail_start() -> dict:
        raise RuntimeError("no gguf")

    called_gemini = False

    async def fail_if_gemini(*_a, **_kw):
        nonlocal called_gemini
        called_gemini = True
        raise AssertionError("Gemini must never be called when lock_local_llm is enabled")

    monkeypatch.setattr(llama, "start", fail_start)
    monkeypatch.setattr(router, "_call_gemini", fail_if_gemini)

    with pytest.raises(RuntimeError, match="Local llama-server could not start automatically"):
        await router.chat(
            messages=[{"role": "user", "content": "hi"}],
            policy="auto",
        )
    assert called_gemini is False


def test_extract_qwen_tool_call_xml_and_raw_json() -> None:
    from autobots.llm_router import _extract_json_tool_calls

    valid = {"mac_open_app", "mac_type_in_app"}

    xml_text = '<tool_call>\n{"name": "mac_open_app", "arguments": {"app_name": "Antigravity"}}\n</tool_call>'
    cleaned, calls = _extract_json_tool_calls(xml_text, valid)
    assert cleaned == ""
    assert len(calls) == 1
    assert calls[0].name == "mac_open_app"
    assert calls[0].arguments == {"app_name": "Antigravity"}

    raw_text = '{"name": "mac_type_in_app", "arguments": {"app_name": "Antigravity", "text": "apply external"}}'
    cleaned2, calls2 = _extract_json_tool_calls(raw_text, valid)
    assert cleaned2 == ""
    assert len(calls2) == 1
    assert calls2[0].name == "mac_type_in_app"
    assert calls2[0].arguments["text"] == "apply external"


def test_mac_tools_registered_and_fuzzy_app_resolver(tmp_home: Path) -> None:
    from autobots.approvals import ApprovalManager
    from autobots.bot_registry import BotRegistry
    from autobots.db import Database
    from autobots.library.curated_tools import ToolRegistry, resolve_mac_app
    from autobots.memory import MemoryManager
    from autobots.llm_router import LLMRouter
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "t.db")
    llama = LlamaManager(cfg)
    reg = ToolRegistry(cfg, db, MemoryManager(db, LLMRouter(cfg, llama)), ApprovalManager(db, WSHub()))
    names = {t["name"] for t in reg.list_all_tools()}
    assert {"mac_list_apps", "mac_open_app", "mac_type_in_app", "mac_applescript"}.issubset(names)

    bots = BotRegistry(cfg)
    optimus = bots.get_bot("optimus")
    assert optimus is not None
    assert {"mac_open_app", "mac_type_in_app", "mac_list_apps", "shell_exec"}.issubset(set(optimus["enabled_tools"]))

    fake_apps = [
        Path("/Applications/Safari.app"),
        Path("/Applications/Google Chrome.app"),
        Path("/Applications/Antigravity IDE.app"),
    ]
    assert resolve_mac_app("Antigravity", fake_apps) == ("Antigravity IDE", "/Applications/Antigravity IDE.app")
    assert resolve_mac_app("chrome", fake_apps) == ("Google Chrome", "/Applications/Google Chrome.app")
    assert resolve_mac_app("Safari.app", fake_apps) == ("Safari", "/Applications/Safari.app")


def test_attachment_marker_extraction(tmp_path: Path) -> None:
    from autobots.agent_loop import extract_attachments

    img = tmp_path / "shot.png"
    img.write_bytes(b"\x89PNG\r\n")
    doc = tmp_path / "report.pdf"
    doc.write_bytes(b"%PDF-1.4")

    raw = f"Done!\n[AUTOBOTS_IMAGE:{img}]\n[AUTOBOTS_FILE:{doc}]\n[AUTOBOTS_IMAGE:/nonexistent/x.png]"
    cleaned, atts = extract_attachments(raw)
    assert cleaned == "Done!"
    assert atts == [
        {"kind": "photo", "path": str(img)},
        {"kind": "document", "path": str(doc)},
    ]


def test_mac_service_launch_agent_plist_generation(tmp_home: Path) -> None:
    from autobots.macos_service import MacServiceManager

    plist_target = tmp_home / "LaunchAgents" / "com.drtim83.autobots.plist"
    cfg = ConfigManager(tmp_home)
    mgr = MacServiceManager(cfg, plist_path=plist_target)
    xml = mgr.build_launch_agent_plist()
    assert "<string>com.drtim83.autobots</string>" in xml
    assert "autobots.server:create_app" in xml
    assert "--factory" in xml
    assert "<string>-B</string>" in xml
    assert "PYTHONDONTWRITEBYTECODE" in xml
    assert f"<string>{tmp_home}</string>" in xml
    assert "<key>RunAtLoad</key>" in xml


@pytest.mark.asyncio
async def test_gmail_watcher_recruiter_classification_and_dedup(tmp_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from autobots.gmail_watcher import GmailWatcher, classify_email

    assert "interview" in classify_email("hr@visa.com", "Interview Invitation", "Please share availability")
    assert "ats" in classify_email("no-reply@ashbyhq.com", "Thank you for applying", "Application received")
    assert "otp" in classify_email("verify@company.com", "Security Code", "Your 6-digit OTP is 123456")

    cfg = ConfigManager(tmp_home)
    cfg.save_config({"gmail_address": "tim@example.com"})
    cfg.set_secrets({"GMAIL_APP_PASSWORD": "abcdefghijklmnop"})
    gw = GmailWatcher(cfg)

    fake_msgs = [
        {"uid": "101", "from": "hr@visa.com", "subject": "Interview Schedule", "date": "2026-12-15", "snippet": "Hi", "tags": ["interview"]},
        {"uid": "102", "from": "jobs@ashbyhq.com", "subject": "Application Received", "date": "2026-12-15", "snippet": "Thanks", "tags": ["ats"]},
    ]

    async def fake_fetch(**_kw):
        return {"ok": True, "messages": fake_msgs}

    monkeypatch.setattr(gw, "fetch_recent", fake_fetch)
    first = await gw.poll_new_recruiter_alerts()
    second = await gw.poll_new_recruiter_alerts()
    assert [m["uid"] for m in first] == ["101", "102"]
    assert second == []


@pytest.mark.asyncio
async def test_voice_transcriber_status_and_missing_binary(tmp_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from autobots.voice_transcriber import VoiceTranscriber

    cfg = ConfigManager(tmp_home)
    vt = VoiceTranscriber(cfg)
    monkeypatch.setattr(vt, "find_whisper_bin", lambda: None)
    st = vt.status()
    assert st["whisper_found"] is False
    assert st["ready"] is False
    with pytest.raises(RuntimeError, match="not ready"):
        await vt.transcribe_bytes(b"OggS")


@pytest.mark.asyncio
async def test_pdf_triage_lists_and_reads_pdf(tmp_home: Path) -> None:
    from pypdf import PdfWriter
    from autobots.approvals import ApprovalManager
    from autobots.db import Database
    from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
    from autobots.llm_router import LLMRouter
    from autobots.memory import MemoryManager
    from autobots.ws_hub import WSHub

    sb = tmp_home / "sb"
    sb.mkdir(parents=True)
    pdf_file = sb / "sample.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with open(pdf_file, "wb") as fh:
        writer.write(fh)

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "pdf.db")
    reg = ToolRegistry(cfg, db, MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg))), ApprovalManager(db, WSHub()))
    ctx = ToolExecutionContext(bot_id="optimus", session_id="s1", sandbox_dir=sb)
    out = await reg._dispatch("pdf_triage", {"action": "read_pdf", "path": str(pdf_file)}, ctx)
    assert "PDF: sample.pdf (1 pages)" in out


@pytest.mark.asyncio
async def test_local_llm_coalesces_multiple_system_messages_and_sets_max_tokens(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from autobots.llm_router import LLMRouter

    cfg = ConfigManager(tmp_home)
    router = LLMRouter(cfg, LlamaManager(cfg))
    captured_payloads: list[dict] = []

    class FakeResp:
        status_code = 200
        text = "{}"

        def json(self) -> dict:
            return {"model": "local-gguf", "choices": [{"message": {"content": "ok"}}]}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def post(self, _url: str, json: dict):
            captured_payloads.append(json)
            return FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kw: FakeClient())

    res = await router._call_local(
        messages=[
            {"role": "system", "content": "Primary system prompt."},
            {"role": "system", "content": "Compressed context summary."},
            {"role": "user", "content": "Hello"},
        ],
        tools=[],
        temperature=0.4,
    )
    assert res.text == "ok"
    sent = captured_payloads[0]
    sys_msgs = [m for m in sent["messages"] if m["role"] == "system"]
    assert len(sys_msgs) == 1
    assert sent["messages"][0]["role"] == "system"
    assert "Primary system prompt." in sys_msgs[0]["content"]
    assert "Compressed context summary." in sys_msgs[0]["content"]
    assert sent["max_tokens"] == 1024

    # Fast Mode (default local_thinking_enabled=False) sends enable_thinking=False
    assert captured_payloads[0]["chat_template_kwargs"] == {"enable_thinking": False}

    # Explicit deep reasoning toggle (local_thinking_enabled=True) omits enable_thinking=False
    cfg.save_config({"local_thinking_enabled": True})
    await router._call_local(
        messages=[{"role": "user", "content": "Deep check"}],
        tools=[],
        temperature=0.2,
    )
    assert "chat_template_kwargs" not in captured_payloads[1]

    await router._call_local(
        messages=[{"role": "user", "content": "Hi"}],
        tools=[],
        temperature=0.2,
        max_tokens=256,
        disable_thinking=True,
    )
    assert captured_payloads[2]["max_tokens"] == 256
    assert captured_payloads[2]["chat_template_kwargs"] == {"enable_thinking": False}

    # Oversized history must be trimmed to stay within llama_ctx_size budget
    cfg.save_config({"llama_ctx_size": 2048})
    await router._call_local(
        messages=[
            {"role": "system", "content": "Sys"},
            {"role": "user", "content": "OLD " + ("x" * 6000)},
            {"role": "assistant", "content": "OLD_REPLY " + ("y" * 6000)},
            {"role": "user", "content": "LATEST_QUESTION"},
        ],
        tools=[],
        temperature=0.2,
    )
    trimmed_msgs = captured_payloads[3]["messages"]
    assert trimmed_msgs[0]["role"] == "system"
    assert trimmed_msgs[-1]["content"] == "LATEST_QUESTION"
    assert len(trimmed_msgs) == 2


@pytest.mark.asyncio
async def test_telegram_concurrent_updates_and_approval_callback(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from types import SimpleNamespace
    import autobots.telegram_gateway as tg_mod
    from autobots.approvals import ApprovalManager
    from autobots.bot_registry import BotRegistry
    from autobots.db import Database
    from autobots.library.curated_tools import ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.scheduler import ProactiveScheduler
    from autobots.swarm import SwarmOrchestrator
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    cfg.save_config({"telegram_allowed_user_ids": [12345]})
    cfg.set_secrets({"TELEGRAM_BOT_TOKEN": "123:fake"})
    db = Database(tmp_home / "tg_conc.db")
    await db.connect()
    try:
        ws = WSHub()
        approvals = ApprovalManager(db, ws)
        bots = BotRegistry(cfg)
        skills = CuratedSkillManager(cfg)
        llama = LlamaManager(cfg)
        router = LLMRouter(cfg, llama)
        mem = MemoryManager(db, router)
        tools = ToolRegistry(cfg, db, mem, approvals)
        from autobots.agent_loop import AgentRunner

        runner = AgentRunner(cfg, db, bots, skills, tools, mem, router, ws)
        swarm = SwarmOrchestrator(db, bots, runner, router, ws)
        sched = ProactiveScheduler(db, bots, runner, llama, ws)
        gw = tg_mod.TelegramGateway(cfg, bots, runner, swarm, approvals, llama, mem, skills, sched)

        concurrent_flags: list[bool] = []

        class FakeUpdater:
            running = False

            async def start_polling(self, **_kw):
                self.running = True

            async def stop(self):
                self.running = False

        class FakeApp:
            def __init__(self) -> None:
                self.bot = SimpleNamespace(
                    get_me=lambda: asyncio.sleep(0, result=SimpleNamespace(username="autobots_test_bot")),
                    send_message=lambda **_kw: asyncio.sleep(0),
                )
                self.updater = FakeUpdater()

            def add_handler(self, _h) -> None:
                pass

            async def initialize(self) -> None:
                pass

            async def start(self) -> None:
                pass

            async def stop(self) -> None:
                pass

            async def shutdown(self) -> None:
                pass

        class FakeBuilder:
            def token(self, _t: str):
                return self

            def concurrent_updates(self, val: bool):
                concurrent_flags.append(val)
                return self

            def build(self):
                return FakeApp()

        monkeypatch.setattr(tg_mod.Application, "builder", staticmethod(lambda: FakeBuilder()))
        await gw.start()
        assert concurrent_flags == [True]

        # Live waiter resolution via _on_callback while awaiting request_approval
        wait_task = asyncio.create_task(
            approvals.request_approval("optimus", "s1", "mac_applescript", {"script": "beep"}, "Test beep")
        )
        await asyncio.sleep(0.05)
        pending = await approvals.list_approvals(status="pending")
        assert len(pending) == 1
        aid = pending[0]["id"]

        answers: list[str] = []
        edits: list[str] = []

        class FakeQuery:
            data = f"approve:{aid}"

            async def answer(self, text: str = "", **_kw) -> None:
                answers.append(text)

            async def edit_message_text(self, text: str) -> None:
                edits.append(text)

        upd = SimpleNamespace(
            effective_user=SimpleNamespace(id=12345),
            effective_chat=SimpleNamespace(id=12345),
            callback_query=FakeQuery(),
        )
        await gw._on_callback(upd, None)
        assert await asyncio.wait_for(wait_task, timeout=2.0) is True
        assert any("Approved" in a for a in answers)
        assert any("Approved" in e for e in edits)

        # Second click on already-resolved approval must not error
        await gw._on_callback(upd, None)
        assert any("already approved" in e for e in edits)
        await gw.stop()
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_telegram_text_reply_resolves_pending_approval(tmp_home: Path) -> None:
    import asyncio
    from types import SimpleNamespace
    from autobots.approvals import ApprovalManager
    from autobots.bot_registry import BotRegistry
    from autobots.db import Database
    from autobots.library.curated_tools import ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.scheduler import ProactiveScheduler
    from autobots.swarm import SwarmOrchestrator
    from autobots.telegram_gateway import TelegramGateway
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    cfg.save_config({"telegram_allowed_user_ids": [12345]})
    db = Database(tmp_home / "tg_text_apr.db")
    await db.connect()
    try:
        ws = WSHub()
        approvals = ApprovalManager(db, ws)
        bots = BotRegistry(cfg)
        skills = CuratedSkillManager(cfg)
        llama = LlamaManager(cfg)
        router = LLMRouter(cfg, llama)
        mem = MemoryManager(db, router)
        tools = ToolRegistry(cfg, db, mem, approvals)
        from autobots.agent_loop import AgentRunner

        runner = AgentRunner(cfg, db, bots, skills, tools, mem, router, ws)
        runner_called = False

        async def fail_if_called(*_a, **_kw):
            nonlocal runner_called
            runner_called = True
            raise AssertionError("runner.run_turn should not be called on text approval")

        runner.run_turn = fail_if_called  # type: ignore[method-assign]
        swarm = SwarmOrchestrator(db, bots, runner, router, ws)
        sched = ProactiveScheduler(db, bots, runner, llama, ws)
        gw = TelegramGateway(cfg, bots, runner, swarm, approvals, llama, mem, skills, sched)

        wait_task = asyncio.create_task(
            approvals.request_approval("optimus", "s1", "shell_exec", {"command": "ls"}, "List files")
        )
        await asyncio.sleep(0.05)

        replies: list[str] = []

        class FakeMsg:
            text = "Approve"
            caption = None
            photo = None
            voice = None
            document = None
            reply_to_message = None

            async def reply_text(self, txt: str) -> None:
                replies.append(txt)

        upd = SimpleNamespace(
            effective_user=SimpleNamespace(id=12345),
            effective_chat=SimpleNamespace(id=12345),
            effective_message=FakeMsg(),
        )
        await gw._on_message(upd, None)
        assert await asyncio.wait_for(wait_task, timeout=2.0) is True
        assert not runner_called
        assert any("Approved" in r for r in replies)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_mac_type_in_app_accessibility_denied_breaks_loop(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from autobots.agent_loop import AgentRunner
    from autobots.approvals import ApprovalManager
    from autobots.bot_registry import BotRegistry
    from autobots.db import Database
    from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
    from autobots.llm_router import LLMResponse, ToolCallRequest
    from autobots.memory import MemoryManager
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "ax.db")
    await db.connect()
    try:
        ws = WSHub()
        approvals = ApprovalManager(db, ws)
        approvals.request_approval = AsyncMock(return_value=True)  # type: ignore[method-assign]
        bots = BotRegistry(cfg)
        skills = CuratedSkillManager(cfg)
        llama = LlamaManager(cfg)
        router = LLMRouter(cfg, llama)
        mem = MemoryManager(db, router)
        tools = ToolRegistry(cfg, db, mem, approvals)

        async def fake_exec(*cmd, **_kw):
            prog = cmd[0]
            p = MagicMock()
            if prog == "osascript":
                p.returncode = 1
                p.communicate = lambda **_k: asyncio.sleep(
                    0, result=(b"", b"System Events got an error: Autobots is not allowed assistive access. (-1719)")
                )
            else:
                p.returncode = 0
                p.communicate = lambda **_k: asyncio.sleep(0, result=(b"", b""))
            return p

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
        ctx = ToolExecutionContext(bot_id="optimus", session_id="s1", sandbox_dir=tmp_home)
        status, out = await tools.execute(
            "mac_type_in_app", {"app_name": "Notes", "text": "Done"}, ctx
        )
        assert status == "denied"
        assert "Accessibility permission" in out

        # Now verify AgentRunner breaks immediately on the second failed call instead of looping 8 times
        call_count = 0

        async def always_repeat_type(**_kw):
            nonlocal call_count
            call_count += 1
            return LLMResponse(
                text="",
                tool_calls=[
                    ToolCallRequest(id=f"tc_{call_count}", name="mac_type_in_app", arguments={"app_name": "Notes", "text": "Done"})
                ],
                model_used="local",
                provider="local",
            )

        router.chat = always_repeat_type  # type: ignore[method-assign]
        runner = AgentRunner(cfg, db, bots, skills, tools, mem, router, ws)
        res = await runner.run_turn("optimus", "Type Done into Notes", max_iterations=8)
        assert call_count == 2
        assert "Reached maximum tool iterations" not in res["text"]
        assert "Accessibility permission" in res["text"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_mac_applescript_rejects_js_or_osascript_wrapper(tmp_home: Path) -> None:
    from autobots.approvals import ApprovalManager
    from autobots.db import Database
    from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "osa_guard.db")
    await db.connect()
    try:
        approvals = ApprovalManager(db, WSHub())
        called = False

        async def fail_if_requested(*_a, **_kw):
            nonlocal called
            called = True
            return True

        approvals.request_approval = fail_if_requested  # type: ignore[method-assign]
        reg = ToolRegistry(cfg, db, MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg))), approvals)
        ctx = ToolExecutionContext(bot_id="optimus", session_id="s1", sandbox_dir=tmp_home)
        status, out = await reg.execute(
            "mac_applescript",
            {"script": 'try {\n  osascript -e "tell application \\"Antigravity\\" to show status"\n} catch {\n}'},
            ctx,
        )
        assert status == "error"
        assert "Invalid AppleScript syntax" in out
        assert not called
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_telegram_short_model_name_and_clean_header(tmp_home: Path) -> None:
    from types import SimpleNamespace
    from autobots.agent_loop import AgentRunner
    from autobots.approvals import ApprovalManager
    from autobots.bot_registry import BotRegistry
    from autobots.db import Database
    from autobots.library.curated_tools import ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.scheduler import ProactiveScheduler
    from autobots.swarm import SwarmOrchestrator
    from autobots.telegram_gateway import TelegramGateway, _short_model_name
    from autobots.ws_hub import WSHub

    raw_gguf = (
        "/Users/demo/.cache/huggingface/hub/models--HauhauCS--Qwen3.5-2B-Uncensored-"
        "HauhauCS-Aggressive/snapshots/2bcf35c1ebf62c837c12c1aa90b578ff4717e831/"
        "Qwen3.5-2B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf"
    )
    assert _short_model_name(raw_gguf) == "Qwen3.5-2B"

    cfg = ConfigManager(tmp_home)
    cfg.save_config({"telegram_allowed_user_ids": [12345]})
    db = Database(tmp_home / "tg_hdr.db")
    await db.connect()
    try:
        ws = WSHub()
        approvals = ApprovalManager(db, ws)
        bots = BotRegistry(cfg)
        skills = CuratedSkillManager(cfg)
        llama = LlamaManager(cfg)
        router = LLMRouter(cfg, llama)
        mem = MemoryManager(db, router)
        tools = ToolRegistry(cfg, db, mem, approvals)
        runner = AgentRunner(cfg, db, bots, skills, tools, mem, router, ws)

        async def fake_run_turn(**_kw):
            return {
                "session_id": "s1",
                "bot_id": "optimus",
                "text": "Calendar is clear.",
                "model_used": raw_gguf,
                "provider": "local",
                "tool_calls": [],
                "attachments": [],
            }

        runner.run_turn = fake_run_turn  # type: ignore[method-assign]
        swarm = SwarmOrchestrator(db, bots, runner, router, ws)
        sched = ProactiveScheduler(db, bots, runner, llama, ws)
        gw = TelegramGateway(cfg, bots, runner, swarm, approvals, llama, mem, skills, sched)

        replies: list[str] = []

        class FakeChat:
            id = 12345

            async def send_action(self, _act: str) -> None:
                pass

        class FakeMsg:
            text = "Check today"
            caption = None
            photo = None
            voice = None
            document = None
            message_thread_id = None

            async def reply_text(self, txt: str) -> None:
                replies.append(txt)

        upd = SimpleNamespace(
            effective_user=SimpleNamespace(id=12345),
            effective_chat=FakeChat(),
            effective_message=FakeMsg(),
        )
        await gw._on_message(upd, None)
        assert len(replies) == 1
        assert replies[0] == "🛡️ @optimus\nCalendar is clear."
        assert "/Users/" not in replies[0]
    finally:
        await db.close()


def test_agent_loop_telegram_concise_prompt(tmp_home: Path) -> None:
    from autobots.agent_loop import AgentRunner
    from autobots.approvals import ApprovalManager
    from autobots.bot_registry import BotRegistry
    from autobots.db import Database
    from autobots.library.curated_tools import ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "prompt.db")
    ws = WSHub()
    bots = BotRegistry(cfg)
    llama = LlamaManager(cfg)
    router = LLMRouter(cfg, llama)
    mem = MemoryManager(db, router)
    tools = ToolRegistry(cfg, db, mem, ApprovalManager(db, ws))
    runner = AgentRunner(cfg, db, bots, CuratedSkillManager(cfg), tools, mem, router, ws)
    bot = bots.get_bot("optimus")
    assert bot is not None

    tg_prompt = runner._build_system_prompt(bot, [], channel="telegram")
    assert "## Telegram Reply Style" in tg_prompt
    web_prompt = runner._build_system_prompt(bot, [], channel="web")
    assert "## Telegram Reply Style" not in web_prompt


@pytest.mark.asyncio
async def test_mac_applescript_blocks_antigravity_and_raises_on_nonzero_exit(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from autobots.approvals import ApprovalManager
    from autobots.db import Database
    from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "osa_ag.db")
    await db.connect()
    try:
        approvals = ApprovalManager(db, WSHub())
        approval_calls = 0

        async def track_approval(*_a, **_kw):
            nonlocal approval_calls
            approval_calls += 1
            return True

        approvals.request_approval = track_approval  # type: ignore[method-assign]
        reg = ToolRegistry(cfg, db, MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg))), approvals)
        ctx = ToolExecutionContext(bot_id="optimus", session_id="s1", sandbox_dir=tmp_home)

        # Antigravity AppleScript commands (including activate) must be denied BEFORE requesting approval
        status, out = await reg.execute(
            "mac_applescript",
            {"script": 'tell application "Antigravity" to run command "oci status"'},
            ctx,
        )
        assert status == "denied"
        assert "self-contained" in out.lower()
        assert "mac_type_in_app" not in out
        assert approval_calls == 0

        status_act, out_act = await reg.execute(
            "mac_applescript",
            {"script": 'tell application "Antigravity" to activate'},
            ctx,
        )
        assert status_act == "denied"
        assert "self-contained" in out_act.lower()
        assert approval_calls == 0

        # Non-zero osascript exit on valid AppleScript must return status="error", not "ok"
        async def fake_exec(*_cmd, **_kw):
            p = MagicMock()
            p.returncode = 1
            p.communicate = lambda **_k: asyncio.sleep(0, result=(b"", b"syntax error (-2740)"))
            return p

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
        status2, out2 = await reg.execute(
            "mac_applescript",
            {"script": 'tell application "Safari" to bad syntax'},
            ctx,
        )
        assert status2 == "error"
        assert "AppleScript failed [exit 1]" in out2
        assert approval_calls == 1
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_agent_loop_prevents_duplicate_approval_spam(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from autobots.agent_loop import AgentRunner
    from autobots.approvals import ApprovalManager
    from autobots.bot_registry import BotRegistry
    from autobots.db import Database
    from autobots.library.curated_tools import ToolRegistry
    from autobots.llm_router import LLMResponse, ToolCallRequest
    from autobots.memory import MemoryManager
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "no_spam.db")
    await db.connect()
    try:
        ws = WSHub()
        approvals = ApprovalManager(db, ws)
        approval_prompts = 0

        async def auto_approve(*_a, **_kw):
            nonlocal approval_prompts
            approval_prompts += 1
            return True

        approvals.request_approval = auto_approve  # type: ignore[method-assign]
        bots = BotRegistry(cfg)
        skills = CuratedSkillManager(cfg)
        llama = LlamaManager(cfg)
        router = LLMRouter(cfg, llama)
        mem = MemoryManager(db, router)
        tools = ToolRegistry(cfg, db, mem, approvals)

        async def fake_exec(*_cmd, **_kw):
            p = MagicMock()
            p.returncode = 1
            p.communicate = lambda **_k: asyncio.sleep(0, result=(b"", b"syntax error (-2740)"))
            return p

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

        turn_num = 0

        async def spam_same_applescript(**_kw):
            nonlocal turn_num
            turn_num += 1
            return LLMResponse(
                text="",
                tool_calls=[
                    ToolCallRequest(
                        id=f"tc_{turn_num}",
                        name="mac_applescript",
                        arguments={"script": 'tell application "Safari" to bad syntax'},
                    )
                ],
                model_used="local",
                provider="local",
            )

        router.chat = spam_same_applescript  # type: ignore[method-assign]
        runner = AgentRunner(cfg, db, bots, skills, tools, mem, router, ws)
        res = await runner.run_turn("optimus", "Do broken applescript", max_iterations=8)
        assert approval_prompts == 1
        assert "AppleScript failed [exit 1]" in res["text"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_gemini_preserves_thought_signature_on_function_calls(tmp_home: Path) -> None:
    cfg = ConfigManager(tmp_home)
    cfg.set_secrets({"GEMINI_API_KEY": "fake-key"})
    router = LLMRouter(cfg, LlamaManager(cfg))

    captured_turns: list[list] = []

    class FakeClient:
        def __init__(self, api_key: str) -> None:
            self.models = self

        def generate_content(self, model, contents, config):
            captured_turns.append(list(contents))
            cand = MagicMock()
            if len(captured_turns) == 1:
                thought_part = MagicMock()
                thought_part.text = "internal thought"
                thought_part.thought = True
                thought_part.function_call = None

                fc_part = MagicMock()
                fc_part.text = None
                fc_part.thought = False
                fc_part.function_call = MagicMock()
                fc_part.function_call.name = "web_search"
                fc_part.function_call.args = {"query": "usd myr"}
                fc_part.thought_signature = b"sig_gem35"
                cand.content.parts = [thought_part, fc_part]
            else:
                text_part = MagicMock()
                text_part.text = "USD/MYR is 4.45"
                text_part.thought = False
                text_part.function_call = None
                cand.content.parts = [text_part]
            resp = MagicMock()
            resp.candidates = [cand]
            return resp

    with patch("google.genai.Client", FakeClient):
        r1 = await router._call_gemini(
            messages=[{"role": "user", "content": "Rate?"}],
            tools=[],
            model_name="gemini-3.5-flash-lite",
            media_parts=[],
            temperature=0.2,
        )
        assert r1.text == ""
        assert len(r1.tool_calls) == 1
        assert r1.tool_calls[0].thought_signature == b"sig_gem35"

        r2 = await router._call_gemini(
            messages=[
                {"role": "user", "content": "Rate?"},
                {
                    "role": "assistant",
                    "content": r1.text,
                    "tool_calls": [
                        {
                            "id": r1.tool_calls[0].id,
                            "name": r1.tool_calls[0].name,
                            "arguments": r1.tool_calls[0].arguments,
                            "thought_signature": r1.tool_calls[0].thought_signature,
                        }
                    ],
                },
                {"role": "tool", "name": "web_search", "content": "1 USD = 4.45 MYR"},
            ],
            tools=[],
            model_name="gemini-3.5-flash-lite",
            media_parts=[],
            temperature=0.2,
        )
        assert r2.text == "USD/MYR is 4.45"
        model_turn_parts = captured_turns[1][1].parts
        assert model_turn_parts[0].function_call.name == "web_search"
        assert model_turn_parts[0].thought_signature == b"sig_gem35"


@pytest.mark.asyncio
async def test_web_search_parses_bing_and_gnews_rss(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from autobots.approvals import ApprovalManager
    from autobots.db import Database
    from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.ws_hub import WSHub

    bing_xml = """<?xml version="1.0" encoding="utf-8" ?>
    <rss version="2.0"><channel>
      <item><title>1 USD to MYR - Xe</title><link>https://www.xe.com/usd-myr</link><description>1 USD = 4.45 MYR today.</description></item>
    </channel></rss>"""

    gnews_xml = """<?xml version="1.0" encoding="utf-8" ?>
    <rss version="2.0"><channel>
      <item><title>Ringgit Update - Bloomberg</title><link>https://bloomberg.com/myr</link><description>Ringgit trades steady.</description><pubDate>Tue, 15 Dec 2026 12:00:00 GMT</pubDate></item>
    </channel></rss>"""

    class FakeResp:
        def __init__(self, txt: str) -> None:
            self.status_code = 200
            self.text = txt

    class FakeClient:
        def __init__(self, **_kw) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def get(self, url: str, **_kw):
            return FakeResp(gnews_xml if "news.google.com" in url else bing_xml)

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "ws_rss.db")
    await db.connect()
    try:
        reg = ToolRegistry(cfg, db, MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg))), ApprovalManager(db, WSHub()))
        ctx = ToolExecutionContext(bot_id="teletraan", session_id="s1", sandbox_dir=tmp_home)
        status, out = await reg.execute("web_search", {"query": "USD to MYR latest", "max_results": 5}, ctx)
        assert status == "ok"
        assert "1 USD to MYR - Xe" in out
        assert "1 USD = 4.45 MYR today." in out
        assert "Ringgit Update - Bloomberg" in out
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_google_workspace_oauth_pkce_and_token_refresh(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import time
    import urllib.parse
    import httpx
    from autobots.google_workspace import GoogleWorkspaceClient

    cfg = ConfigManager(tmp_home)
    gws = GoogleWorkspaceClient(cfg)
    gws.secret_path.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "cid-123.apps.googleusercontent.com",
                    "client_secret": "csec-456",
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                }
            }
        ),
        encoding="utf-8",
    )

    auth_url = gws.build_auth_url("http://127.0.0.1:8787/api/google/oauth/callback")
    parsed = urllib.parse.urlparse(auth_url)
    qs = urllib.parse.parse_qs(parsed.query)
    assert qs["client_id"] == ["cid-123.apps.googleusercontent.com"]
    assert qs["code_challenge_method"] == ["S256"]
    state = qs["state"][0]

    class FakeResp:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self) -> dict:
            return self._payload

    class FakeClient:
        def __init__(self, **_kw) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def post(self, _url: str, data: dict):
            if data.get("grant_type") == "authorization_code":
                return FakeResp(
                    200,
                    {"access_token": "tok_init", "refresh_token": "ref_123", "expires_in": 3600},
                )
            if data.get("grant_type") == "refresh_token":
                return FakeResp(
                    200,
                    {"access_token": "tok_refreshed", "expires_in": 3600},
                )
            return FakeResp(400, {"error": "bad"})

        async def get(self, _url: str, headers=None):
            return FakeResp(200, {"email": "alice@example.com"})

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    st = await gws.exchange_code("code_abc", state)
    assert st["connected"] is True
    assert st["email"] == "alice@example.com"
    assert await gws.get_access_token() == "tok_init"

    # Force expiry to trigger automatic refresh_token flow
    tok_json = json.loads(gws.token_path.read_text(encoding="utf-8"))
    tok_json["expires_at"] = time.time() - 10
    gws.token_path.write_text(json.dumps(tok_json), encoding="utf-8")
    assert await gws.get_access_token() == "tok_refreshed"


@pytest.mark.asyncio
async def test_google_workspace_tools_and_approval_gates(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from fastapi.testclient import TestClient
    from autobots.approvals import ApprovalManager
    from autobots.db import Database
    from autobots.google_workspace import GoogleWorkspaceClient
    from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.server import create_app
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    gws = GoogleWorkspaceClient(cfg)
    gws.secret_path.write_text(
        json.dumps({"installed": {"client_id": "cid", "client_secret": "csec"}}),
        encoding="utf-8",
    )
    gws.token_path.write_text(
        json.dumps({"access_token": "tok", "refresh_token": "ref", "expires_at": 9999999999, "email": "alice@example.com"}),
        encoding="utf-8",
    )

    db = Database(tmp_home / "gws_tools.db")
    await db.connect()
    try:
        approvals = ApprovalManager(db, WSHub())
        approval_calls: list[str] = []

        async def fake_approve(_bot, _sid, tname, _args, _reason):
            approval_calls.append(tname)
            return tname != "gws_gmail"  # approve calendar/docs/sheets, deny gmail send

        approvals.request_approval = fake_approve  # type: ignore[method-assign]
        reg = ToolRegistry(
            cfg,
            db,
            MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg))),
            approvals,
            google_workspace=gws,
        )

        async def fake_req(method, url, **_kw):
            if "gmail/v1/users/me/messages" in url and method == "GET":
                return {"messages": [{"id": "m1"}]} if "m1" not in url else {
                    "id": "m1",
                    "snippet": "Interview tomorrow",
                    "payload": {"headers": [{"name": "From", "value": "hr@acme.com"}, {"name": "Subject", "value": "Interview"}, {"name": "Date", "value": "Today"}]},
                }
            if "gmail/v1/users/me/drafts" in url:
                return {"id": "d1"}
            if "calendar/v3/calendars/primary/events" in url and method == "GET":
                return {"items": [{"id": "e1", "summary": "Board Sync", "start": {"dateTime": "2026-12-16T09:00:00+08:00"}, "end": {"dateTime": "2026-12-16T10:00:00+08:00"}}]}
            if "calendar/v3/calendars/primary/events" in url and method == "POST":
                return {"id": "e2", "htmlLink": "https://cal/e2"}
            if "drive/v3/files" in url:
                return {"files": [{"id": "f1", "name": "Strategy.docx", "mimeType": "application/vnd.google-apps.document"}]}
            if "docs.googleapis.com" in url:
                return {"title": "Architecture Plan", "body": {"content": [{"paragraph": {"elements": [{"textRun": {"content": "Hello Docs"}}]}}]}}
            if "sheets.googleapis.com" in url and method == "GET":
                return {"values": [["Role", "Status"], ["Visa", "Applied"]]}
            if "slides.googleapis.com" in url:
                return {"title": "AI Deck", "slides": [{"pageElements": [{"shape": {"text": {"textElements": [{"textRun": {"content": "Slide One"}}]}}}]}]}
            return {}

        monkeypatch.setattr(gws, "_request", fake_req)
        ctx = ToolExecutionContext(bot_id="ratchet", session_id="s1", sandbox_dir=tmp_home)

        s, out = await reg.execute("gws_gmail", {"action": "search", "query": "interview"}, ctx)
        assert s == "ok" and "Interview" in out
        s, out = await reg.execute("gws_gmail", {"action": "draft", "to": "a@b.com", "subject": "Hi", "body": "Yo"}, ctx)
        assert s == "ok" and "d1" in out
        s, _ = await reg.execute("gws_gmail", {"action": "send", "to": "a@b.com", "subject": "Hi", "body": "Yo"}, ctx)
        assert s == "denied"

        s, out = await reg.execute("gws_calendar", {"action": "agenda"}, ctx)
        assert s == "ok" and "Board Sync" in out
        s, out = await reg.execute("gws_calendar", {"action": "create_event", "summary": "Call", "start_iso": "2026-12-16T10:00:00+08:00", "end_iso": "2026-12-16T11:00:00+08:00"}, ctx)
        assert s == "ok" and "Created Google Calendar event" in out

        s, out = await reg.execute("gws_drive", {"action": "list_recent"}, ctx)
        assert s == "ok" and "Strategy.docx" in out
        s, out = await reg.execute("gws_docs", {"action": "read", "document_id": "doc1"}, ctx)
        assert s == "ok" and "Hello Docs" in out
        s, out = await reg.execute("gws_sheets", {"action": "read", "spreadsheet_id": "sh1"}, ctx)
        assert s == "ok" and "Visa | Applied" in out
        s, out = await reg.execute("gws_slides", {"action": "read", "presentation_id": "sl1"}, ctx)
        assert s == "ok" and "Slide One" in out
        assert approval_calls == ["gws_gmail", "gws_calendar"]

        # Verify FastAPI /api/google/status route
        app = create_app(tmp_home)
        with TestClient(app) as tc:
            r = tc.get("/api/google/status")
            assert r.status_code == 200
            assert r.json()["connected"] is True
            assert r.json()["email"] == "alice@example.com"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_microsoft_workspace_multi_account_oauth_and_refresh(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import time
    import urllib.parse
    import httpx
    from fastapi.testclient import TestClient
    from autobots.microsoft_workspace import MicrosoftWorkspaceClient
    from autobots.server import create_app

    cfg = ConfigManager(tmp_home)
    ms = MicrosoftWorkspaceClient(cfg)
    ms.save_client_config("azure-cid-123", tenant="common")

    url_out = ms.build_auth_url("http://127.0.0.1:8787/api/microsoft/oauth/callback", account="outlook")
    url_utp = ms.build_auth_url("http://127.0.0.1:8787/api/microsoft/oauth/callback", account="utp")
    state_out = urllib.parse.parse_qs(urllib.parse.urlparse(url_out).query)["state"][0]
    state_utp = urllib.parse.parse_qs(urllib.parse.urlparse(url_utp).query)["state"][0]

    class FakeResp:
        def __init__(self, code: int, payload: dict) -> None:
            self.status_code = code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self) -> dict:
            return self._payload

    class FakeClient:
        def __init__(self, **_kw) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def post(self, _url: str, data: dict):
            if data.get("grant_type") == "authorization_code":
                v = data["code"]
                return FakeResp(200, {"access_token": f"tok_{v}", "refresh_token": f"ref_{v}", "expires_in": 3600})
            if data.get("grant_type") == "refresh_token":
                return FakeResp(200, {"access_token": "tok_refreshed_utp", "expires_in": 3600})
            return FakeResp(400, {"error": "bad"})

        async def get(self, _url: str, headers=None):
            tok = (headers or {}).get("Authorization", "")
            email_val = "timothy@utp.edu.my" if "code_utp" in tok else "timothy@outlook.com"
            return FakeResp(200, {"mail": email_val})

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    r1 = await ms.exchange_code("code_out", state_out)
    r2 = await ms.exchange_code("code_utp", state_utp)
    assert r1["account"] == "outlook" and r1["email"] == "timothy@outlook.com"
    assert r2["account"] == "utp" and r2["email"] == "timothy@utp.edu.my"
    assert set(ms.connected_accounts()) == {"outlook", "utp"}

    # Force expiry on UTP account and verify refresh
    toks = json.loads(ms.tokens_path.read_text(encoding="utf-8"))
    toks["accounts"]["utp"]["expires_at"] = time.time() - 5
    ms.tokens_path.write_text(json.dumps(toks), encoding="utf-8")
    assert await ms.get_access_token("utp") == "tok_refreshed_utp"

    app = create_app(tmp_home)
    with TestClient(app) as tc:
        st_resp = tc.get("/api/microsoft/status")
        assert st_resp.status_code == 200
        assert st_resp.json()["client_configured"] is True
        assert st_resp.json()["accounts"]["utp"]["connected"] is True


@pytest.mark.asyncio
async def test_microsoft_tools_graph_approval_and_desktop_fallback(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from autobots.approvals import ApprovalManager
    from autobots.db import Database
    from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.microsoft_workspace import MicrosoftWorkspaceClient
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    ms = MicrosoftWorkspaceClient(cfg)
    db = Database(tmp_home / "ms_tools.db")
    await db.connect()
    try:
        approvals = ApprovalManager(db, WSHub())
        reg = ToolRegistry(
            cfg,
            db,
            MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg))),
            approvals,
            microsoft_workspace=ms,
        )
        ctx = ToolExecutionContext(bot_id="ratchet", session_id="s1", sandbox_dir=tmp_home)

        # Desktop fallback path when no Graph OAuth tokens exist
        async def fake_osa(script: str, timeout: float = 15.0):
            if "calendar event" in script:
                return 0, "UTP Faculty Sync — tomorrow 10 AM", ""
            return 0, "[utp] FYP Defense — dean@utp.edu.my (today)", ""

        monkeypatch.setattr(ms, "_run_osascript", fake_osa)
        s, out = await reg.execute("ms_mail", {"account": "utp", "action": "list"}, ctx)
        assert s == "ok" and "FYP Defense" in out
        s, out = await reg.execute("ms_calendar", {"account": "utp", "action": "agenda"}, ctx)
        assert s == "ok" and "UTP Faculty Sync" in out

        # Connect Graph tokens & test Graph path + approval gate
        ms.save_client_config("cid")
        ms.tokens_path.write_text(
            json.dumps(
                {
                    "accounts": {
                        "utp": {"email": "timothy@utp.edu.my", "access_token": "t1", "refresh_token": "r1", "expires_at": 9999999999}
                    }
                }
            ),
            encoding="utf-8",
        )

        async def fake_graph(account, method, path, **_kw):
            if "/me/messages" in path and method == "GET":
                return {"value": [{"id": "gm1", "subject": "UTP Senate", "from": {"emailAddress": {"address": "senate@utp.edu.my"}}, "receivedDateTime": "2026-12-16", "bodyPreview": "Agenda attached"}]}
            if "/me/calendarView" in path:
                return {"value": [{"id": "ce1", "subject": "Outlook Demo", "start": {"dateTime": "2026-12-16T14:00:00"}, "location": {"displayName": "Teams"}}]}
            if "/me/events" in path and method == "POST":
                return {"id": "ce_new"}
            return {}

        monkeypatch.setattr(ms, "_graph_req", fake_graph)
        apr_calls: list[str] = []

        async def fake_approve(_b, _s, tname, _a, _r):
            apr_calls.append(tname)
            return tname == "ms_calendar"

        approvals.request_approval = fake_approve  # type: ignore[method-assign]

        s, out = await reg.execute("ms_mail", {"account": "utp", "action": "list"}, ctx)
        assert s == "ok" and "UTP Senate" in out
        s, _ = await reg.execute("ms_mail", {"account": "utp", "action": "send", "to": "x@y.com", "subject": "Hi", "body": "Body"}, ctx)
        assert s == "denied"
        s, out = await reg.execute("ms_calendar", {"account": "utp", "action": "agenda"}, ctx)
        assert s == "ok" and "Outlook Demo" in out
        s, out = await reg.execute("ms_calendar", {"account": "utp", "action": "create_event", "summary": "Sync", "start_iso": "2026-12-16T15:00:00", "end_iso": "2026-12-16T16:00:00"}, ctx)
        assert s == "ok" and "Created [utp] event" in out
        assert apr_calls == ["ms_mail", "ms_calendar"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_mac_type_in_app_uses_native_bridge(tmp_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json
    import httpx
    from autobots.approvals import ApprovalManager
    from autobots.db import Database
    from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "native_bridge_tools.db")
    await db.connect()
    try:
        approvals = ApprovalManager(db, WSHub())
        approvals.request_approval = AsyncMock(return_value=True)  # type: ignore[method-assign]
        reg = ToolRegistry(
            cfg,
            db,
            MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg))),
            approvals,
        )
        ctx = ToolExecutionContext(bot_id="optimus", session_id="s1", sandbox_dir=tmp_home)
        monkeypatch.setenv("AUTOBOTS_NATIVE_BRIDGE_URL", "http://127.0.0.1:8788")
        monkeypatch.setenv("AUTOBOTS_NATIVE_BRIDGE_TOKEN", "secret-tok")

        captured: list[dict] = []

        class FakeResponse:
            def __init__(self, status_code: int, body: dict) -> None:
                self.status_code = status_code
                self._body = body
                self.content = json.dumps(body).encode()
                self.text = json.dumps(body)

            def json(self) -> dict:
                return self._body

        class FakeAsyncClient:
            def __init__(self, **_kw) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            async def post(self, url: str, headers=None, json=None):
                captured.append({"url": url, "headers": headers, "json": json})
                if json["text"] == "deny-me":
                    return FakeResponse(403, {"ok": False, "error": "accessibility_denied"})
                return FakeResponse(200, {"ok": True, "accessibility_trusted": True, "pasted": True})

        monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

        s, out = await reg.execute(
            "mac_type_in_app",
            {"app_name": "Notes", "text": "hello world", "press_enter": True},
            ctx,
        )
        assert s == "ok"
        assert "pasted text" in out
        assert captured[0]["url"] == "http://127.0.0.1:8788/type"
        assert captured[0]["headers"]["X-Autobots-Token"] == "secret-tok"

        s2, out2 = await reg.execute(
            "mac_type_in_app",
            {"app_name": "Notes", "text": "deny-me"},
            ctx,
        )
        assert s2 == "denied"
        assert "AXIsProcessTrusted=false" in out2
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_mac_relay_tools_screenshot_open_apps_and_offline(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base64
    import json
    import httpx
    from autobots.approvals import ApprovalManager
    from autobots.db import Database
    from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    (tmp_home / "mac_bridge.token").write_text("file-relay-tok", encoding="utf-8")
    monkeypatch.setenv("AUTOBOTS_NATIVE_BRIDGE_URL", "http://127.0.0.1:8788")
    monkeypatch.delenv("AUTOBOTS_NATIVE_BRIDGE_TOKEN", raising=False)

    db = Database(tmp_home / "relay_tools.db")
    await db.connect()
    try:
        approvals = ApprovalManager(db, WSHub())
        reg = ToolRegistry(
            cfg,
            db,
            MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg))),
            approvals,
        )
        ws = tmp_home / "bot_ws"
        ctx = ToolExecutionContext(bot_id="optimus", session_id="s1", sandbox_dir=ws)
        png_bytes = b"\x89PNG\r\n\x1a\nfake-shot"

        class FakeResponse:
            def __init__(self, status_code: int, body: dict) -> None:
                self.status_code = status_code
                self._body = body
                self.content = json.dumps(body).encode()
                self.text = json.dumps(body)

            def json(self) -> dict:
                return self._body

        offline_mode = False

        class FakeAsyncClient:
            def __init__(self, **_kw) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            async def get(self, url: str, headers=None):
                assert headers["X-Autobots-Token"] == "file-relay-tok"
                if offline_mode:
                    raise httpx.ConnectError("relay down")
                return FakeResponse(
                    200,
                    {
                        "ok": True,
                        "installed": [{"name": "Notes", "path": "/System/Applications/Notes.app"}],
                        "running": ["Notes"],
                    },
                )

            async def post(self, url: str, headers=None, json=None):
                assert headers["X-Autobots-Token"] == "file-relay-tok"
                if offline_mode:
                    raise httpx.ConnectError("relay down")
                if url.endswith("/open-app"):
                    return FakeResponse(
                        200,
                        {"ok": True, "resolved_name": "Notes", "resolved_path": "/System/Applications/Notes.app"},
                    )
                if url.endswith("/screenshot"):
                    return FakeResponse(
                        200,
                        {
                            "ok": True,
                            "filename": "screenshot_test.png",
                            "size": len(png_bytes),
                            "png_base64": base64.b64encode(png_bytes).decode(),
                        },
                    )
                raise AssertionError(f"Unexpected URL: {url}")

        monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

        s, out = await reg.execute("mac_list_apps", {}, ctx)
        assert s == "ok" and "Notes" in out

        s, out = await reg.execute("mac_open_app", {"app_name": "notes"}, ctx)
        assert s == "ok" and "Opened 'Notes'" in out

        s, out = await reg.execute("mac_screenshot", {}, ctx)
        assert s == "ok" and "[AUTOBOTS_IMAGE:" in out
        shot_file = ws / "screenshot_test.png"
        assert shot_file.read_bytes() == png_bytes

        offline_mode = True
        s, out = await reg.execute("mac_screenshot", {}, ctx)
        assert s == "ok" and "offline or asleep" in out
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_autobots_self_contained_blocks_antigravity(tmp_home: Path) -> None:
    from autobots.agent_loop import AgentRunner
    from autobots.approvals import ApprovalManager
    from autobots.bot_registry import BotRegistry
    from autobots.db import Database
    from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
    from autobots.memory import MemoryManager
    from autobots.ws_hub import WSHub

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "self_contained.db")
    await db.connect()
    try:
        ws = WSHub()
        approvals = ApprovalManager(db, ws)
        approval_calls = 0

        async def track_approval(*_a, **_kw):
            nonlocal approval_calls
            approval_calls += 1
            return True

        approvals.request_approval = track_approval  # type: ignore[method-assign]
        bots = BotRegistry(cfg)
        skills = CuratedSkillManager(cfg)
        router = LLMRouter(cfg, LlamaManager(cfg))
        mem = MemoryManager(db, router)
        reg = ToolRegistry(cfg, db, mem, approvals)
        ctx = ToolExecutionContext(bot_id="optimus", session_id="sc1", sandbox_dir=tmp_home)

        for app_name in ("Antigravity", "Antigravity IDE"):
            s, out = await reg.execute("mac_open_app", {"app_name": app_name}, ctx)
            assert s == "denied" and "self-contained" in out.lower()

        s, out = await reg.execute(
            "mac_type_in_app", {"app_name": "Antigravity", "text": "fix this"}, ctx
        )
        assert s == "denied" and "self-contained" in out.lower()

        s, out = await reg.execute(
            "mac_applescript", {"script": 'tell application "Antigravity" to activate'}, ctx
        )
        assert s == "denied" and "self-contained" in out.lower()

        for bad_cmd in ("open -a Antigravity", "agy status"):
            s, out = await reg.execute("shell_exec", {"command": bad_cmd}, ctx)
            assert s == "denied" and "self-contained" in out.lower()

        assert approval_calls == 0

        # Ordinary command referencing a path containing 'antigravity' must NOT be blocked by policy
        s_ok, out_ok = await reg.execute(
            "shell_exec", {"command": "echo /tmp/.gemini/antigravity/scratch"}, ctx
        )
        assert s_ok == "ok" and "/tmp/.gemini/antigravity/scratch" in out_ok

        # System prompt must enforce self-containment and never instruct calling Antigravity
        runner = AgentRunner(cfg, db, bots, skills, reg, mem, router, ws)
        optimus = bots.get_bot("optimus")
        assert optimus is not None
        sys_prompt = runner._build_system_prompt(optimus, [])
        assert "self-contained" in sys_prompt.lower()
        assert "mac_type_in_app(app_name='Antigravity'" not in sys_prompt
    finally:
        await db.close()











