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
from autobots.knowledge import MAX_KB_FILE_BYTES, KnowledgeManager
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


@pytest.mark.asyncio
async def test_bug_sweep_regressions(tmp_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "reg.db")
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
        tg = TelegramGateway(
            cfg,
            bots,
            runner,
            SwarmOrchestrator(db, bots, runner, router, ws_hub),
            approvals,
            llama,
            mem,
            skills,
            ProactiveScheduler(db, bots, runner, llama, ws_hub),
        )

        # 1. Email addresses must NEVER trigger @bot mentions
        assert wm.parse_mentions("email user@optimus.com and user@example.com") == []
        assert wm.parse_mentions("cc (@perceptor) and email test@wheeljack.io") == ["perceptor"]
        tg_bots, _ = tg._resolve_target_bots(
            123456789, None, "send invite to ceo@perceptor.com and hr@wheeljack.org"
        )
        assert len(tg_bots) == 1

        # 2. Unicode + LIKE wildcards (_, %) in Knowledge Base search
        unicode_doc = await kb.ingest_note(
            scope_type="workspace",
            scope_id="ws_uni",
            title="MLOps 100% Spec",
            content="人工智能系统部署在 Kuala_Lumpur，支持 100% 高可用。",
        )
        uni_hits = await kb.search("人工智能", workspace_id="ws_uni")
        assert len(uni_hits) == 1
        wild_hits = await kb.search("Kuala_Lumpur", workspace_id="ws_uni")
        assert len(wild_hits) == 1
        pct_hits = await kb.search("100%", workspace_id="ws_uni")
        assert len(pct_hits) == 1
        assert await kb.delete_scope("workspace", "ws_uni") == 1
        assert not Path(unicode_doc["storage_path"]).exists()

        # 3. No duplicate user prompt & multi-Mate partial error resilience
        ws = await wm.create_workspace(
            name="Resilience Lab",
            bot_ids=["optimus", "wheeljack"],
            default_bot_id="optimus",
        )
        thr_id = ws["threads"][0]["id"]
        captured_calls: list[list[dict[str, str]]] = []

        async def partial_fail_chat(messages, **_kw):
            captured_calls.append([dict(m) for m in messages])
            sys_txt = messages[0]["content"]
            if sys_txt.startswith("You are Optimus (@optimus)"):
                return LLMResponse(text="Optimus step complete.", model_used="gemini", provider="gemini")
            raise RuntimeError("Simulated Mate 2 timeout")

        monkeypatch.setattr(router, "chat", partial_fail_chat)

        res = await wm.send_message(thr_id, "@optimus @wheeljack run resilient chain")
        assert len(res["replies"]) == 2
        assert res["replies"][0]["sender_bot_id"] == "optimus"
        assert res["replies"][0]["content"] == "Optimus step complete."
        assert res["replies"][1]["sender_bot_id"] == "wheeljack"
        assert "Simulated Mate 2 timeout" in res["replies"][1]["content"]

        # Verify user prompt was NOT duplicated at tail of Optimus's messages
        opt_msgs = captured_calls[0]
        user_turns = [m for m in opt_msgs if m["role"] == "user"]
        assert len(user_turns) == 1
        assert user_turns[0]["content"].count("run resilient chain") == 1

        # Blank message check (must run while thread still exists)
        with pytest.raises(ValueError, match="empty"):
            await wm.send_message(thr_id, "   ")

        # Deleting workspace cleans up scoped knowledge docs + files on disk
        ws_note = await kb.ingest_note("workspace", ws["id"], "Temp Brief", "Secret workspace note")
        assert Path(ws_note["storage_path"]).is_file()
        assert await wm.delete_workspace(ws["id"]) is True
        assert await kb.list_docs("workspace", ws["id"]) == []
        assert not Path(ws_note["storage_path"]).exists()

        # Oversized payload check
        with pytest.raises(ValueError, match="limit"):
            await kb.ingest_bytes("workspace", "ws_big", "huge.txt", b"x" * (MAX_KB_FILE_BYTES + 1))
    finally:
        await db.close()


