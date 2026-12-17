"""Tests for Phase 1 (Workspaces & Multi-Mate @mentions) and Phase 2 (Knowledge Base RAG)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from autobots.agent_loop import AgentRunner
from autobots.approvals import ApprovalManager
from autobots.bot_registry import BotRegistry
from autobots.config import ConfigManager
from autobots.db import Database
from autobots.knowledge import KnowledgeManager
from autobots.library.curated_skills import CuratedSkillManager
from autobots.library.curated_tools import ToolExecutionContext, ToolRegistry
from autobots.llama_manager import LlamaManager
from autobots.llm_router import LLMResponse, LLMRouter
from autobots.memory import MemoryManager
from autobots.scheduler import ProactiveScheduler
from autobots.server import create_app
from autobots.swarm import SwarmOrchestrator
from autobots.telegram_gateway import TelegramGateway
from autobots.workspaces import WorkspaceManager
from autobots.ws_hub import WSHub


@pytest.fixture()
def tmp_home(tmp_path: Path) -> Path:
    home = tmp_path / "autobots_home"
    home.mkdir(parents=True, exist_ok=True)
    return home


def _make_docx_bytes(paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_knowledge_ingestion_search_toggle_delete_and_tool(tmp_home: Path) -> None:
    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "kb.db")
    await db.connect()
    try:
        kb = KnowledgeManager(cfg, db)
        note = await kb.ingest_note(
            scope_type="workspace",
            scope_id="ws_demo",
            title="Kubernetes Sizing SOP",
            content="Always reserve 2 GB swap on 1 GB Azure B2ats_v2 nodes running Autobots.",
        )
        assert note["chunk_count"] >= 1

        docx_bytes = _make_docx_bytes(
            [
                "Project Falcon Contract Renewal Guidelines",
                "Legal Counsel must approve discounts above 25 percent.",
            ]
        )
        docx_doc = await kb.ingest_bytes(
            scope_type="bot",
            scope_id="ratchet",
            filename="falcon_contract.docx",
            raw_bytes=docx_bytes,
        )
        assert docx_doc["chunk_count"] == 1

        # FTS5 query with special punctuation shouldn't crash
        hits = await kb.search(
            'What about Azure B2ats_v2 swap?! "discounts: 25%"',
            workspace_id="ws_demo",
            bot_id="ratchet",
            limit=5,
        )
        assert len(hits) == 2
        citations = {h["citation"] for h in hits}
        assert "[Source: Kubernetes Sizing SOP]" in citations
        assert "[Source: falcon_contract]" in citations

        # Muting disables retrieval
        await kb.toggle_doc(note["id"], False)
        hits_after_mute = await kb.search("Azure B2ats_v2 swap", workspace_id="ws_demo")
        assert hits_after_mute == []

        # ToolRegistry knowledge_search uses workspace_id and bot_id
        await kb.toggle_doc(note["id"], True)
        reg = ToolRegistry(
            cfg,
            db,
            MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg))),
            ApprovalManager(db, WSHub()),
            knowledge_mgr=kb,
        )
        ctx = ToolExecutionContext(
            bot_id="ratchet",
            session_id="thr_1",
            sandbox_dir=tmp_home,
            workspace_id="ws_demo",
        )
        s, out = await reg.execute("knowledge_search", {"query": "discounts 25 percent"}, ctx)
        assert s == "ok"
        assert "[Source: falcon_contract]" in out

        assert await kb.delete_doc(docx_doc["id"]) is True
        assert len(await kb.list_docs(scope_type="bot", scope_id="ratchet")) == 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_workspace_multi_mate_mentions_handoff_and_rag(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "ws.db")
    await db.connect()
    try:
        bots = BotRegistry(cfg)
        llama = LlamaManager(cfg)
        router = LLMRouter(cfg, llama)
        ws_hub = WSHub()
        mem = MemoryManager(db, router)
        approvals = ApprovalManager(db, ws_hub)
        skills = CuratedSkillManager(cfg)
        kb = KnowledgeManager(cfg, db)
        tools = ToolRegistry(cfg, db, mem, approvals, knowledge_mgr=kb)
        runner = AgentRunner(cfg, db, bots, skills, tools, mem, router, ws_hub)
        wm = WorkspaceManager(db, bots, runner, kb, ws_hub)

        await wm.ensure_default_workspaces()
        all_ws = await wm.list_workspaces()
        assert len(all_ws) == 3
        names = {w["name"] for w in all_ws}
        assert {"General HQ", "Career & Job Hunt", "Research & Projects"} <= names

        hq = next(w for w in all_ws if w["name"] == "General HQ")
        await kb.ingest_note(
            scope_type="workspace",
            scope_id=hq["id"],
            title="Launch Checklist",
            content="Milestone alpha ships on Friday with zero downtime.",
        )

        seen_systems: list[str] = []

        async def fake_chat(messages, **_kw):
            sys_txt = messages[0]["content"]
            seen_systems.append(sys_txt)
            last_user = messages[-1]["content"]
            if sys_txt.startswith("You are Perceptor (@perceptor)"):
                return LLMResponse(
                    text="Research verified: Milestone alpha ships Friday [Source: Launch Checklist].\nHANDOFF @bumblebee: Schedule the Friday check-in.",
                    model_used="gemini-3.5-flash-lite",
                    provider="gemini",
                )
            if sys_txt.startswith("You are Wheeljack (@wheeljack)"):
                assert "Research verified" in str(messages)
                return LLMResponse(
                    text="Architecture spec drafted based on @perceptor's findings.",
                    model_used="gemini-3.5-flash-lite",
                    provider="gemini",
                )
            return LLMResponse(
                text=f"Calendar invite prepared for: {last_user}",
                model_used="gemini-3.5-flash-lite",
                provider="gemini",
            )

        monkeypatch.setattr(router, "chat", fake_chat)

        thr = await wm.create_thread(hq["id"], title="New Thread", folder_id=hq["folders"][0]["id"])
        res = await wm.send_message(
            thr["id"],
            "@perceptor @wheeljack prepare Friday launch spec and plan",
            max_handoffs=1,
        )
        reply_bots = [r["sender_bot_id"] for r in res["replies"]]
        assert reply_bots == ["perceptor", "wheeljack", "bumblebee"]
        assert res["replies"][2]["handoff_from"] == "perceptor"
        assert res["replies"][0]["citations"][0]["title"] == "Launch Checklist"
        assert "## Grounded Knowledge Base" in seen_systems[0]
        assert res["thread"]["title"].startswith("@perceptor @wheeljack")
    finally:
        await db.close()


def test_telegram_resolve_target_bots_multi_and_single(tmp_home: Path) -> None:
    cfg = ConfigManager(tmp_home)
    bots = BotRegistry(cfg)
    db = Database(tmp_home / "tg.db")
    ws_hub = WSHub()
    router = LLMRouter(cfg, LlamaManager(cfg))
    mem = MemoryManager(db, router)
    tools = ToolRegistry(cfg, db, mem, ApprovalManager(db, ws_hub))
    runner = AgentRunner(cfg, db, bots, CuratedSkillManager(cfg), tools, mem, router, ws_hub)
    tg = TelegramGateway(
        cfg,
        bots,
        runner,
        SwarmOrchestrator(db, bots, runner, router, ws_hub),
        ApprovalManager(db, ws_hub),
        LlamaManager(cfg),
        mem,
        CuratedSkillManager(cfg),
        ProactiveScheduler(db, bots, runner, LlamaManager(cfg), ws_hub),
    )

    multi, prompt = tg._resolve_target_bots(123456789, None, "@perceptor and @wheeljack review this")
    assert multi == ["perceptor", "wheeljack"]
    assert prompt == "@perceptor and @wheeljack review this"

    single, rem = tg._resolve_target_bots(123456789, None, "@bumblebee check outlook")
    assert single == ["bumblebee"]
    assert rem == "check outlook"


def test_workspaces_and_knowledge_rest_api(tmp_home: Path) -> None:
    app = create_app(home=tmp_home, start_background=False)
    with TestClient(app) as client:
        ws_resp = client.get("/api/workspaces")
        assert ws_resp.status_code == 200
        workspaces = ws_resp.json()["workspaces"]
        assert len(workspaces) >= 3
        ws_id = workspaces[0]["id"]

        fld = client.post(f"/api/workspaces/{ws_id}/folders", json={"name": "Client Bids"})
        assert fld.status_code == 200
        fld_id = fld.json()["id"]

        thr = client.post(
            f"/api/workspaces/{ws_id}/threads",
            json={"title": "RFP Q1", "folder_id": fld_id},
        )
        assert thr.status_code == 200
        thr_id = thr.json()["id"]

        up = client.post(
            "/api/knowledge/upload",
            data={"scope_type": "workspace", "scope_id": ws_id, "title": "Bid Rules"},
            files={"file": ("rules.md", b"Submission deadline is 17 January at 5 PM.", "text/markdown")},
        )
        assert up.status_code == 200
        doc_id = up.json()["id"]

        srch = client.get(f"/api/knowledge/search?query=deadline+January&workspace_id={ws_id}")
        assert srch.status_code == 200
        assert srch.json()["hits"][0]["title"] == "Bid Rules"

        msgs = client.get(f"/api/threads/{thr_id}/messages")
        assert msgs.status_code == 200

        assert client.delete(f"/api/knowledge/{doc_id}").status_code == 200
        assert client.delete(f"/api/threads/{thr_id}").status_code == 200
        assert client.delete(f"/api/folders/{fld_id}").status_code == 200
