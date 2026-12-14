"""Tests for /swarm orchestration, approval gates, sandbox policies, and docs endpoints."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from autobots.agent_loop import AgentRunner
from autobots.approvals import ApprovalManager
from autobots.bot_registry import BotRegistry
from autobots.config import ConfigManager
from autobots.db import Database
from autobots.library.curated_skills import CuratedSkillManager
from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
from autobots.llama_manager import LlamaManager
from autobots.llm_router import LLMResponse, LLMRouter
from autobots.memory import MemoryManager
from autobots.server import create_app
from autobots.swarm import SwarmOrchestrator
from autobots.ws_hub import WSHub


@pytest.fixture
def tmp_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "autobots_home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("AUTOBOTS_HOME", str(home))
    return home


@pytest.mark.asyncio
async def test_swarm_orchestrator_end_to_end(tmp_home: Path) -> None:
    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "swarm.db")
    await db.connect()
    try:
        ws = WSHub()
        llama = LlamaManager(cfg)
        router = LLMRouter(cfg, llama)
        bots = BotRegistry(cfg)
        skills = CuratedSkillManager(cfg)
        memory = MemoryManager(db, router)
        approvals = ApprovalManager(db, ws)
        tools = ToolRegistry(cfg, db, memory, approvals)
        runner = AgentRunner(cfg, db, bots, skills, tools, memory, router, ws)
        swarm = SwarmOrchestrator(db, bots, runner, router, ws)

        async def fake_chat(messages, **kwargs):
            sys_txt = str(messages[0]["content"])
            if "Return ONLY a JSON array" in sys_txt:
                return LLMResponse(
                    text='[{"worker_bot_id":"wheeljack","role":"Code Check","instruction":"Verify architecture"},{"worker_bot_id":"perceptor","role":"Research","instruction":"Summarize standards"}]',
                    model_used="mock-coord",
                    provider="gemini",
                )
            return LLMResponse(
                text="Synthesized or worker finding completed.",
                model_used="mock-worker",
                provider="local",
            )

        router.chat = AsyncMock(side_effect=fake_chat)  # type: ignore[method-assign]

        run = await swarm.start_swarm(
            goal="Evaluate Autobots architecture",
            coordinator_bot_id="optimus",
            worker_bot_ids=["wheeljack", "perceptor"],
        )
        # Wait for background swarm task to finish
        for _ in range(40):
            cur = await swarm.get_run(run["id"])
            if cur and cur["status"] == "completed":
                break
            await asyncio.sleep(0.05)

        final_run = await swarm.get_run(run["id"])
        assert final_run is not None
        assert final_run["status"] == "completed"
        assert len(final_run["tasks"]) == 2
        assert all(t["status"] == "completed" for t in final_run["tasks"])
        assert "completed" in final_run["final_summary"].lower()
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_approvals_and_sandbox_tool_guardrails(tmp_home: Path) -> None:
    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "apr.db")
    await db.connect()
    try:
        ws = WSHub()
        memory = MemoryManager(db)
        approvals = ApprovalManager(db, ws)
        tools = ToolRegistry(cfg, db, memory, approvals)
        bots = BotRegistry(cfg)
        bot = bots.get_bot("wheeljack")
        assert bot is not None

        ctx = ToolExecutionContext(
            bot_id="wheeljack",
            session_id="sess_test",
            sandbox_dir=Path(bot["sandbox_dir"]),
        )

        # Safe write inside bot sandbox works without approval
        st_in, out_in = await tools.execute(
            "file_write", {"path": "notes.txt", "content": "hello sandbox"}, ctx
        )
        assert st_in == "ok"
        assert "Wrote" in out_in

        # Dangerous shell pattern is blocked outright
        st_bad, out_bad = await tools.execute("shell_exec", {"command": "rm -rf /"}, ctx)
        assert st_bad == "denied"
        assert "Blocked dangerous" in out_bad

        # Approval flow: request in background and approve
        async def _approve_soon() -> None:
            for _ in range(40):
                pending = await approvals.list_approvals("pending")
                if pending:
                    await approvals.resolve(pending[0]["id"], approved=True, resolved_by="pytest")
                    return
                await asyncio.sleep(0.02)
            raise AssertionError("No pending approval appeared")

        granted, _ = await asyncio.gather(
            approvals.request_approval(
                "wheeljack",
                "sess_test",
                "shell_exec",
                {"command": "echo hi"},
                "Test",
                timeout_seconds=5.0,
            ),
            _approve_soon(),
        )
        assert granted is True
    finally:
        await db.close()


def test_docs_endpoints(tmp_home: Path) -> None:
    app = create_app(home=tmp_home, start_background=False)
    with TestClient(app) as client:
        for slug in ("readme", "prerequisites", "user-guide", "custom-tools"):
            resp = client.get(f"/api/docs/{slug}")
            assert resp.status_code == 200
            assert "Dr. Timothy Tok" in resp.json()["content"]