def test_server_validation_and_bot_kb_cleanup(tmp_home: Path) -> None:
    app = create_app(home=tmp_home, start_background=False)
    with TestClient(app) as client:
        # Empty message returns 400
        ws_list = client.get("/api/workspaces").json()["workspaces"]
        thr_id = ws_list[0]["threads"][0]["id"]
        empty_resp = client.post(f"/api/threads/{thr_id}/messages", json={"content": "   "})
        assert empty_resp.status_code == 400

        # Oversized upload returns 413
        big_resp = client.post(
            "/api/knowledge/upload",
            data={"scope_type": "workspace", "scope_id": ws_list[0]["id"]},
            files={"file": ("big.txt", b"a" * (MAX_KB_FILE_BYTES + 10), "text/plain")},
        )
        assert big_resp.status_code == 413

        # Delete custom bot cleans up its scoped knowledge docs & file
        b_resp = client.post(
            "/api/bots",
            json={"name": "KBTestBot", "role": "Tester", "avatar": "🧪"},
        )
        assert b_resp.status_code == 200
        bid = b_resp.json()["id"]
        up = client.post(
            "/api/knowledge/upload",
            data={"scope_type": "bot", "scope_id": bid},
            files={"file": ("bot_note.md", b"Private knowledge for KBTestBot.", "text/markdown")},
        )
        assert up.status_code == 200
        storage_path = Path(up.json()["storage_path"])
        assert storage_path.is_file()

        del_b = client.delete(f"/api/bots/{bid}")
        assert del_b.status_code == 200
        assert client.get(f"/api/knowledge?scope_type=bot&scope_id={bid}").json()["docs"] == []
        assert not storage_path.exists()


