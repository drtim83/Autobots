"""Comprehensive end-to-end functional test suite across every Autobots feature & endpoint."""

from __future__ import annotations

import asyncio
import io
import time
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from autobots.llm_router import LLMResponse, ToolCallRequest
from autobots.server import create_app


@pytest.fixture
def tmp_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "autobots_e2e_home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("AUTOBOTS_HOME", str(home))
    return home


def test_full_e2e_feature_sweep(tmp_home: Path) -> None:
    app = create_app(home=tmp_home, start_background=False)
    with TestClient(app) as client:
        rt = app.state.rt

        # 1. Health & Prerequisites
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["ok"] is True

        r = client.get("/api/prerequisites")
        assert r.status_code == 200
        assert len(r.json()["checks"]) == 6

        assert client.post("/api/prerequisites/test-gemini", json={}).json()["ok"] is False
        assert client.post("/api/prerequisites/test-telegram", json={}).json()["ok"] is False

        # 2. Settings round-trip (secrets masked + config persisted)
        r = client.put(
            "/api/settings",
            json={
                "secrets": {"GEMINI_API_KEY": "AIzaSyTestKey1234567890"},
                "config": {
                    "telegram_allowed_user_ids": [123456789],
                    "allowed_workspace_roots": [str(tmp_home)],
                    "mcp_servers": [{"name": "local-mcp", "url": "http://127.0.0.1:9000/mcp", "enabled": True}],
                },
                "restart_telegram": False,
            },
        )
        assert r.status_code == 200
        s = client.get("/api/settings").json()
        assert s["secrets"]["GEMINI_API_KEY"]["configured"] is True
        assert "AIza" in s["secrets"]["GEMINI_API_KEY"]["preview"]
        assert s["config"]["telegram_allowed_user_ids"] == [123456789]
        assert len(s["config"]["mcp_servers"]) == 1

        # 3. Bot Fleet full CRUD + Markdown + Duplicate + Delete
        bots = client.get("/api/bots").json()["bots"]
        assert len(bots) == 5

        created = client.post(
            "/api/bots",
            json={
                "name": "Mirage",
                "role": "Stealth Scout",
                "avatar": "🕵️",
                "model_policy": "local",
                "enabled_tools": ["memory_recall", "file_read"],
            },
        ).json()
        assert created["id"] == "mirage"

        upd = client.put("/api/bots/mirage", json={"model_policy": "auto", "heartbeat_minutes": 15}).json()
        assert upd["model_policy"] == "auto"
        assert upd["heartbeat_minutes"] == 15

        md = client.put("/api/bots/mirage/files/SOUL.md", json={"content": "# Mirage\nQuiet and thorough."}).json()
        assert "Quiet and thorough" in md["files"]["SOUL.md"]

        dup = client.post("/api/bots/mirage/duplicate", json={"name": "Mirage Two"}).json()
        assert dup["id"] == "mirage-two"
        assert client.delete("/api/bots/mirage-two").status_code == 200
        assert client.delete("/api/bots/mirage").status_code == 200

        # 4. Curated Library (no remote OpenClaw downloads) + Manual Import (.zip & .py) + Guided Creators + Dry-Run
        lib = client.get("/api/library").json()
        assert lib["external_openclaw_download_enabled"] is False
        assert len(lib["skills"]) == 7

        # Zip skill import
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as zf:
            zf.writestr("my_bundle/SKILL.md", "---\nname: Zip Skill\ndescription: Imported from zip\n---\n# Steps\n1. Test\n")
        zbuf.seek(0)
        prev_sk = client.post(
            "/api/studio/import/skill/preview",
            files={"file": ("bundle.zip", zbuf.read(), "application/zip")},
        )
        assert prev_sk.status_code == 200
        assert prev_sk.json()["slug"] == "zip-skill"
        conf_sk = client.post(
            "/api/studio/import/skill/confirm",
            json={"slug": "zip-skill", "content": prev_sk.json()["content"], "assign_bots": ["optimus"]},
        )
        assert conf_sk.status_code == 200

        # Guided skill + delete
        gsk = client.post(
            "/api/studio/skills/create",
            json={
                "name": "Quick Audit",
                "description": "Audits files",
                "triggers": "When auditing",
                "recommended_tools": ["file_read"],
                "steps": ["Read files", "Report findings"],
                "assign_bots": ["wheeljack"],
            },
        )
        assert gsk.status_code == 200
        assert client.delete("/api/studio/skills/quick-audit").status_code == 200
        assert client.delete("/api/studio/skills/zip-skill").status_code == 200

        # Guided Python/CLI/HTTP tool generation + Dry-Run Sandbox + Confirm + Delete
        for kind in ("python", "cli", "http"):
            gen = client.post(
                "/api/studio/tools/generate",
                json={
                    "name": f"sample_{kind}",
                    "description": f"Sample {kind}",
                    "template_kind": kind,
                    "risk_level": "safe",
                    "params": [{"name": "msg", "type": "string", "description": "text", "required": True}],
                    "python_body": 'return f"py:{args.get(\'msg\')}"',
                    "cli_command": "echo {msg}",
                    "http_url": "https://httpbin.org/get",
                },
            )
            assert gen.status_code == 200
            assert gen.json()["audit"]["valid"] is True

        py_gen = client.post(
            "/api/studio/tools/generate",
            json={
                "name": "echo_tool",
                "description": "Echo test",
                "template_kind": "python",
                "risk_level": "safe",
                "params": [{"name": "msg", "type": "string", "description": "text", "required": True}],
                "python_body": 'return f"echo={args.get(\'msg\')}"',
            },
        ).json()
        dry = client.post(
            "/api/studio/tools/dry-run",
            json={"source_code": py_gen["source_code"], "test_args": {"msg": "ok"}},
        ).json()
        assert dry["ok"] is True
        assert "echo=ok" in dry["output"]

        assert (
            client.post(
                "/api/studio/import/tool/confirm",
                json={"tool_name": "echo_tool", "source_code": py_gen["source_code"], "assign_bots": ["optimus"]},
            ).status_code
            == 200
        )
        assert client.delete("/api/studio/tools/echo_tool").status_code == 200

        # 5. Memory FTS5 (bot-specific + global search across all bots)
        m1 = client.post(
            "/api/memory",
            json={"bot_id": "wheeljack", "content": "Quantum flux capacitor uses 1.21 gigawatts", "tags": "energy", "importance": 8},
        ).json()
        m2 = client.post(
            "/api/memory",
            json={"bot_id": "shared", "content": "Workspace deploys via Netlify", "tags": "ops", "importance": 6},
        ).json()
        # Global search (no bot_id) MUST find wheeljack's memory!
        found_global = client.get("/api/memory?query=gigawatts").json()["memories"]
        assert any(m["id"] == m1["id"] for m in found_global)
        assert client.delete(f"/api/memory/{m1['id']}").status_code == 200
        assert client.delete(f"/api/memory/{m2['id']}").status_code == 200

        # 6. Cron Scheduler CRUD & validation
        bad_cron = client.post(
            "/api/cron",
            json={"bot_id": "bumblebee", "name": "Bad", "cron_expr": "not a cron", "prompt": "hi"},
        )
        assert bad_cron.status_code == 400
        good_cron = client.post(
            "/api/cron",
            json={"bot_id": "bumblebee", "name": "Daily Ping", "cron_expr": "0 9 * * *", "prompt": "Summarize tasks"},
        ).json()
        assert client.post(f"/api/cron/{good_cron['id']}/toggle", json={"enabled": False}).json()["enabled"] == 0
        assert client.delete(f"/api/cron/{good_cron['id']}").status_code == 200

        # 7. Live Chat + Tool Call Execution + Sessions + Tool Runs Audit
        call_seq = 0

        async def mock_chat(messages, **kwargs):
            nonlocal call_seq
            call_seq += 1
            if call_seq == 1:
                return LLMResponse(
                    text="",
                    model_used="mock-flash",
                    provider="gemini",
                    tool_calls=[
                        ToolCallRequest(
                            id="tc_1",
                            name="memory_store",
                            arguments={"content": "Remembered during chat test", "tags": "e2e", "importance": 7},
                        )
                    ],
                )
            return LLMResponse(text="Saved to memory and ready!", model_used="mock-flash", provider="gemini")

        rt.router.chat = AsyncMock(side_effect=mock_chat)
        chat_res = client.post("/api/bots/optimus/chat", json={"message": "Save a test note"}).json()
        assert "Saved to memory" in chat_res["text"]
        assert len(chat_res["tool_calls"]) == 1

        sessions = client.get("/api/sessions?bot_id=optimus").json()["sessions"]
        assert any(sess["id"] == chat_res["session_id"] for sess in sessions)
        msgs = client.get(f"/api/sessions/{chat_res['session_id']}/messages").json()["messages"]
        assert len(msgs) >= 2
        runs = client.get("/api/tool-runs?bot_id=optimus").json()["tool_runs"]
        assert any(tr["tool_name"] == "memory_store" and tr["status"] == "ok" for tr in runs)

        # 8. Swarm API (start + poll + complete)
        async def swarm_mock_chat(messages, **kwargs):
            sys_txt = str(messages[0]["content"])
            if "Return ONLY a JSON array" in sys_txt:
                return LLMResponse(
                    text='[{"worker_bot_id":"perceptor","role":"Fact Check","instruction":"Check facts"}]',
                    model_used="mock",
                    provider="gemini",
                )
            return LLMResponse(text="Swarm e2e completed cleanly.", model_used="mock", provider="gemini")

        rt.router.chat = AsyncMock(side_effect=swarm_mock_chat)
        sw = client.post(
            "/api/swarm",
            json={"goal": "E2E Swarm Verification", "coordinator_bot_id": "optimus", "worker_bot_ids": ["perceptor"]},
        ).json()
        final_sw = sw
        for _ in range(40):
            final_sw = client.get(f"/api/swarm/{sw['id']}").json()
            if final_sw["status"] == "completed":
                break
            time.sleep(0.05)
        assert final_sw["status"] == "completed"
        assert "completed" in final_sw["final_summary"].lower()

        # 9. Llama Status & Models endpoint
        assert client.get("/api/llama/status").status_code == 200
        assert client.get("/api/llama/models").status_code == 200

        # 10. All Docs endpoints
        for slug in ("readme", "prerequisites", "user-guide", "custom-tools"):
            d = client.get(f"/api/docs/{slug}")
            assert d.status_code == 200
            assert "Dr. Timothy Tok" in d.json()["content"]
