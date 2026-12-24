"""Swarm DAG workflow model, validator, n8n import/export converter, and starter templates."""

from __future__ import annotations

import copy
import json
import re
from collections import deque
from typing import Any

VALID_NODE_TYPES = {"trigger", "agent", "tool", "condition", "merge"}
VALID_EDGE_CONDITIONS = {"", "true", "false"}

_NODE_ID_SAFE_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_TEMPLATE_TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


def _slug_id(raw: str, fallback: str) -> str:
    cleaned = _NODE_ID_SAFE_RE.sub("_", str(raw or "").strip()).strip("_-").lower()
    return cleaned or fallback


def normalize_node(raw: dict[str, Any], idx: int = 0) -> dict[str, Any]:
    """Normalize a raw DAG node dictionary into canonical Autobots format."""
    if not isinstance(raw, dict):
        raise ValueError(f"Node at index {idx} must be an object.")
    nid = str(raw.get("id") or "").strip() or f"node_{idx + 1}"
    ntype = str(raw.get("type") or raw.get("step_type") or "agent").strip().lower()
    if ntype not in VALID_NODE_TYPES:
        raise ValueError(
            f"Node '{nid}' has invalid type '{ntype}'. Expected one of: {sorted(VALID_NODE_TYPES)}"
        )

    pos_raw = raw.get("position")
    if isinstance(pos_raw, dict):
        px = float(pos_raw.get("x", 0) or 0)
        py = float(pos_raw.get("y", 0) or 0)
    elif isinstance(pos_raw, (list, tuple)) and len(pos_raw) >= 2:
        px = float(pos_raw[0] or 0)
        py = float(pos_raw[1] or 0)
    else:
        px = float(raw.get("position_x", 0) or 0)
        py = float(raw.get("position_y", 0) or 0)

    tool_args = raw.get("tool_args")
    if isinstance(tool_args, str):
        try:
            parsed = json.loads(tool_args) if tool_args.strip() else {}
            tool_args = parsed if isinstance(parsed, dict) else {}
        except Exception:
            tool_args = {}
    elif not isinstance(tool_args, dict):
        tool_args = {}

    try:
        max_iter = int(raw.get("max_iterations") or 6)
    except Exception:
        max_iter = 6
    max_iter = max(1, min(max_iter, 20))

    n8n_meta = raw.get("n8n_meta")
    if not isinstance(n8n_meta, dict):
        n8n_meta = {}

    return {
        "id": nid,
        "label": str(raw.get("label") or raw.get("role") or raw.get("name") or nid).strip(),
        "type": ntype,
        "bot_id": str(raw.get("bot_id") or raw.get("worker_bot_id") or "optimus").strip() or "optimus",
        "instruction": str(raw.get("instruction") or "").strip(),
        "tool_name": str(raw.get("tool_name") or "").strip(),
        "tool_args": copy.deepcopy(tool_args),
        "model_policy": str(raw.get("model_policy") or "").strip().lower(),
        "condition_expr": str(raw.get("condition_expr") or "").strip(),
        "max_iterations": max_iter,
        "position": {"x": round(px, 1), "y": round(py, 1)},
        "n8n_meta": copy.deepcopy(n8n_meta),
    }


def normalize_edge(raw: dict[str, Any], idx: int = 0) -> dict[str, Any]:
    """Normalize a raw DAG edge dictionary into canonical Autobots format."""
    if not isinstance(raw, dict):
        raise ValueError(f"Edge at index {idx} must be an object.")
    src = str(raw.get("source") or "").strip()
    tgt = str(raw.get("target") or "").strip()
    if not src or not tgt:
        raise ValueError(f"Edge at index {idx} must specify both 'source' and 'target'.")
    cond = str(raw.get("condition") or "").strip().lower()
    if cond not in VALID_EDGE_CONDITIONS:
        raise ValueError(
            f"Edge '{src}->{tgt}' has invalid condition '{cond}'. Expected '', 'true', or 'false'."
        )
    eid = str(raw.get("id") or "").strip() or f"edge_{idx + 1}_{src}_{tgt}"
    if cond:
        eid = str(raw.get("id") or "").strip() or f"edge_{idx + 1}_{src}_{cond}_{tgt}"
    label = str(raw.get("label") or (cond.upper() if cond else "")).strip()
    return {
        "id": eid,
        "source": src,
        "target": tgt,
        "label": label,
        "condition": cond,
    }