@pytest.mark.asyncio
async def test_scheduler_cron_notifies_start_and_finish(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "cron.db")
    await db.connect()
    try:
        bots = BotRegistry(cfg)
        llama = LlamaManager(cfg)
        router = LLMRouter(cfg, llama)
        ws_hub = WSHub()
        mem = MemoryManager(db, router)
        tools = ToolRegistry(cfg, db, mem, ApprovalManager(db, ws_hub))
        runner = AgentRunner(cfg, db, bots, CuratedSkillManager(cfg), tools, mem, router, ws_hub)
        sched = ProactiveScheduler(db, bots, runner, llama, ws_hub)

        notified: list[tuple[str, str]] = []

        async def fake_notify(bot_id: str, msg: str) -> None:
            notified.append((bot_id, msg))

        sched.set_notifier(fake_notify)

        async def fake_chat(messages=None, **_kw):
            return LLMResponse(text="OUT_OF_CAPACITY at 23:59", model_used="gemini", provider="gemini")

        monkeypatch.setattr(router, "chat", fake_chat)

        job = await sched.create_job("bumblebee", "OCI Check", "0 */2 * * *", "Check OCI capacity")
        res1 = await sched.run_job_now(job["id"])
        assert res1["result"] == "OUT_OF_CAPACITY at 23:59"
        assert len(notified) == 2
        assert notified[0][1].startswith("▶️ Cron started: 'OCI Check'")
        assert notified[1][1].startswith("✅ Cron finished: 'OCI Check'")
        assert "OUT_OF_CAPACITY at 23:59" in notified[1][1]

        async def fail_chat(messages=None, **_kw):
            raise RuntimeError("API timeout")

        monkeypatch.setattr(router, "chat", fail_chat)
        notified.clear()
        res2 = await sched.run_job_now(job["id"])
        assert "API timeout" in res2["result"]
        assert len(notified) == 2
        assert notified[0][1].startswith("▶️ Cron started")
        assert notified[1][1].startswith("❌ Cron failed")
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_swarm_notifies_telegram_on_start_and_finish_from_web(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import json

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "swarm_notify.db")
    await db.connect()
    try:
        bots = BotRegistry(cfg)
        llama = LlamaManager(cfg)
        router = LLMRouter(cfg, llama)
        ws_hub = WSHub()
        mem = MemoryManager(db, router)
        approvals = ApprovalManager(db, ws_hub)
        skills = CuratedSkillManager(cfg)
        tools = ToolRegistry(cfg, db, mem, approvals)
        runner = AgentRunner(cfg, db, bots, skills, tools, mem, router, ws_hub)
        swarm = SwarmOrchestrator(db, bots, runner, router, ws_hub)
        tg = TelegramGateway(
            cfg,
            bots,
            runner,
            swarm,
            approvals,
            llama,
            mem,
            skills,
            ProactiveScheduler(db, bots, runner, llama, ws_hub),
        )

        sent: list[tuple[str, int | None]] = []

        async def fake_send(text: str, chat_id: int | None = None) -> None:
            sent.append((text, chat_id))

        monkeypatch.setattr(tg, "send_owner_message", fake_send)
        swarm.set_start_callback(tg._notify_swarm_start)
        swarm.set_completion_callback(tg._notify_swarm_done)

        async def fake_chat(messages=None, **_kw):
            last = (messages or [{}])[-1].get("content", "")
            if "Return ONLY valid JSON array" in last:
                return LLMResponse(
                    text=json.dumps([{"worker_bot_id": "wheeljack", "title": "Check", "instruction": "Check status"}]),
                    model_used="gemini",
                    provider="gemini",
                )
            return LLMResponse(text="Final swarm deliverable ready.", model_used="gemini", provider="gemini")

        monkeypatch.setattr(router, "chat", fake_chat)

        run = await swarm.start_swarm(
            goal="Verify swarm notifications",
            coordinator_bot_id="optimus",
            worker_bot_ids=["wheeljack"],
            source_channel="web",
        )
        task = swarm._active_tasks.get(run["id"])
        if task:
            await asyncio.wait_for(task, timeout=10.0)

        assert len(sent) == 2
        assert sent[0][0].startswith("🛸 Swarm started:")
        assert "(via web)" in sent[0][0]
        assert sent[1][0].startswith("✅ Swarm finished:")
        assert "Final swarm deliverable ready." in sent[1][0]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_mac_cleaner_scan_and_clean_guards(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    cfg = ConfigManager(tmp_home)
    cfg.save_config({"native_mac_bridge_url": "http://127.0.0.1:8788"})
    monkeypatch.setenv("AUTOBOTS_NATIVE_BRIDGE_URL", "http://127.0.0.1:8788")
    monkeypatch.setenv("AUTOBOTS_NATIVE_BRIDGE_TOKEN", "tok_test_123")

    db = Database(tmp_home / "cleaner.db")
    await db.connect()
    try:
        ws_hub = WSHub()
        approvals = ApprovalManager(db, ws_hub)
        reg = ToolRegistry(
            cfg,
            db,
            MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg))),
            approvals,
        )
        ctx = ToolExecutionContext(bot_id="wreckgar", session_id="s_cln", sandbox_dir=tmp_home)

        calls: list[tuple[str, dict]] = []

        class FakeResp:
            def __init__(self, status_code: int, data: dict) -> None:
                self.status_code = status_code
                self._data = data
                self.content = b"{}"
                self.text = "{}"

            def json(self):
                return self._data

        class FakeAsyncClient:
            def __init__(self, **_kw) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                return False

            async def post(self, url: str, headers=None, json=None):
                calls.append((url, json or {}))
                if url.endswith("/cleaner/scan"):
                    return FakeResp(
                        200,
                        {
                            "ok": True,
                            "disk_free_gb": 48.5,
                            "trash_mb": 120.0,
                            "leftover_count": 1,
                            "total_leftover_mb": 250.4,
                            "leftovers": [
                                {
                                    "category": "Application Support",
                                    "name": "OldRemovedApp",
                                    "path": "/Users/demo/Library/Application Support/OldRemovedApp",
                                    "size_mb": 250.4,
                                    "reason": "No matching installed app found",
                                }
                            ],
                            "homebrew": {
                                "installed": True,
                                "cache_path": "/Users/demo/Library/Caches/Homebrew",
                                "cache_mb": 85.2,
                                "cleanup_dry_run": "Would remove: foo.tar.gz (85.2 MB)",
                                "autoremove_dry_run": "Would autoremove: libold",
                                "doctor": "Your system is ready to brew.",
                                "doctor_ok": True,
                            },
                        },
                    )
                return FakeResp(
                    200,
                    {
                        "ok": True,
                        "trashed": [
                            {
                                "path": "/Users/demo/Library/Application Support/OldRemovedApp",
                                "size_mb": 250.4,
                            }
                        ],
                        "skipped": [],
                        "freed_mb_estimate": 250.4,
                        "brew_output": "brew cleanup -s (exit 0):\nRemoved 85.2 MB",
                    },
                )

        monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

        status, scan_out = await reg.execute("mac_cleaner_scan", {}, ctx)
        assert status == "ok"
        assert "OldRemovedApp" in scan_out
        assert "250.4 MB" in scan_out
        assert "Homebrew Audit" in scan_out
        assert "Your system is ready to brew." in scan_out

        # Unsafe paths must be rejected BEFORE any approval or bridge call
        s_bad, bad_out = await reg.execute("mac_cleaner_clean", {"paths": ["/System/Library/Core"]}, ctx)
        assert s_bad == "denied"
        assert "protected" in bad_out.lower() or "refused" in bad_out.lower()

        s_ssh, _ = await reg.execute("mac_cleaner_clean", {"paths": ["/Users/demo/.ssh/id_rsa"]}, ctx)
        assert s_ssh == "denied"

        # Denied approval does NOT call /cleaner/clean
        async def deny_once(*_a, **_kw):
            return False

        approvals.request_approval = deny_once  # type: ignore[method-assign]
        s_den, _ = await reg.execute(
            "mac_cleaner_clean",
            {"paths": ["/Users/demo/Library/Application Support/OldRemovedApp"]},
            ctx,
        )
        assert s_den == "denied"
        assert all(not u.endswith("/cleaner/clean") for u, _ in calls)

        # Approved call moves to Trash + runs brew_cleanup cleanly
        async def approve_once(*_a, **_kw):
            return True

        approvals.request_approval = approve_once  # type: ignore[method-assign]
        s_ok, clean_out = await reg.execute(
            "mac_cleaner_clean",
            {
                "paths": ["/Users/demo/Library/Application Support/OldRemovedApp"],
                "brew_cleanup": True,
            },
            ctx,
        )
        assert s_ok == "ok"
        assert "Moved to Trash (recoverable)" in clean_out
        assert "brew cleanup -s" in clean_out
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_gemini_attaches_skip_thought_signature_on_local_fallback(tmp_home: Path, monkeypatch) -> None:
    """When prior tool_calls lack a thought_signature (e.g. local llama.cpp Step 1),
    Gemini fallback must attach skip_thought_signature_validator on the first call
    while preserving genuine thought_signatures."""
    from types import SimpleNamespace
    from google import genai
    from autobots.llm_router import _SKIP_THOUGHT_SIGNATURE

    cfg_mgr = ConfigManager(tmp_home)
    cfg_mgr.set_secrets({"GEMINI_API_KEY": "test-key"})
    router = LLMRouter(cfg_mgr, LlamaManager(cfg_mgr))

    captured_contents: list = []

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            captured_contents.append(contents)
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=SimpleNamespace(
                            parts=[SimpleNamespace(text="Done", thought=False, function_call=None)]
                        )
                    )
                ]
            )

    class FakeGenAIClient:
        def __init__(self, api_key: str):
            self.models = FakeModels()

    monkeypatch.setattr(genai, "Client", FakeGenAIClient)

    messages = [
        {"role": "system", "content": "You are Optimus."},
        {"role": "user", "content": "List installed apps"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "tc_1", "name": "mac_list_apps", "arguments": {}, "thought_signature": None},
                {"id": "tc_2", "name": "mac_ping", "arguments": {}, "thought_signature": None},
            ],
        },
        {"role": "tool", "name": "mac_list_apps", "tool_call_id": "tc_1", "content": "Safari\nXcode"},
        {"role": "tool", "name": "mac_ping", "tool_call_id": "tc_2", "content": "pong"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "tc_3", "name": "mac_disk", "arguments": {}, "thought_signature": b"real_sig"}
            ],
        },
        {"role": "tool", "name": "mac_disk", "tool_call_id": "tc_3", "content": "100GB free"},
    ]

    resp = await router._call_gemini(messages, [], "gemini-3.5-flash-lite", [], 0.2)
    assert resp.text == "Done"
    assert len(captured_contents) == 1
    sent = captured_contents[0]
    model_turns = [c for c in sent if c.role == "model"]
    assert len(model_turns) == 2

    # First turn came from local llama.cpp -> first function_call gets skip validator, second stays None
    first_parts = model_turns[0].parts
    assert first_parts[0].function_call.name == "mac_list_apps"
    assert first_parts[0].thought_signature == _SKIP_THOUGHT_SIGNATURE
    assert first_parts[1].function_call.name == "mac_ping"
    assert first_parts[1].thought_signature is None

    # Second turn had a real Gemini signature -> preserved intact
    second_parts = model_turns[1].parts
    assert second_parts[0].function_call.name == "mac_disk"
    assert second_parts[0].thought_signature == b"real_sig"


