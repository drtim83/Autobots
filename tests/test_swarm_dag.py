"""Tests for Swarm DAG workflows, n8n import/export, step edit/re-run, and cron rescheduling."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from autobots.llm_router import LLMResponse
from autobots.server import create_app
from autobots.swarm_dag import (
    auto_layout_dag,
    downstream_nodes,
    export_n8n_workflow,
    import_n8n_workflow,
    validate_dag,
)


@pytest.fixture
def tmp_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "autobots_dag_home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("AUTOBOTS_HOME", str(home))
    return home


def test_dag_validation_cycle_and_downstream() -> None:
    nodes = [
        {"id": "a", "label": "A", "type": "trigger"},
        {"id": "b", "label": "B", "type": "agent"},
        {"id": "c", "label": "C", "type": "agent"},
        {"id": "d", "label": "D", "type": "merge"},
    ]
    edges = [
        {"source": "a", "target": "b"},
        {"source": "a", "target": "c"},
        {"source": "b", "target": "d"},
        {"source": "c", "target": "d"},
    ]
    norm_n, norm_e = validate_dag(nodes, edges, auto_layout_missing=True)
    assert len(norm_n) == 4
    assert len(norm_e) == 4
    assert norm_n[0]["position"]["x"] < norm_n[1]["position"]["x"] < norm_n[3]["position"]["x"]

    laid_out = auto_layout_dag(norm_n, norm_e)
    assert laid_out[0]["position"]["x"] == 60.0
    assert downstream_nodes("b", norm_n, norm_e) == {"b", "d"}
    assert downstream_nodes("a", norm_n, norm_e) == {"a", "b", "c", "d"}

    # Cycle detection
    with pytest.raises(ValueError, match="cycle"):
        validate_dag(nodes[:2], [{"source": "a", "target": "b"}, {"source": "b", "target": "a"}])

    # Unknown edge target
    with pytest.raises(ValueError, match="unknown target"):
        validate_dag(nodes[:1], [{"source": "a", "target": "missing"}])


def test_n8n_import_export_round_trip() -> None:
    n8n_sample = {
        "name": "Daily Lead Radar",
        "nodes": [
            {
                "id": "1",
                "name": "Schedule Trigger",
                "type": "n8n-nodes-base.scheduleTrigger",
                "position": [100, 200],
                "parameters": {
                    "rule": {
                        "interval": [{"field": "cronExpression", "expression": "0 8 * * 1-5"}]
                    }
                },
            },
            {
                "id": "2",
                "name": "Fetch Page",
                "type": "n8n-nodes-base.httpRequest",
                "position": [350, 200],
                "parameters": {"url": "https://example.com/feed"},
            },
            {
                "id": "3",
                "name": "Has Signal?",
                "type": "n8n-nodes-base.if",
                "position": [600, 200],
                "parameters": {
                    "conditions": {
                        "conditions": [
                            {
                                "operator": {"operation": "contains"},
                                "rightValue": "SIGNAL",
                            }
                        ]
                    }
                },
            },
            {
                "id": "4",
                "name": "Analyze Signal",
                "type": "@n8n/n8n-nodes-langchain.agent",
                "position": [880, 100],
                "parameters": {"text": "Summarize the detected signal."},
            },
            {
                "id": "5",
                "name": "No Signal Note",
                "type": "n8n-nodes-base.executeCommand",
                "position": [880, 320],
                "parameters": {"command": "echo noop"},
            },
            {
                "id": "6",
                "name": "Final Merge",
                "type": "n8n-nodes-base.merge",
                "position": [1160, 200],
                "parameters": {},
            },
            {
                "id": "7",
                "name": "Pipeline Docs",
                "type": "n8n-nodes-base.stickyNote",
                "position": [100, 420],
                "parameters": {"content": "Documentation only"},
            },
        ],
        "connections": {
            "Schedule Trigger": {"main": [[{"node": "Fetch Page", "type": "main", "index": 0}]]},
            "Fetch Page": {"main": [[{"node": "Has Signal?", "type": "main", "index": 0}]]},
            "Has Signal?": {
                "main": [
                    [{"node": "Analyze Signal", "type": "main", "index": 0}],
                    [{"node": "No Signal Note", "type": "main", "index": 0}],
                ]
            },
            "Analyze Signal": {"main": [[{"node": "Final Merge", "type": "main", "index": 0}]]},
            "No Signal Note": {"main": [[{"node": "Final Merge", "type": "main", "index": 0}]]},
        },
    }

    imported = import_n8n_workflow(n8n_sample, default_bot_id="perceptor")
    assert imported["name"] == "Daily Lead Radar"
    assert imported["suggested_cron"] == "0 8 * * 1-5"
    assert len(imported["nodes"]) == 6
    assert any("not auto-executed" in w for w in imported["warnings"])
    assert any("sticky note" in w.lower() for w in imported["warnings"])

    by_label = {n["label"]: n for n in imported["nodes"]}
    assert by_label["Schedule Trigger"]["type"] == "trigger"
    assert by_label["Fetch Page"]["type"] == "tool"
    assert by_label["Fetch Page"]["tool_name"] == "web_fetch"
    assert by_label["Has Signal?"]["type"] == "condition"
    assert by_label["Has Signal?"]["condition_expr"] == "contains:SIGNAL"
    assert by_label["No Signal Note"]["type"] == "agent"
    assert by_label["Final Merge"]["type"] == "merge"

    cond_edges = [e for e in imported["edges"] if e["source"] == by_label["Has Signal?"]["id"]]
    assert {e["condition"] for e in cond_edges} == {"true", "false"}

    # Export and re-import losslessly
    exported = export_n8n_workflow(imported)
    assert exported["name"] == "Daily Lead Radar"
    assert len(exported["nodes"]) == 6
    reimported = import_n8n_workflow(exported, default_bot_id="optimus")
    assert len(reimported["nodes"]) == 6
    re_by_label = {n["label"]: n for n in reimported["nodes"]}
    assert re_by_label["Analyze Signal"]["bot_id"] == "perceptor"
    assert re_by_label["Has Signal?"]["condition_expr"] == "contains:SIGNAL"


def _wait_for_run(client: TestClient, run_id: str, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = client.get(f"/api/swarm/{run_id}")
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] in ("completed", "failed", "stopped"):
            return data
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for swarm run {run_id}")


def test_templates_dag_execution_step_edit_rerun_and_cron_reschedule(tmp_home: Path) -> None:
    app = create_app(home=tmp_home, start_background=False)
    with TestClient(app) as client:
        rt = app.state.rt

        # 1. Starter templates seeded automatically
        wf_resp = client.get("/api/swarm/workflows")
        assert wf_resp.status_code == 200
        wfs = wf_resp.json()["workflows"]
        tpl_ids = {w["id"] for w in wfs if w["is_template"]}
        assert {
            "wf_tpl_job_hunt",
            "wf_tpl_briefing",
            "wf_tpl_prep",
            "wf_tpl_ops",
            "wf_tpl_review",
        }.issubset(tpl_ids)

        # Edit & reset a built-in template
        upd = client.put(
            "/api/swarm/workflows/wf_tpl_briefing",
            json={"description": "Customized briefing"},
        )
        assert upd.status_code == 200
        assert upd.json()["description"] == "Customized briefing"
        rst = client.post("/api/swarm/workflows/wf_tpl_briefing/reset")
        assert rst.status_code == 200
        assert "Collect Gmail" in rst.json()["description"]

        # 2. Create diamond + condition DAG and execute end-to-end
        call_counts: dict[str, int] = {}
        seen_prompts: dict[str, str] = {}

        async def fake_run_turn(bot_id: str, user_message: str, **kwargs):
            ext = kwargs.get("external_ref", "")
            nid = ext.split(":")[-1] if ":" in ext else bot_id
            call_counts[nid] = call_counts.get(nid, 0) + 1
            seen_prompts[nid] = f"{bot_id}::{user_message}"
            if nid == "check_prep":
                return {"text": "FOUND_KEY", "model_used": "mock-local", "provider": "local"}
            return {"text": f"OUTPUT[{nid}] from {bot_id}", "model_used": "mock-local", "provider": "local"}

        rt.runner.run_turn = AsyncMock(side_effect=fake_run_turn)  # type: ignore[method-assign]

        wf_create = client.post(
            "/api/swarm/workflows",
            json={
                "name": "Diamond Condition Test",
                "coordinator_bot_id": "optimus",
                "nodes": [
                    {"id": "start", "label": "Start", "type": "trigger", "bot_id": "optimus"},
                    {"id": "check_prep", "label": "Prep", "type": "agent", "bot_id": "perceptor", "instruction": "Gather {{goal}}"},
                    {"id": "cond", "label": "Has Key?", "type": "condition", "bot_id": "optimus", "condition_expr": "contains:FOUND_KEY"},
                    {"id": "branch_yes_a", "label": "Yes A", "type": "agent", "bot_id": "wheeljack", "instruction": "Do A"},
                    {"id": "branch_yes_b", "label": "Yes B", "type": "agent", "bot_id": "ratchet", "instruction": "Do B"},
                    {"id": "branch_no", "label": "No Path", "type": "agent", "bot_id": "hound", "instruction": "Skip me"},
                    {"id": "final", "label": "Merge", "type": "merge", "bot_id": "optimus", "instruction": "Merge results"},
                ],
                "edges": [
                    {"source": "start", "target": "check_prep"},
                    {"source": "check_prep", "target": "cond"},
                    {"source": "cond", "target": "branch_yes_a", "condition": "true"},
                    {"source": "cond", "target": "branch_yes_b", "condition": "true"},
                    {"source": "cond", "target": "branch_no", "condition": "false"},
                    {"source": "branch_yes_a", "target": "final"},
                    {"source": "branch_yes_b", "target": "final"},
                ],
            },
        )
        assert wf_create.status_code == 200
        wf_id = wf_create.json()["id"]

        run_resp = client.post(f"/api/swarm/workflows/{wf_id}/run", json={"goal": "Test Alpha"})
        assert run_resp.status_code == 200
        run_id = run_resp.json()["id"]

        done = _wait_for_run(client, run_id)
        assert done["status"] == "completed"
        by_nid = {t["node_id"]: t for t in done["tasks"]}
        assert by_nid["check_prep"]["status"] == "completed"
        assert by_nid["cond"]["status"] == "completed"
        assert by_nid["branch_yes_a"]["status"] == "completed"
        assert by_nid["branch_yes_b"]["status"] == "completed"
        assert by_nid["branch_no"]["status"] == "skipped"
        assert by_nid["final"]["status"] == "completed"
        assert call_counts["check_prep"] == 1
        assert call_counts["branch_yes_a"] == 1
        assert call_counts["final"] == 1
        assert "OUTPUT[branch_yes_a]" in seen_prompts["final"]
        assert "OUTPUT[branch_yes_b]" in seen_prompts["final"]

        # 3. Edit mid-DAG step (invalid step_type must be rejected with 400)
        task_a_id = by_nid["branch_yes_a"]["id"]
        bad_edit = client.put(
            f"/api/swarm/{run_id}/tasks/{task_a_id}",
            json={"step_type": "bogus_type"},
        )
        assert bad_edit.status_code == 400
        edit_resp = client.put(
            f"/api/swarm/{run_id}/tasks/{task_a_id}",
            json={"worker_bot_id": "bumblebee", "instruction": "UPDATED INSTRUCTION FOR A"},
        )
        assert edit_resp.status_code == 200

        rerun_resp = client.post(f"/api/swarm/{run_id}/tasks/{task_a_id}/rerun")
        assert rerun_resp.status_code == 200
        done2 = _wait_for_run(client, run_id)
        assert done2["status"] == "completed"
        # Upstream check_prep & sibling branch_yes_b MUST NOT have re-run
        assert call_counts["check_prep"] == 1
        assert call_counts["branch_yes_b"] == 1
        # Edited node & downstream merge MUST have re-run with updated bot & instruction
        assert call_counts["branch_yes_a"] == 2
        assert call_counts["final"] == 2
        assert seen_prompts["branch_yes_a"].startswith("bumblebee::")
        assert "UPDATED INSTRUCTION FOR A" in seen_prompts["branch_yes_a"]

        # 4. Schedule Swarm DAG workflow via cron, reschedule it, and trigger it
        cron_create = client.post(
            "/api/cron",
            json={
                "name": "Morning DAG",
                "cron_expr": "0 8 * * *",
                "target_type": "swarm_workflow",
                "workflow_id": wf_id,
                "prompt": "Scheduled Run",
            },
        )
        assert cron_create.status_code == 200
        job = cron_create.json()
        old_next = job["next_run_at"]

        cron_upd = client.put(
            f"/api/cron/{job['id']}",
            json={"cron_expr": "30 22 * * 1-5", "name": "Evening DAG"},
        )
        assert cron_upd.status_code == 200
        job2 = cron_upd.json()
        assert job2["name"] == "Evening DAG"
        assert job2["cron_expr"] == "30 22 * * 1-5"
        assert job2["next_run_at"] != old_next

        cron_run = client.post(f"/api/cron/{job['id']}/run")
        assert cron_run.status_code == 200
        triggered_run_id = cron_run.json()["run_id"]
        done3 = _wait_for_run(client, triggered_run_id)
        assert done3["status"] == "completed"
        assert done3["workflow_id"] == wf_id

        # 5. Also verify rescheduling a single-bot cron job
        bot_cron = client.post(
            "/api/cron",
            json={"bot_id": "optimus", "name": "Ping", "cron_expr": "0 9 * * *", "prompt": "hi"},
        )
        assert bot_cron.status_code == 200
        bot_job = bot_cron.json()
        bot_upd = client.put(f"/api/cron/{bot_job['id']}", json={"cron_expr": "15 10 * * *"})
        assert bot_upd.status_code == 200
        assert bot_upd.json()["cron_expr"] == "15 10 * * *"
        assert bot_upd.json()["next_run_at"] != bot_job["next_run_at"]


def test_n8n_import_positionless_auto_layout() -> None:
    payload = {
        "name": "No Positions Workflow",
        "nodes": [
            {"id": "1", "name": "Start", "type": "n8n-nodes-base.manualTrigger"},
            {"id": "2", "name": "Step A", "type": "@n8n/n8n-nodes-langchain.agent", "parameters": {"text": "A"}},
            {"id": "3", "name": "Step B", "type": "@n8n/n8n-nodes-langchain.agent", "parameters": {"text": "B"}},
        ],
        "connections": {
            "Start": {"main": [[{"node": "Step A", "type": "main", "index": 0}]]},
            "Step A": {"main": [[{"node": "Step B", "type": "main", "index": 0}]]},
        },
    }
    imported = import_n8n_workflow(payload)
    by_label = {n["label"]: n for n in imported["nodes"]}
    assert by_label["Start"]["position"]["x"] < by_label["Step A"]["position"]["x"] < by_label["Step B"]["position"]["x"]


def test_stopped_dag_rerun_no_deadlock(tmp_home: Path) -> None:
    app = create_app(home=tmp_home, start_background=False)
    with TestClient(app) as client:
        rt = app.state.rt

        async def fake_run_turn(bot_id: str, user_message: str, **kwargs):
            ext = kwargs.get("external_ref", "")
            nid = ext.split(":")[-1] if ":" in ext else bot_id
            return {"text": f"OK:{nid}", "model_used": "mock-local", "provider": "local"}

        rt.runner.run_turn = AsyncMock(side_effect=fake_run_turn)  # type: ignore[method-assign]

        wf = client.post(
            "/api/swarm/workflows",
            json={
                "name": "Stop Recovery Test",
                "coordinator_bot_id": "optimus",
                "nodes": [
                    {"id": "start", "label": "Start", "type": "trigger", "bot_id": "optimus"},
                    {"id": "step_1", "label": "Step 1", "type": "agent", "bot_id": "optimus", "instruction": "One"},
                    {"id": "step_2", "label": "Step 2", "type": "agent", "bot_id": "optimus", "instruction": "Two"},
                ],
                "edges": [
                    {"source": "start", "target": "step_1"},
                    {"source": "step_1", "target": "step_2"},
                ],
            },
        ).json()

        run = client.post(f"/api/swarm/workflows/{wf['id']}/run", json={"goal": "Recover"}).json()
        run_id = run["id"]
        done = _wait_for_run(client, run_id)
        assert done["status"] == "completed"
        by_nid = {t["node_id"]: t for t in done["tasks"]}

        # Simulate upstream step_1 being stopped midway
        async def _mark_stopped() -> None:
            await rt.db.execute(
                "UPDATE swarm_tasks SET status = 'stopped', result = 'Stopped by user' WHERE id = ?",
                (by_nid["step_1"]["id"],),
            )
            await rt.db.execute(
                "UPDATE swarm_runs SET status = 'stopped' WHERE id = ?",
                (run_id,),
            )

        asyncio.run(_mark_stopped())

        # Re-running downstream step_2 must treat stopped upstream cleanly as blocked, not unreachable deadlock
        rerun_down = client.post(f"/api/swarm/{run_id}/tasks/{by_nid['step_2']['id']}/rerun")
        assert rerun_down.status_code == 200
        done_down = _wait_for_run(client, run_id)
        by_nid_down = {t["node_id"]: t for t in done_down["tasks"]}
        assert by_nid_down["step_2"]["status"] == "skipped"
        assert "unreachable" not in by_nid_down["step_2"]["result"].lower()
        assert "upstream branch not taken or failed" in by_nid_down["step_2"]["result"].lower()

        # Re-running from the stopped step_1 itself must succeed end-to-end
        rerun_up = client.post(f"/api/swarm/{run_id}/tasks/{by_nid['step_1']['id']}/rerun")
        assert rerun_up.status_code == 200
        done_up = _wait_for_run(client, run_id)
        assert done_up["status"] == "completed"
        by_nid_up = {t["node_id"]: t for t in done_up["tasks"]}
        assert by_nid_up["step_1"]["status"] == "completed"
        assert by_nid_up["step_2"]["status"] == "completed"


def test_job_hunt_mode_routing_and_100_percent_local_llm(tmp_home: Path) -> None:
    from autobots.swarm import parse_job_hunt_mode
    from autobots.swarm_dag import BUILTIN_DAG_TEMPLATES

    assert parse_job_hunt_mode("job hunt") == "combined"
    assert parse_job_hunt_mode("/jobhunt") == "combined"
    assert parse_job_hunt_mode("apply linkedin") == "linkedin"
    assert parse_job_hunt_mode("apply external") == "external"
    assert parse_job_hunt_mode("3rd party apply") == "external"

    tpl = next(t for t in BUILTIN_DAG_TEMPLATES if t["id"] == "wf_tpl_job_hunt")
    assert all(n.get("model_policy") == "local" for n in tpl["nodes"])
    edge_pairs = {(e["source"], e["target"]) for e in tpl["edges"]}
    assert ("stage2_easy_apply", "stage3_external_ats") in edge_pairs
    assert ("has_jobs", "stage3_external_ats") not in edge_pairs

    app = create_app(home=tmp_home, start_background=False)
    with TestClient(app) as client:
        rt = app.state.rt
        tool_calls: list[tuple[str, dict]] = []
        chat_policies: list[str] = []

        async def fake_tool_exec(name: str, args: dict, ctx):
            tool_calls.append((name, dict(args)))
            if name == "job_hunt_routine" and args.get("action") == "scan_and_triage":
                return (
                    "ok",
                    "Triage\n"
                    "https://www.linkedin.com/jobs/view/1111111111/\n"
                    "https://www.linkedin.com/jobs/view/2222222222/\n",
                )
            if name == "web_browser_agent" and args.get("action") == "extract_job":
                if "1111111111" in str(args.get("url")):
                    return (
                        "ok",
                        "Company: EasyCo\nRole: Head of Data\nApply Info: Easy Apply=True\n",
                    )
                return (
                    "ok",
                    "Company: WorkdayCo\nRole: VP AI\nApply Info: Easy Apply=False\n",
                )
            if name == "web_browser_agent" and args.get("action") == "apply_job_url":
                return (
                    "ok",
                    "Status: external_login_required\n"
                    "Company: WorkdayCo\n"
                    "Role: VP AI\n"
                    "External URL: https://workdayco.wd1.myworkdayjobs.com/VP-AI\n"
                    "Portal Tier: Tier B (1-Tap Login)\n",
                )
            if name == "web_browser_agent" and args.get("action") == "close":
                return ("ok", "closed")
            if name == "job_hunt_routine" and args.get("action") == "classify_url":
                return ("ok", "QUALIFIED & STAGED")
            if name == "job_tracker_status":
                return ("ok", "Tracker OK")
            return ("ok", "OK")

        async def fake_chat(*args, **kwargs):
            chat_policies.append(str(kwargs.get("policy")))
            return LLMResponse(text="Summary table", model_used="local-qwen", provider="local")

        rt.runner.tools.execute = AsyncMock(side_effect=fake_tool_exec)  # type: ignore[method-assign]
        rt.router.chat = AsyncMock(side_effect=fake_chat)  # type: ignore[method-assign]
        rt.router._call_gemini = AsyncMock(side_effect=AssertionError("Gemini must never be called!"))  # type: ignore[method-assign]

        resp = client.post("/api/swarm/job-hunt", json={"goal": "apply external"})
        assert resp.status_code == 200
        run = resp.json()
        done = _wait_for_run(client, run["id"])
        assert done["status"] == "completed"

        # Easy Apply role 1111111111 MUST NOT have been submitted in external mode
        apply_urls = [
            args.get("url")
            for name, args in tool_calls
            if name == "web_browser_agent" and args.get("action") == "apply_job_url"
        ]
        assert "https://www.linkedin.com/jobs/view/1111111111/" not in apply_urls
        assert "https://www.linkedin.com/jobs/view/2222222222/" in apply_urls

        # Tier B role must be staged via classify_url(stage=True)
        classify_calls = [
            args
            for name, args in tool_calls
            if name == "job_hunt_routine" and args.get("action") == "classify_url"
        ]
        assert any(
            c.get("company") == "WorkdayCo"
            and c.get("url") == "https://workdayco.wd1.myworkdayjobs.com/VP-AI"
            and c.get("stage") is True
            for c in classify_calls
        )

        # Stage 5 summary must enforce policy="local" and never call Gemini
        assert chat_policies == ["local"]
        assert rt.router._call_gemini.call_count == 0


def test_local_mode_compress_history_uses_local_policy(tmp_home: Path) -> None:
    app = create_app(home=tmp_home, start_background=False)
    with TestClient(app):
        rt = app.state.rt
        seen_policies: list[str] = []

        async def fake_chat(*args, **kwargs):
            seen_policies.append(str(kwargs.get("policy")))
            return LLMResponse(text="- bullet", model_used="local-qwen", provider="local")

        rt.router.chat = AsyncMock(side_effect=fake_chat)  # type: ignore[method-assign]
        msgs = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"msg {i}"} for i in range(12)]
        res = asyncio.run(rt.memory.compress_history("job-hunter", msgs, max_keep=4, policy="local"))
        assert res[0]["role"] == "system"
        assert seen_policies == ["local"]