def topological_layers(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> list[list[str]]:
    """Group node IDs into topological depth layers via Kahn's algorithm.

    Raises ValueError if the graph contains a cycle.
    """
    node_ids = [n["id"] for n in nodes]
    id_set = set(node_ids)
    in_degree: dict[str, int] = {nid: 0 for nid in node_ids}
    adj: dict[str, list[str]] = {nid: [] for nid in node_ids}

    for edge in edges:
        src, tgt = edge["source"], edge["target"]
        if src in id_set and tgt in id_set:
            adj[src].append(tgt)
            in_degree[tgt] += 1

    layers: list[list[str]] = []
    current = [nid for nid in node_ids if in_degree[nid] == 0]
    visited: set[str] = set()

    while current:
        layers.append(list(current))
        visited.update(current)
        next_layer: list[str] = []
        seen_next: set[str] = set()
        for u in current:
            for v in adj[u]:
                in_degree[v] -= 1
                if in_degree[v] == 0 and v not in seen_next and v not in visited:
                    seen_next.add(v)
                    next_layer.append(v)
        current = next_layer

    if len(visited) != len(node_ids):
        cycled = [nid for nid in node_ids if nid not in visited]
        raise ValueError(f"DAG contains a cycle involving: {', '.join(cycled)}")

    return layers


def auto_layout_dag(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Assign left-to-right layered canvas coordinates to DAG nodes."""
    norm_nodes = [copy.deepcopy(n) for n in nodes]
    layers = topological_layers(norm_nodes, edges)
    node_map = {n["id"]: n for n in norm_nodes}
    for layer_idx, layer in enumerate(layers):
        for row_idx, nid in enumerate(layer):
            node_map[nid]["position"] = {
                "x": float(60 + layer_idx * 290),
                "y": float(60 + row_idx * 170),
            }
    return norm_nodes


def validate_dag(
    nodes: list[dict[str, Any]] | None,
    edges: list[dict[str, Any]] | None,
    auto_layout_missing: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate and normalize a DAG definition."""
    if not nodes:
        raise ValueError("DAG workflow must contain at least one node.")

    norm_nodes = [normalize_node(n, i) for i, n in enumerate(nodes)]
    seen_ids: set[str] = set()
    for n in norm_nodes:
        if n["id"] in seen_ids:
            raise ValueError(f"Duplicate node id '{n['id']}' in DAG.")
        seen_ids.add(n["id"])

    norm_edges: list[dict[str, Any]] = []
    seen_edge_keys: set[tuple[str, str, str]] = set()
    for i, e in enumerate(edges or []):
        ne = normalize_edge(e, i)
        if ne["source"] not in seen_ids:
            raise ValueError(f"Edge references unknown source node '{ne['source']}'.")
        if ne["target"] not in seen_ids:
            raise ValueError(f"Edge references unknown target node '{ne['target']}'.")
        if ne["source"] == ne["target"]:
            raise ValueError(f"Self-loop edge on node '{ne['source']}' is not allowed in a DAG.")
        key = (ne["source"], ne["target"], ne["condition"])
        if key not in seen_edge_keys:
            seen_edge_keys.add(key)
            norm_edges.append(ne)

    # Verify acyclic
    topological_layers(norm_nodes, norm_edges)

    if auto_layout_missing and all(
        n["position"]["x"] == 0 and n["position"]["y"] == 0 for n in norm_nodes
    ):
        norm_nodes = auto_layout_dag(norm_nodes, norm_edges)

    return norm_nodes, norm_edges


def downstream_nodes(
    start_node_id: str,
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> set[str]:
    """Return start_node_id plus all transitive downstream dependents via BFS."""
    id_set = {n["id"] for n in nodes}
    if start_node_id not in id_set:
        raise KeyError(f"Node '{start_node_id}' not found in DAG.")
    adj: dict[str, list[str]] = {nid: [] for nid in id_set}
    for e in edges:
        if e["source"] in id_set and e["target"] in id_set:
            adj[e["source"]].append(e["target"])
    visited: set[str] = {start_node_id}
    queue: deque[str] = deque([start_node_id])
    while queue:
        cur = queue.popleft()
        for nxt in adj.get(cur, []):
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)
    return visited


def render_template(value: Any, ctx: dict[str, str]) -> Any:
    """Recursively substitute {{var}} placeholders without eval."""
    if isinstance(value, str):
        def _repl(match: re.Match[str]) -> str:
            key = match.group(1)
            if key in ctx:
                return str(ctx[key])
            # Support {{<id>.output}} and {{node.<id>}}
            if key.startswith("node."):
                nid = key[5:]
                if nid in ctx:
                    return str(ctx[nid])
                if f"node.{nid}" in ctx:
                    return str(ctx[f"node.{nid}"])
            if key.endswith(".output"):
                nid = key[:-7]
                if f"node.{nid}" in ctx:
                    return str(ctx[f"node.{nid}"])
                if nid in ctx:
                    return str(ctx[nid])
            return match.group(0)

        return _TEMPLATE_TOKEN_RE.sub(_repl, value)
    if isinstance(value, list):
        return [render_template(v, ctx) for v in value]
    if isinstance(value, dict):
        return {k: render_template(v, ctx) for k, v in value.items()}
    return value


def evaluate_condition(expr: str, upstream_text: str) -> bool:
    """Safely evaluate a DAG condition expression against upstream text."""
    text = upstream_text or ""
    raw = (expr or "").strip()
    low = raw.lower()
    if not raw or low == "not_empty":
        return bool(text.strip())
    if low == "empty":
        return not bool(text.strip())
    if low.startswith("contains:"):
        needle = raw[len("contains:"):].strip()
        return needle.lower() in text.lower()
    if low.startswith("not_contains:"):
        needle = raw[len("not_contains:"):].strip()
        return needle.lower() not in text.lower()
    if low.startswith("regex:"):
        pattern = raw[len("regex:"):].strip()
        if not pattern:
            return bool(text.strip())
        try:
            return bool(re.search(pattern, text, re.I))
        except re.error:
            return False
    return low in text.lower()


def _extract_n8n_cron(params: dict[str, Any]) -> str:
    """Best-effort extraction of a 5-field cron expression from n8n Schedule/Cron node params."""
    if not isinstance(params, dict):
        return ""
    rule = params.get("rule")
    if isinstance(rule, dict):
        intervals = rule.get("interval")
        if isinstance(intervals, list):
            for it in intervals:
                if not isinstance(it, dict):
                    continue
                if it.get("field") == "cronExpression" and it.get("expression"):
                    return str(it["expression"]).strip()
                if it.get("field") == "hours" and it.get("hoursInterval"):
                    h = max(1, int(it["hoursInterval"]))
                    return f"0 */{h} * * *"
                if it.get("field") == "minutes" and it.get("minutesInterval"):
                    m = max(1, int(it["minutesInterval"]))
                    return f"*/{m} * * * *"
                if it.get("field") == "days":
                    hour = int(it.get("triggerAtHour", 9) or 0)
                    minute = int(it.get("triggerAtMinute", 0) or 0)
                    return f"{minute} {hour} * * *"
    cron_times = params.get("triggerTimes")
    if isinstance(cron_times, dict):
        items = cron_times.get("item")
        if isinstance(items, list):
            for it in items:
                if isinstance(it, dict) and it.get("cronExpression"):
                    return str(it["cronExpression"]).strip()
                if isinstance(it, dict) and it.get("mode") == "everyDay":
                    hour = int(it.get("hour", 9) or 0)
                    minute = int(it.get("minute", 0) or 0)
                    return f"{minute} {hour} * * *"
    if params.get("cronExpression"):
        return str(params["cronExpression"]).strip()
    return ""


def _extract_n8n_condition(params: dict[str, Any]) -> str:
    """Best-effort extraction of a readable condition expression from n8n IF/Switch/Filter params."""
    if not isinstance(params, dict):
        return "not_empty"
    conds = params.get("conditions")
    if isinstance(conds, dict):
        # n8n v2 format: {"conditions": [{"operator": {"operation": "contains"}, "rightValue": "..."}]}
        arr = conds.get("conditions")
        if isinstance(arr, list) and arr:
            first = arr[0]
            if isinstance(first, dict):
                op = (first.get("operator") or {}).get("operation", "") if isinstance(first.get("operator"), dict) else ""
                rhs = str(first.get("rightValue") or "").strip()
                if op == "contains" and rhs:
                    return f"contains:{rhs}"
                if op == "notContains" and rhs:
                    return f"not_contains:{rhs}"
                if op == "regex" and rhs:
                    return f"regex:{rhs}"
                if op == "empty":
                    return "empty"
                if op == "notEmpty":
                    return "not_empty"
                if rhs:
                    return f"contains:{rhs}"
        # n8n v1 format: {"string": [{"operation": "contains", "value2": "..."}]}
        str_arr = conds.get("string")
        if isinstance(str_arr, list) and str_arr:
            first = str_arr[0]
            if isinstance(first, dict):
                op = str(first.get("operation") or "").lower()
                val2 = str(first.get("value2") or "").strip()
                if op == "contains" and val2:
                    return f"contains:{val2}"
                if op == "notcontains" and val2:
                    return f"not_contains:{val2}"
                if op == "regex" and val2:
                    return f"regex:{val2}"
                if op == "isempty":
                    return "empty"
                if op == "isnotempty":
                    return "not_empty"
                if val2:
                    return f"contains:{val2}"
    return "not_empty"


def _extract_n8n_instruction(name: str, ntype: str, params: dict[str, Any], notes: str) -> str:
    parts: list[str] = []
    if notes:
        parts.append(notes.strip())
    if isinstance(params, dict):
        for key in ("text", "prompt", "systemMessage", "message", "instruction"):
            val = params.get(key)
            if isinstance(val, str) and val.strip():
                parts.append(val.strip())
        if "messages" in params and isinstance(params["messages"], dict):
            vals = params["messages"].get("values")
            if isinstance(vals, list):
                for m in vals:
                    if isinstance(m, dict) and m.get("content"):
                        parts.append(str(m["content"]).strip())
        if params.get("jsCode"):
            parts.append(f"Ported from n8n Code node '{name}':\n```js\n{str(params['jsCode'])[:1500]}\n```")
        if params.get("command"):
            parts.append(
                f"NOTE (ported from n8n Execute Command '{name}' — review before running):\n`{str(params['command'])[:800]}`"
            )
    if not parts:
        parts.append(f"Execute step '{name}' (imported from n8n node type: {ntype}).")
    return "\n\n".join(parts)


def import_n8n_workflow(
    payload: dict[str, Any],
    default_bot_id: str = "optimus",
) -> dict[str, Any]:
    """Convert a standard n8n workflow JSON payload into an Autobots Swarm DAG."""
    if not isinstance(payload, dict):
        raise ValueError("n8n workflow JSON must be an object.")
    raw_nodes = payload.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise ValueError("n8n workflow JSON must include a non-empty 'nodes' array.")

    raw_connections = payload.get("connections") or {}
    if not isinstance(raw_connections, dict):
        raise ValueError("n8n workflow 'connections' must be an object.")

    warnings: list[str] = []
    suggested_cron = ""
    name_to_id: dict[str, str] = {}
    used_ids: set[str] = set()
    ab_nodes: list[dict[str, Any]] = []

    for idx, rn in enumerate(raw_nodes):
        if not isinstance(rn, dict):
            continue
        rname = str(rn.get("name") or f"Step {idx + 1}").strip()
        rtype = str(rn.get("type") or "").strip()
        rtype_low = rtype.lower()
        if rtype_low.endswith(".stickynote"):
            warnings.append(f"Skipped sticky note '{rname}'.")
            continue
        params = rn.get("parameters") if isinstance(rn.get("parameters"), dict) else {}
        notes = str(rn.get("notes") or "").strip()
        pos = rn.get("position") if isinstance(rn.get("position"), list) and len(rn.get("position")) >= 2 else [0, 0]

        # Check lossless Autobots round-trip metadata first
        ab_meta = params.get("autobots") if isinstance(params.get("autobots"), dict) else None
        if ab_meta:
            raw_id = str(ab_meta.get("id") or rn.get("id") or _slug_id(rname, f"node_{idx + 1}"))
        else:
            raw_id = _slug_id(str(rn.get("id") or rname), f"node_{idx + 1}")
        nid = raw_id
        suffix = 2
        while nid in used_ids:
            nid = f"{raw_id}_{suffix}"
            suffix += 1
        used_ids.add(nid)
        name_to_id[rname] = nid

        if ab_meta:
            node_dict = normalize_node(
                {
                    **ab_meta,
                    "id": nid,
                    "label": ab_meta.get("label") or rname,
                    "position": {"x": float(pos[0] or 0), "y": float(pos[1] or 0)},
                    "n8n_meta": {"type": rtype, "name": rname, "typeVersion": rn.get("typeVersion", 1)},
                },
                idx,
            )
            ab_nodes.append(node_dict)
            continue

        node_type = "agent"
        tool_name = ""
        tool_args: dict[str, Any] = {}
        cond_expr = ""
        instruction = ""
        model_policy = ""

        if (
            rtype_low.endswith("trigger")
            or "manualtrigger" in rtype_low
            or "scheduletrigger" in rtype_low
            or rtype_low.endswith(".cron")
            or rtype_low.endswith(".webhook")
        ):
            node_type = "trigger"
            instruction = notes or f"Triggered via {rname} ({rtype})"
            cron_guess = _extract_n8n_cron(params)
            if cron_guess and not suggested_cron:
                suggested_cron = cron_guess
        elif (
            rtype_low.endswith(".if")
            or rtype_low.endswith(".switch")
            or rtype_low.endswith(".filter")
        ):
            node_type = "condition"
            cond_expr = _extract_n8n_condition(params)
            instruction = notes or f"Evaluate condition: {cond_expr}"
        elif rtype_low.endswith(".merge") or rtype_low.endswith(".aggregate"):
            node_type = "merge"
            instruction = notes or f"Synthesize and merge outputs from all upstream steps ({rname})."
        elif rtype_low.endswith(".httprequest"):
            url = str(params.get("url") or "").strip()
            if url:
                node_type = "tool"
                tool_name = "web_fetch"
                tool_args = {"url": url}
                instruction = notes or f"Fetch URL from n8n HTTP Request node '{rname}'."
            else:
                node_type = "agent"
                instruction = _extract_n8n_instruction(rname, rtype, params, notes)
                warnings.append(f"HTTP Request node '{rname}' had no URL; imported as agent step.")
        else:
            node_type = "agent"
            instruction = _extract_n8n_instruction(rname, rtype, params, notes)
            if "executecommand" in rtype_low:
                warnings.append(
                    f"Node '{rname}' ({rtype}) was converted to an agent step for safety (commands are not auto-executed)."
                )
            elif "code" in rtype_low:
                warnings.append(
                    f"Code node '{rname}' was converted to an agent step with its JS snippet preserved in instructions."
                )

        ab_nodes.append(
            normalize_node(
                {
                    "id": nid,
                    "label": rname,
                    "type": node_type,
                    "bot_id": default_bot_id,
                    "instruction": instruction,
                    "tool_name": tool_name,
                    "tool_args": tool_args,
                    "model_policy": model_policy,
                    "condition_expr": cond_expr,
                    "position": {"x": float(pos[0] or 0), "y": float(pos[1] or 0)},
                    "n8n_meta": {"type": rtype, "name": rname, "typeVersion": rn.get("typeVersion", 1)},
                },
                idx,
            )
        )

    # Shift positions so min x >= 60, min y >= 60 (preserve all-zero so auto-layout triggers)
    all_zero_pos = all(
        n["position"]["x"] == 0 and n["position"]["y"] == 0 for n in ab_nodes
    )
    if ab_nodes and not all_zero_pos:
        min_x = min(n["position"]["x"] for n in ab_nodes)
        min_y = min(n["position"]["y"] for n in ab_nodes)
        shift_x = 60.0 - min_x if min_x < 60.0 or min_x > 400.0 else 0.0
        shift_y = 60.0 - min_y if min_y < 60.0 or min_y > 400.0 else 0.0
        for n in ab_nodes:
            n["position"]["x"] = round(n["position"]["x"] + shift_x, 1)
            n["position"]["y"] = round(n["position"]["y"] + shift_y, 1)

    node_by_id = {n["id"]: n for n in ab_nodes}
    ab_edges: list[dict[str, Any]] = []
    seen_edge_keys: set[tuple[str, str, str]] = set()
    edge_idx = 0

    for src_name, conn_obj in raw_connections.items():
        src_id = name_to_id.get(src_name)
        if not src_id or not isinstance(conn_obj, dict):
            continue
        main_branches = conn_obj.get("main")
        if not isinstance(main_branches, list):
            continue
        src_is_cond = node_by_id[src_id]["type"] == "condition"
        for branch_idx, branch in enumerate(main_branches):
            if not isinstance(branch, list):
                continue
            cond = ""
            if src_is_cond:
                cond = "true" if branch_idx == 0 else "false"
            for target_item in branch:
                if not isinstance(target_item, dict):
                    continue
                tgt_name = str(target_item.get("node") or "")
                tgt_id = name_to_id.get(tgt_name)
                if not tgt_id:
                    continue
                if tgt_id == src_id:
                    warnings.append(f"Skipped self-loop edge on '{src_name}'.")
                    continue
                key = (src_id, tgt_id, cond)
                if key in seen_edge_keys:
                    continue
                seen_edge_keys.add(key)
                edge_idx += 1
                ab_edges.append(
                    normalize_edge(
                        {
                            "id": f"edge_{edge_idx}_{src_id}_{tgt_id}" + (f"_{cond}" if cond else ""),
                            "source": src_id,
                            "target": tgt_id,
                            "condition": cond,
                            "label": cond.upper() if cond else "",
                        },
                        edge_idx,
                    )
                )

    ab_nodes, ab_edges = validate_dag(ab_nodes, ab_edges, auto_layout_missing=True)
    wf_name = str(payload.get("name") or "Imported n8n Workflow").strip()
    wf_desc = str((payload.get("meta") or {}).get("description") or f"Imported from n8n ({len(ab_nodes)} nodes, {len(ab_edges)} edges)").strip()

    return {
        "name": wf_name,
        "description": wf_desc,
        "coordinator_bot_id": default_bot_id,
        "nodes": ab_nodes,
        "edges": ab_edges,
        "suggested_cron": suggested_cron,
        "warnings": warnings,
    }


def export_n8n_workflow(workflow: dict[str, Any]) -> dict[str, Any]:
    """Export an Autobots Swarm DAG workflow to standard n8n workflow JSON."""
    nodes = workflow.get("nodes") or []
    edges = workflow.get("edges") or []
    name_by_id: dict[str, str] = {}
    used_names: set[str] = set()
    n8n_nodes: list[dict[str, Any]] = []

    for n in nodes:
        nid = str(n.get("id") or "")
        base_name = str(n.get("label") or nid).strip() or nid
        unique_name = base_name
        suffix = 2
        while unique_name in used_names:
            unique_name = f"{base_name} ({suffix})"
            suffix += 1
        used_names.add(unique_name)
        name_by_id[nid] = unique_name

        ntype = str(n.get("type") or "agent")
        meta = n.get("n8n_meta") if isinstance(n.get("n8n_meta"), dict) else {}
        if meta.get("type"):
            n8n_type = str(meta["type"])
            type_ver = meta.get("typeVersion", 1)
        elif ntype == "trigger":
            n8n_type = "n8n-nodes-base.manualTrigger"
            type_ver = 1
        elif ntype == "condition":
            n8n_type = "n8n-nodes-base.if"
            type_ver = 2
        elif ntype == "merge":
            n8n_type = "n8n-nodes-base.merge"
            type_ver = 3
        elif ntype == "tool" and n.get("tool_name") == "web_fetch":
            n8n_type = "n8n-nodes-base.httpRequest"
            type_ver = 4.2
        else:
            n8n_type = "@n8n/n8n-nodes-langchain.agent"
            type_ver = 1.7

        params: dict[str, Any] = {}
        if ntype == "tool" and n.get("tool_name") == "web_fetch":
            url = (n.get("tool_args") or {}).get("url", "")
            if url:
                params["url"] = url
        elif ntype == "agent" or ntype == "merge":
            if n.get("instruction"):
                params["text"] = n["instruction"]
        elif ntype == "condition":
            expr = str(n.get("condition_expr") or "not_empty")
            op = "contains"
            rhs = expr
            if expr.lower().startswith("contains:"):
                op = "contains"
                rhs = expr[9:]
            elif expr.lower().startswith("not_contains:"):
                op = "notContains"
                rhs = expr[13:]
            elif expr.lower().startswith("regex:"):
                op = "regex"
                rhs = expr[6:]
            elif expr.lower() == "empty":
                op = "empty"
                rhs = ""
            elif expr.lower() == "not_empty":
                op = "notEmpty"
                rhs = ""
            params["conditions"] = {
                "conditions": [
                    {
                        "id": f"cond_{nid}",
                        "leftValue": "={{ $json.output }}",
                        "rightValue": rhs,
                        "operator": {"type": "string", "operation": op},
                    }
                ]
            }

        # Embed Autobots metadata for lossless round-trip import
        params["autobots"] = {
            "id": nid,
            "label": n.get("label") or unique_name,
            "type": ntype,
            "bot_id": n.get("bot_id") or "optimus",
            "instruction": n.get("instruction") or "",
            "tool_name": n.get("tool_name") or "",
            "tool_args": n.get("tool_args") or {},
            "model_policy": n.get("model_policy") or "",
            "condition_expr": n.get("condition_expr") or "",
            "max_iterations": n.get("max_iterations", 6),
        }

        pos = n.get("position") or {"x": 0, "y": 0}
        n8n_nodes.append(
            {
                "id": nid,
                "name": unique_name,
                "type": n8n_type,
                "typeVersion": type_ver,
                "position": [round(float(pos.get("x", 0))), round(float(pos.get("y", 0)))],
                "parameters": params,
            }
        )

    node_type_by_id = {str(n.get("id")): str(n.get("type") or "agent") for n in nodes}
    connections: dict[str, dict[str, list[list[dict[str, Any]]]]] = {}

    for e in edges:
        src_id = str(e.get("source") or "")
        tgt_id = str(e.get("target") or "")
        src_name = name_by_id.get(src_id)
        tgt_name = name_by_id.get(tgt_id)
        if not src_name or not tgt_name:
            continue
        cond = str(e.get("condition") or "").lower()
        branch_idx = 1 if cond == "false" else 0
        if src_name not in connections:
            branches: list[list[dict[str, Any]]] = [[], []] if node_type_by_id.get(src_id) == "condition" else [[]]
            connections[src_name] = {"main": branches}
        main = connections[src_name]["main"]
        while len(main) <= branch_idx:
            main.append([])
        main[branch_idx].append({"node": tgt_name, "type": "main", "index": 0})

    return {
        "name": str(workflow.get("name") or "Autobots Swarm Workflow"),
        "active": False,
        "nodes": n8n_nodes,
        "connections": connections,
        "settings": {"executionOrder": "v1"},
        "meta": {
            "exportedBy": "Autobots Swarm DAG",
            "description": str(workflow.get("description") or ""),
            "coordinator_bot_id": str(workflow.get("coordinator_bot_id") or "optimus"),
        },
    }


BUILTIN_DAG_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "wf_tpl_job_hunt",
        "name": "Job Hunt Swarm (5-Stage DAG)",
        "description": "100% local-LLM sequential pipeline: Gmail dedup & LinkedIn triage → conditional branch → Easy Apply → External ATS (Tier A auto / Tier B 1-tap) → Tracker update → Executive summary.",
        "coordinator_bot_id": "job-hunter",
        "is_template": 1,
        "source_format": "autobots",
        "nodes": [
            {
                "id": "trigger",
                "label": "Start Job Hunt",
                "type": "trigger",
                "bot_id": "job-hunter",
                "model_policy": "local",
                "instruction": "Launch 5-stage job hunt pipeline for goal: {{goal}}",
                "position": {"x": 60, "y": 170},
            },
            {
                "id": "stage1_triage",
                "label": "Stage 1: Gmail Dedup & Triage",
                "type": "tool",
                "bot_id": "job-hunter",
                "model_policy": "local",
                "tool_name": "job_hunt_routine",
                "tool_args": {"action": "scan_and_triage", "days": 7, "max_alerts": 20},
                "instruction": "Scan Gmail confirmations/rejections and triage LinkedIn alerts.",
                "position": {"x": 340, "y": 170},
            },
            {
                "id": "has_jobs",
                "label": "Qualifying Jobs Found?",
                "type": "condition",
                "bot_id": "job-hunter",
                "model_policy": "local",
                "condition_expr": "contains:linkedin.com/jobs/view/",
                "instruction": "Check whether Stage 1 returned at least one LinkedIn job URL.",
                "position": {"x": 620, "y": 170},
            },
            {
                "id": "stage2_easy_apply",
                "label": "Stage 2: LinkedIn Easy Apply",
                "type": "agent",
                "bot_id": "browser-agent",
                "model_policy": "local",
                "instruction": (
                    "Inspect shortlisted LinkedIn URLs from Stage 1 using web_browser_agent "
                    "(extract_job / apply_job_url). If goal '{{goal}}' requests 'apply external' or "
                    "'3rd party apply', skip Easy Apply submits and only list external ATS URLs for "
                    "Stage 3. Otherwise apply Easy Apply roles using Postal Code 51000, Immediate "
                    "notice, Malaysian Citizen, MYR 35,450/mo, and Resume-TimothyTok-202610.pdf "
                    "(respecting 2-step approval).\n\n{{node.stage1_triage}}"
                ),
                "position": {"x": 910, "y": 90},
            },
            {
                "id": "stage3_external_ats",
                "label": "Stage 3: External ATS Autofill",
                "type": "agent",
                "bot_id": "browser-agent",
                "model_policy": "local",
                "instruction": (
                    "If goal '{{goal}}' requests 'apply linkedin' only, skip external portals. "
                    "Otherwise process external ATS URLs from Stage 1/2: auto-submit Tier A portals "
                    "(greenhouse.io, lever.co, ashbyhq.com, workable.com, smartrecruiters.com, "
                    "teamtailor.com, bamboohr.com) using web_browser_agent(action='apply_job_url') "
                    "and job_hunt_routine(action='check_otp') if a 6-digit OTP is needed; for Tier B "
                    "login-gated portals (workday, successfactors, pulsifi, phenom, icims, taleo), "
                    "stage 1-tap direct URLs via job_hunt_routine(action='classify_url', stage=True). "
                    "Always finish by calling web_browser_agent(action='close') to free Mac RAM.\n\n"
                    "{{node.stage2_easy_apply}}"
                ),
                "position": {"x": 1200, "y": 90},
            },
            {
                "id": "stage4_tracker",
                "label": "Stage 4: Tracker Update",
                "type": "agent",
                "bot_id": "job-hunter",
                "model_policy": "local",
                "instruction": (
                    "Call job_hunt_routine(action='log_application') ONLY for confirmed submissions "
                    "(submitted=true) from Stage 2 and Stage 3, then call job_tracker_status to verify "
                    "updated tracker counts.\n\n"
                    "Easy Apply output:\n{{node.stage2_easy_apply}}\n\n"
                    "External ATS output:\n{{node.stage3_external_ats}}"
                ),
                "position": {"x": 1490, "y": 90},
            },
            {
                "id": "stage5_summary",
                "label": "Stage 5: Executive Summary",
                "type": "merge",
                "bot_id": "job-hunter",
                "model_policy": "local",
                "instruction": (
                    "Produce ONE concise, mobile-friendly Markdown executive summary table with "
                    "columns: Track | Company | Role | Portal Tier | Status | Direct 1-Tap URL "
                    "(copied verbatim), plus the exact Google Drive Resume-TimothyTok-202610.pdf link "
                    "from Stage 1. Never invent roles, counts, or URLs."
                ),
                "position": {"x": 1780, "y": 90},
            },
            {
                "id": "noop_summary",
                "label": "No New Roles Summary",
                "type": "agent",
                "bot_id": "job-hunter",
                "model_policy": "local",
                "instruction": (
                    "No new qualifying LinkedIn job URLs were found in Stage 1. Summarize the dedup "
                    "counts and confirm no browser run was needed.\n\n{{node.stage1_triage}}"
                ),
                "position": {"x": 910, "y": 310},
            },
        ],
        "edges": [
            {"id": "jh_e1", "source": "trigger", "target": "stage1_triage", "condition": ""},
            {"id": "jh_e2", "source": "stage1_triage", "target": "has_jobs", "condition": ""},
            {"id": "jh_e3", "source": "has_jobs", "target": "stage2_easy_apply", "condition": "true", "label": "TRUE"},
            {"id": "jh_e4", "source": "stage2_easy_apply", "target": "stage3_external_ats", "condition": ""},
            {"id": "jh_e5", "source": "stage3_external_ats", "target": "stage4_tracker", "condition": ""},
            {"id": "jh_e6", "source": "stage4_tracker", "target": "stage5_summary", "condition": ""},
            {"id": "jh_e7", "source": "has_jobs", "target": "noop_summary", "condition": "false", "label": "FALSE"},
        ],
    },
    {
        "id": "wf_tpl_briefing",
        "name": "Executive Morning Briefing DAG",
        "description": "Collect Gmail, Calendar, M365, and job tracker follow-ups, then synthesize a crisp mobile morning briefing on local LLM.",
        "coordinator_bot_id": "ratchet",
        "is_template": 1,
        "source_format": "autobots",
        "nodes": [
            {
                "id": "trigger",
                "label": "Morning Trigger",
                "type": "trigger",
                "bot_id": "ratchet",
                "instruction": "Start executive morning briefing.",
                "position": {"x": 60, "y": 140},
            },
            {
                "id": "collect",
                "label": "Stage 1: Collect Inbox & Calendar",
                "type": "tool",
                "bot_id": "ratchet",
                "tool_name": "local_swarm_tools",
                "tool_args": {"action": "morning_briefing"},
                "instruction": "Gather Gmail, Calendar, Outlook/M365, and job tracker updates.",
                "position": {"x": 350, "y": 140},
            },
            {
                "id": "synthesize",
                "label": "Stage 2: Executive Synthesis",
                "type": "agent",
                "bot_id": "ratchet",
                "model_policy": "local",
                "instruction": (
                    "Produce a crisp Executive Morning Briefing in Markdown with sections:\n"
                    "1. Action Required Today\n2. Recruiter / Interview Signals\n"
                    "3. Calendar (Next 48h)\n4. Application Follow-Ups\n5. Suggested Short Replies (max 3)\n"
                    "Mark unavailable sources honestly.\n\n{{node.collect}}"
                ),
                "position": {"x": 640, "y": 140},
            },
        ],
        "edges": [
            {"id": "br_e1", "source": "trigger", "target": "collect", "condition": ""},
            {"id": "br_e2", "source": "collect", "target": "synthesize", "condition": ""},
        ],
    },
    {
        "id": "wf_tpl_prep",
        "name": "Interview & Company Dossier DAG",
        "description": "Parallel 3-way fan-out (internal dossier, strategy search, news search) fanning into a 1-page interview cheat sheet.",
        "coordinator_bot_id": "perceptor",
        "is_template": 1,
        "source_format": "autobots",
        "nodes": [
            {
                "id": "trigger",
                "label": "Company Input",
                "type": "trigger",
                "bot_id": "perceptor",
                "instruction": "Target company: {{goal}}",
                "position": {"x": 60, "y": 230},
            },
            {
                "id": "dossier",
                "label": "Company & Resume Dossier",
                "type": "tool",
                "bot_id": "perceptor",
                "tool_name": "local_swarm_tools",
                "tool_args": {"action": "company_dossier", "company": "{{goal}}"},
                "instruction": "Check Gmail threads, application tracker, and resume context.",
                "position": {"x": 350, "y": 60},
            },
            {
                "id": "search_strategy",
                "label": "Web: Strategy & Leadership",
                "type": "tool",
                "bot_id": "perceptor",
                "tool_name": "web_search",
                "tool_args": {"query": "{{goal}} Malaysia AI data cloud strategy leadership", "max_results": 5},
                "instruction": "Search company strategy and leadership priorities.",
                "position": {"x": 350, "y": 230},
            },
            {
                "id": "search_news",
                "label": "Web: Latest News 2026",
                "type": "tool",
                "bot_id": "perceptor",
                "tool_name": "web_search",
                "tool_args": {"query": "{{goal}} latest news 2026", "max_results": 5},
                "instruction": "Search recent announcements and market news.",
                "position": {"x": 350, "y": 400},
            },
            {
                "id": "cheat_sheet",
                "label": "Executive Cheat Sheet",
                "type": "merge",
                "bot_id": "perceptor",
                "model_policy": "local",
                "instruction": (
                    "Build a 1-page Executive Interview Cheat Sheet for {{goal}} tailored to the candidate's resume:\n"
                    "1. Company Snapshot & Strategic Priorities\n2. Prior Gmail / Application Context\n"
                    "3. Alignment to Resume & Wins\n4. 5 Sharp Executive Questions for the Panel"
                ),
                "position": {"x": 660, "y": 230},
            },
        ],
        "edges": [
            {"id": "pr_e1", "source": "trigger", "target": "dossier", "condition": ""},
            {"id": "pr_e2", "source": "trigger", "target": "search_strategy", "condition": ""},
            {"id": "pr_e3", "source": "trigger", "target": "search_news", "condition": ""},
            {"id": "pr_e4", "source": "dossier", "target": "cheat_sheet", "condition": ""},
            {"id": "pr_e5", "source": "search_strategy", "target": "cheat_sheet", "condition": ""},
            {"id": "pr_e6", "source": "search_news", "target": "cheat_sheet", "condition": ""},
        ],
    },
    {
        "id": "wf_tpl_ops",
        "name": "Safe Mac & Cloud Ops Watchdog DAG",
        "description": "Collect read-only VM & Mac health diagnostics, then generate a Green/Yellow/Red assessment on local LLM.",
        "coordinator_bot_id": "ironhide",
        "is_template": 1,
        "source_format": "autobots",
        "nodes": [
            {
                "id": "trigger",
                "label": "Watchdog Trigger",
                "type": "trigger",
                "bot_id": "ironhide",
                "instruction": "Start read-only ops watchdog check.",
                "position": {"x": 60, "y": 140},
            },
            {
                "id": "diagnostics",
                "label": "Stage 1: Read-Only Diagnostics",
                "type": "tool",
                "bot_id": "ironhide",
                "tool_name": "local_swarm_tools",
                "tool_args": {"action": "ops_watchdog"},
                "instruction": "Collect disk, RAM, service, cron_jobs, and Mac bridge diagnostics.",
                "position": {"x": 350, "y": 140},
            },
            {
                "id": "assessment",
                "label": "Stage 2: Health Assessment",
                "type": "agent",
                "bot_id": "ironhide",
                "model_policy": "local",
                "instruction": (
                    "Produce a concise Green / Yellow / Red System Health Report covering Azure VM, "
                    "autobots.service, cron jobs, MacBook bridge & local LLM, plus max 3 non-destructive "
                    "next steps.\n\n{{node.diagnostics}}"
                ),
                "position": {"x": 640, "y": 140},
            },
        ],
        "edges": [
            {"id": "op_e1", "source": "trigger", "target": "diagnostics", "condition": ""},
            {"id": "op_e2", "source": "diagnostics", "target": "assessment", "condition": ""},
        ],
    },
    {
        "id": "wf_tpl_review",
        "name": "Document / RFP Reviewer DAG",
        "description": "Extract and chunk a confidential document, run risk & gap analysis, and synthesize a Go/No-Go executive summary.",
        "coordinator_bot_id": "hound",
        "is_template": 1,
        "source_format": "autobots",
        "nodes": [
            {
                "id": "trigger",
                "label": "Document Query",
                "type": "trigger",
                "bot_id": "hound",
                "instruction": "Document to review: {{goal}}",
                "position": {"x": 60, "y": 140},
            },
            {
                "id": "extract",
                "label": "Stage 1: Jailed Doc Extract",
                "type": "tool",
                "bot_id": "hound",
                "tool_name": "local_swarm_tools",
                "tool_args": {"action": "doc_extract", "query": "{{goal}}", "chunk_size": 3800, "max_chunks": 4},
                "instruction": "Read and chunk the document safely.",
                "position": {"x": 350, "y": 140},
            },
            {
                "id": "risk_analysis",
                "label": "Stage 2: Risk & Gap Analysis",
                "type": "agent",
                "bot_id": "hound",
                "model_policy": "local",
                "instruction": (
                    "Analyze the extracted document chunks below. List concise bullets for:\n"
                    "- Key Requirements / Scope\n- Commercial / Pricing Gaps\n"
                    "- Technical / Compliance / Legal Risks\n- Open Questions\n\n{{node.extract}}"
                ),
                "position": {"x": 640, "y": 140},
            },
            {
                "id": "go_no_go",
                "label": "Stage 3: Go/No-Go Summary",
                "type": "agent",
                "bot_id": "hound",
                "model_policy": "local",
                "instruction": (
                    "Merge the analysis below into one confidential Executive Red-Flag Review & "
                    "Go/No-Go Checklist for {{goal}}:\n"
                    "1. Executive Summary\n2. Top Strengths\n3. Red Flags & Risks\n"
                    "4. Clarification Items\n5. Go / No-Go / Next Action\n\n{{node.risk_analysis}}"
                ),
                "position": {"x": 930, "y": 140},
            },
        ],
        "edges": [
            {"id": "rv_e1", "source": "trigger", "target": "extract", "condition": ""},
            {"id": "rv_e2", "source": "extract", "target": "risk_analysis", "condition": ""},
            {"id": "rv_e3", "source": "risk_analysis", "target": "go_no_go", "condition": ""},
        ],
    },
]