@pytest.mark.asyncio
async def test_local_trimmer_preserves_last_user_message_for_jinja(tmp_home: Path, monkeypatch) -> None:
    """Oversized tool output must trim tool content rather than popping the trailing user message."""
    import httpx

    cfg_mgr = ConfigManager(tmp_home)
    cfg_mgr.save_config({"llama_ctx_size": 2048})
    router = LLMRouter(cfg_mgr, LlamaManager(cfg_mgr))

    captured_payloads: list[dict] = []

    class FakeResp:
        status_code = 200
        text = "ok"

        def json(self):
            return {
                "model": "local-gguf",
                "choices": [{"message": {"content": "Found apps."}}],
                "usage": {},
            }

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json):
            captured_payloads.append(json)
            return FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    huge_apps = "\n".join(f"Application_{i}.app" for i in range(1500))  # > 20k chars
    messages = [
        {"role": "system", "content": "You are Optimus."},
        {"role": "user", "content": "Old question"},
        {"role": "assistant", "content": "Old answer"},
        {"role": "user", "content": "List all installed apps on my Mac"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "tc_1", "name": "mac_list_apps", "arguments": {}}],
        },
        {"role": "tool", "name": "mac_list_apps", "tool_call_id": "tc_1", "content": huge_apps},
    ]

    resp = await router._call_local(messages, [], 0.2)
    assert resp.text == "Found apps."
    assert len(captured_payloads) == 1
    sent_msgs = captured_payloads[0]["messages"]
    roles = [m["role"] for m in sent_msgs]
    assert "user" in roles
    assert any(m["role"] == "user" and "List all installed apps" in m["content"] for m in sent_msgs)
    tool_msgs = [m for m in sent_msgs if m["role"] == "tool"]
    assert len(tool_msgs) == 1
    assert "...[trimmed for local context]" in tool_msgs[0]["content"]
    assert len(tool_msgs[0]["content"]) < len(huge_apps)


