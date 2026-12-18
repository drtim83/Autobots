# Custom Tools & Skills Authoring Guide

> *Created by **Dr. Timothy Tok ([@drtim83](https://github.com/drtim83))***

Autobots ships with a **curated local library** of tools and skills. **Remote downloading from unverified third-party skill registries is intentionally disabled** so every capability running on your machine or cloud VM stays private and auditable.

Extend Autobots in two safe ways inside **Tools & Skills Studio**:
1. **Manual Local Import** (`.md`, `.zip`, `.py` files from disk)
2. **Guided Skill & Tool Creators** (with AI drafting, AST security inspection, and a 15-second **Dry-Run Test Sandbox**)

---

## Part A: Creating or Importing Skills (`SKILL.md`)

A **Skill** is a Markdown playbook (`SKILL.md`) with YAML frontmatter teaching a Mate *how* to execute a recurring workflow.

### `SKILL.md` Template
```markdown
---
name: Weekly Portfolio Briefing
description: Compiles key project updates and memory notes into an executive summary.
category: Productivity
origin_inspiration: Custom Workflow
recommended_tools:
  - memory_recall
  - knowledge_search
  - file_read
  - memory_store
---

# Weekly Portfolio Briefing

## When to Use
Use whenever the user asks for a weekly status report or portfolio summary.

## Step-by-Step Instructions
1. Query `memory_recall` and `knowledge_search` for recent milestones and specs.
2. Read relevant status files in the workspace via `file_read`.
3. Present a 3-section brief: Highlights, Risks, Next Actions with `[Source: ...]` citations.
```

### Importing & Authoring
- **Manual Import:** Open **Tools & Skills Studio → Manual Local Import** with a `.md` file or `.zip` containing `SKILL.md`. Autobots scans for risky shell patterns (e.g., `curl | bash`, `.env` exposure) before saving.
- **Guided Skill Creator:** Enter a plain-English idea and click **Draft with AI** to auto-generate triggers, recommended tools, and steps, then customize and assign to Mates.

---

## Part B: Creating or Importing Custom Python Tools (`.py`)

Custom tools live in `~/.autobots/custom/tools/<name>.py` and export:
1. **`TOOL_SPEC`** (`dict` with `name`, `description`, `category`, `risk_level`, `parameters` JSON Schema)
2. **`run(args: dict, ctx: dict) -> str`** (synchronous **or** `async def run(...)`)

### Example 1: Synchronous Custom Tool
```python
"""Custom Autobots Tool: word_counter"""

TOOL_SPEC = {
    "name": "word_counter",
    "description": "Counts words and characters in an input string.",
    "category": "Text",
    "risk_level": "safe",  # "safe" or "requires_approval"
    "parameters": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "Text to analyze"},
        },
        "required": ["text"],
    },
}


def run(args: dict, ctx: dict) -> str:
    text = str(args.get("text", ""))
    return f"Words: {len(text.split())}, Characters: {len(text)}"
```

### Example 2: Async / Non-Blocking SDK or HTTP Check Tool (Great for 24/7 Cron!)
If your custom tool calls a blocking SDK or external API, wrap it with `asyncio.to_thread(...)` so FastAPI stays responsive, and return structured prefixes (e.g., `UNCHANGED:` vs. `ALERT:`) so a scheduled cron prompt can reply `NO_ALERT` when quiet:

```python
"""Custom Autobots Tool: service_health_probe"""

import asyncio
import httpx

TOOL_SPEC = {
    "name": "service_health_probe",
    "category": "CloudOps",
    "risk_level": "safe",
    "description": "Checks an internal HTTP health endpoint for 24/7 Cron monitoring.",
    "parameters": {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Health endpoint URL"},
        },
        "required": ["url"],
    },
}


async def run(args: dict, ctx: dict) -> str:
    url = str(args.get("url", "")).strip()
    if not url:
        return "ERROR: Missing url."
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url)
    if resp.status_code == 200:
        return f"OK: {url} returned HTTP 200."
    return f"ALERT: {url} returned HTTP {resp.status_code}."
```

Then pair it in **Memory & Cron** (`0 */2 * * *`):
> *"Call `service_health_probe`. If it starts with `OK:`, reply strictly starting with `NO_ALERT — ` + the status so Telegram isn't spammed. Otherwise report the full alert without `NO_ALERT`."*

---

## Guided Tool Creator, AST Security Inspection & Dry-Run Sandbox

1. Open **Tools & Skills Studio → Guided Tool Creator + Sandbox**.
2. Choose **Python**, **CLI Wrapper**, or **HTTP/Webhook**, define parameters, and pick `safe` vs. `requires_approval`.
3. Click **Generate Python Tool Code →**, supply sample JSON args, and click **Dry-Run Test**. Autobots executes it in an isolated temp directory with a 15-second timeout before saving or assigning to bots.
4. For manually imported `.py` files, Autobots runs Python **AST inspection** flagging sensitive imports (`subprocess`, `os`, `socket`, `httpx`) and `eval`/`exec` calls for review.

---

## Local-LLM Deterministic Swarm Tool Pattern (v1.1.0)

Small local models (`3B–4B`) are most reliable when **deterministic Python tools** own parsing, deduplication, file jails, diffs, and safety enforcement while the LLM handles classification, synthesis, and drafting:

- **Focused tool sets:** Keep specialist bots to 3–5 tools (`local_swarm_tools.py`, `local_kb.py`, `web_browser_agent.py`).
- **Two-step human approvals:** `curated_tools.py` injects `ctx["request_approval"]` into custom tools—prepare/autofill the action **first**, and prompt Telegram Approve/Deny **only** when ready for an irreversible step (e.g., final form submit).
- **Zero-LLM-exposure vaults:** Keep portal passwords strictly inside macOS Login Keychain (`job-vault` / `job_portal_vault.py`), performing blind Playwright fills inside the bridge without exposing credentials to any tool response or prompt.
- **Sidecar isolation:** Run embedding models (`nomic-embed-text-v1.5`) on port `8081` separate from chat models on port `8080` so model switches never interrupt semantic search.