@pytest.mark.asyncio
async def test_unified_semantic_kb_list_search_toggle_delete(tmp_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3

    # Build a synthetic knowledge_base.db matching local_kb.py schema (without enabled column to test migration)
    skb_path = tmp_home / "knowledge_base.db"
    con = sqlite3.connect(str(skb_path))
    con.execute(
        """
        CREATE TABLE kb_docs (
            doc_key TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            source TEXT NOT NULL,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            embedded_count INTEGER NOT NULL DEFAULT 0,
            total_chars INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """
    )
    con.execute(
        """
        CREATE TABLE kb_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_key TEXT NOT NULL,
            filename TEXT NOT NULL,
            chunk_idx INTEGER NOT NULL,
            content TEXT NOT NULL,
            embedding_json TEXT NOT NULL DEFAULT ''
        )
        """
    )
    con.execute(
        """
        CREATE VIRTUAL TABLE kb_chunks_fts USING fts5(
            content, filename, content='kb_chunks', content_rowid='id'
        )
        """
    )
    con.execute(
        "INSERT INTO kb_docs (doc_key, filename, source, chunk_count, embedded_count, total_chars, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("hb00073.pdf", "HB00073.pdf", "mac_downloads", 1, 1, 120, "2026-12-23T09:00:00+00:00"),
    )
    cur = con.execute(
        "INSERT INTO kb_chunks (doc_key, filename, chunk_idx, content, embedding_json) VALUES (?, ?, ?, ?, ?)",
        ("hb00073.pdf", "HB00073.pdf", 1, "House Bill 73 regulates artificial intelligence in the Philippines.", ""),
    )
    con.execute(
        "INSERT INTO kb_chunks_fts(rowid, content, filename) VALUES (?, ?, ?)",
        (cur.lastrowid, "House Bill 73 regulates artificial intelligence in the Philippines.", "HB00073.pdf"),
    )
    con.commit()
    con.close()

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "kb_unified.db")
    await db.connect()
    try:
        kb = KnowledgeManager(cfg, db)
        # Avoid hitting live Nomic embedder during unit tests
        async def _no_embed(_query: str):
            return None

        monkeypatch.setattr(kb, "_embed_query_nomic", _no_embed)

        ws_only = await kb.list_docs(scope_type="workspace", scope_id="ws_1", include_global=False)
        assert ws_only == []

        gdocs = await kb.list_docs(scope_type="global")
        assert len(gdocs) == 1
        assert gdocs[0]["filename"] == "HB00073.pdf"
        assert gdocs[0]["scope_type"] == "global"
        assert gdocs[0]["enabled"] == 1
        assert gdocs[0]["embedded_count"] == 1

        combined = await kb.list_docs(scope_type="workspace", scope_id="ws_1", include_global=True)
        assert len(combined) == 1

        hits = await kb.search("artificial intelligence Philippines", workspace_id="ws_1", limit=5)
        assert len(hits) == 1
        assert hits[0]["citation"] == "[Source: HB00073.pdf, chunk 1]"

        # Mute hides from search
        toggled = await kb.toggle_doc(gdocs[0]["id"], False)
        assert toggled is not None and toggled["enabled"] == 0
        assert await kb.search("artificial intelligence Philippines", workspace_id="ws_1", limit=5) == []

        # Re-enable restores search
        await kb.toggle_doc(gdocs[0]["id"], True)
        assert len(await kb.search("artificial intelligence Philippines", workspace_id="ws_1", limit=5)) == 1

        # Delete removes from knowledge_base.db
        assert await kb.delete_doc(gdocs[0]["id"]) is True
        assert await kb.list_docs(scope_type="global") == []
        assert await kb.delete_doc(gdocs[0]["id"]) is False
    finally:
        await db.close()


def test_extract_sections_pdf_ocr_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    import autobots.knowledge as knowledge_mod

    class _FakePage:
        def extract_text(self) -> str:
            return ""

    class _FakeReader:
        def __init__(self, _stream):
            self.pages = [_FakePage()]

    called = {"ocr": 0}

    def _fake_ocr(_raw: bytes, max_pages: int = 25, dpi: int = 180):
        called["ocr"] += 1
        return [("p.1 (OCR)", "Scanned contract text extracted via OCR.")]

    import pypdf

    monkeypatch.setattr(pypdf, "PdfReader", _FakeReader)
    monkeypatch.setattr(knowledge_mod, "_ocr_pdf_bytes", _fake_ocr)

    sections = knowledge_mod.extract_sections("scan.pdf", b"%PDF-1.4 fake", "application/pdf")
    assert called["ocr"] == 1
    assert sections == [("p.1 (OCR)", "Scanned contract text extracted via OCR.")]


@pytest.mark.asyncio
async def test_llm_router_policy_override_flash_vs_pro(tmp_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = ConfigManager(tmp_home)
    cfg.save_config(
        {
            "lock_local_llm": False,
            "default_gemini_flash": "gemini-flash-test",
            "default_gemini_pro": "gemini-pro-test",
        }
    )
    cfg.set_secrets({"GEMINI_API_KEY": "fake-key"})
    llama = LlamaManager(cfg)

    async def _local_ok() -> bool:
        return True

    monkeypatch.setattr(llama, "is_healthy", _local_ok)
    router = LLMRouter(cfg, llama)

    assert await router.choose_provider("flash", [{"role": "user", "content": "hi"}], gemini_tier="pro") == (
        "gemini",
        "gemini-flash-test",
    )
    assert await router.choose_provider("pro", [{"role": "user", "content": "hi"}], gemini_tier="flash") == (
        "gemini",
        "gemini-pro-test",
    )
    assert await router.choose_provider("local", [{"role": "user", "content": "hi"}], gemini_tier="pro") == (
        "local",
        "local/llama.cpp",
    )
    assert await router.choose_provider("gemini", [{"role": "user", "content": "hi"}], gemini_tier="pro") == (
        "gemini",
        "gemini-pro-test",
    )


@pytest.mark.asyncio
async def test_self_upgrade_stage_verify_auto_rollback_and_watchdog(tmp_home: Path) -> None:
    import json
    import sys
    from autobots.self_upgrade import SelfUpgradeManager, run_watchdog_once

    repo = tmp_home / "fake_repo"
    mod_dir = repo / "backend" / "autobots"
    tests_dir = repo / "tests"
    mod_dir.mkdir(parents=True)
    tests_dir.mkdir(parents=True)
    target = mod_dir / "sample_mod.py"
    target.write_text("VALUE = 1\n", encoding="utf-8")

    cfg = ConfigManager(tmp_home)
    mgr = SelfUpgradeManager(cfg, repo_root=repo)

    # Blocked sensitive file & outside root
    with pytest.raises(PermissionError):
        mgr.preview_changes([{"path": str(mod_dir / ".env"), "content": "SECRET=1"}])
    with pytest.raises(PermissionError):
        mgr.preview_changes([{"path": "/etc/hosts", "content": "nope"}])

    # Valid edit creates snapshot, writes, passes py_compile
    ok_res = mgr.apply_with_backup(
        [{"path": "backend/autobots/sample_mod.py", "target": "VALUE = 1", "replacement": "VALUE = 2"}],
        reason="Bump value to 2",
        run_tests=False,
    )
    assert ok_res["ok"] is True
    assert ok_res["rolled_back"] is False
    assert ok_res["verify"]["compile_ok"] is True
    assert target.read_text(encoding="utf-8") == "VALUE = 2\n"
    assert "-VALUE = 1" in ok_res["diff"] and "+VALUE = 2" in ok_res["diff"]
    sid = ok_res["snapshot_id"]

    # Broken syntax edit automatically rolls back to VALUE = 2
    bad_res = mgr.apply_with_backup(
        [{"path": "backend/autobots/sample_mod.py", "content": "def broken(:\n"}],
        reason="Broken edit",
        run_tests=False,
    )
    assert bad_res["ok"] is False
    assert bad_res["rolled_back"] is True
    assert target.read_text(encoding="utf-8") == "VALUE = 2\n"

    # Manual restore brings back VALUE = 1
    rest = mgr.restore_snapshot(sid)
    assert rest["ok"] is True
    assert target.read_text(encoding="utf-8") == "VALUE = 1\n"

    # Watchdog auto-rolls back when healthcheck fails (uses unreachable localhost port 1)
    ok2 = mgr.apply_with_backup(
        [{"path": "backend/autobots/sample_mod.py", "target": "VALUE = 1", "replacement": "VALUE = 99"}],
        reason="Upgrade to 99",
        run_tests=False,
    )
    assert target.read_text(encoding="utf-8") == "VALUE = 99\n"
    snap_dir = mgr.backups_dir / ok2["snapshot_id"]
    wres = run_watchdog_once(
        snapshot_dir=snap_dir,
        health_url="http://127.0.0.1:1/api/health",
        restart_cmd=[sys.executable, "-c", "pass"],
        timeout_s=0.3,
        poll_interval_s=0.05,
        log_path=cfg.logs_dir / "self_upgrade.log",
    )
    assert wres["status"] == "rolled_back"
    assert wres["rolled_back"] is True
    assert target.read_text(encoding="utf-8") == "VALUE = 1\n"
    saved = json.loads((snap_dir / "result.json").read_text(encoding="utf-8"))
    assert saved["rolled_back"] is True


@pytest.mark.asyncio
async def test_self_upgrade_tool_dispatch_and_approval_gate(tmp_home: Path) -> None:
    import json

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "upg_tool.db")
    await db.connect()
    try:
        hub = WSHub()
        approvals = ApprovalManager(db, hub)
        calls: list[tuple[str, str]] = []

        async def _deny(bot_id: str, session_id: str, tool_name: str, arguments: dict, reason: str) -> bool:
            calls.append((tool_name, reason))
            return False

        approvals.request_approval = _deny  # type: ignore[method-assign]
        mem = MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg)))
        reg = ToolRegistry(cfg, db, mem, approvals)
        ctx = ToolExecutionContext(bot_id="wheeljack", session_id="s_1", sandbox_dir=tmp_home)

        status, out = await reg.execute("self_upgrade", {"action": "status"}, ctx)
        assert status == "ok"
        parsed = json.loads(out)
        assert "allowed_roots" in parsed

        # stage_edit must request approval and block when denied
        sample = tmp_home / "custom" / "tools" / "demo_upg.py"
        sample.parent.mkdir(parents=True, exist_ok=True)
        sample.write_text("X = 1\n", encoding="utf-8")
        st2, out2 = await reg.execute(
            "self_upgrade",
            {
                "action": "stage_edit",
                "reason": "test denial",
                "edits": [{"path": str(sample), "target": "X = 1", "replacement": "X = 2"}],
            },
            ctx,
        )
        assert st2 == "denied"
        assert calls and calls[0][0] == "self_upgrade"
        assert sample.read_text(encoding="utf-8") == "X = 1\n"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_agent_loop_synthesizes_final_answer_when_max_iterations_hit(tmp_home: Path) -> None:
    from autobots.llm_router import ToolCallRequest

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "synth.db")
    await db.connect()
    try:
        hub = WSHub()
        bots = BotRegistry(cfg)
        skills = CuratedSkillManager(cfg)
        approvals = ApprovalManager(db, hub)
        router = LLMRouter(cfg, LlamaManager(cfg))
        mem = MemoryManager(db, router)
        tools = ToolRegistry(cfg, db, mem, approvals)
        runner = AgentRunner(cfg, db, bots, skills, tools, mem, router, hub)

        calls = {"tool_mode": 0, "synth_mode": 0}

        async def _fake_chat(messages, tools=None, **_kw):
            if tools:
                calls["tool_mode"] += 1
                return LLMResponse(
                    text="",
                    model_used="qwen3-4b",
                    provider="local",
                    tool_calls=[
                        ToolCallRequest(
                            id=f"tc_{calls['tool_mode']}",
                            name="memory_recall",
                            arguments={"query": f"red team {calls['tool_mode']}"},
                        )
                    ],
                )
            calls["synth_mode"] += 1
            return LLMResponse(
                text="Here is a structured recommendation for building a red-teaming agent.",
                model_used="qwen3-4b",
                provider="local",
                tool_calls=[],
            )

        router.chat = _fake_chat  # type: ignore[method-assign]
        res = await runner.run_turn(
            bot_id="optimus",
            user_message="i want to create a red teaming agent. please recommend",
            policy_override="local",
            max_iterations=8,
        )
        assert calls["tool_mode"] == 4
        assert calls["synth_mode"] == 1
        assert "Reached maximum tool iterations" not in res["text"]
        assert "red-teaming agent" in res["text"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_web_search_filters_unrelated_bing_rss_spam(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    bing_spam = """<?xml version="1.0" encoding="utf-8" ?>
    <rss version="2.0"><channel>
      <item><title>Verify your YouTube account - Google Help</title><link>https://support.google.com/youtube/answer/171664</link><description>Verify your channel with a phone number.</description></item>
      <item><title>Windows File Recovery Guide</title><link>https://www.tenforums.com/recovery</link><description>Recover deleted files in Windows 10.</description></item>
    </channel></rss>"""

    gnews_good = """<?xml version="1.0" encoding="utf-8" ?>
    <rss version="2.0"><channel>
      <item><title>NIST AI Red Teaming Framework Guide</title><link>https://example.org/nist-red-team</link><description>Best practices for AI red teaming.</description></item>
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
            if "bing.com" in url:
                return FakeResp(bing_spam)
            return FakeResp(gnews_good)

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    cfg = ConfigManager(tmp_home)
    db = Database(tmp_home / "ws_filter.db")
    await db.connect()
    try:
        hub = WSHub()
        approvals = ApprovalManager(db, hub)
        mem = MemoryManager(db, LLMRouter(cfg, LlamaManager(cfg)))
        reg = ToolRegistry(cfg, db, mem, approvals)
        ctx = ToolExecutionContext(bot_id="optimus", session_id="s_1", sandbox_dir=tmp_home)
        status, out = await reg.execute(
            "web_search",
            {"query": "AI red teaming frameworks NIST", "max_results": 3},
            ctx,
        )
        assert status == "ok"
        assert "YouTube" not in out
        assert "Windows File Recovery" not in out
        assert "NIST AI Red Teaming Framework Guide" in out
    finally:
        await db.close()
