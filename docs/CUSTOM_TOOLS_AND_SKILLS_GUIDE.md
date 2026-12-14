# Custom Tools & Skills Authoring Guide

*By Dr. Timothy Tok ([@drtim83](https://github.com/drtim83))*

Autobots ships with a **curated local library** of OpenClaw- and Hermes-inspired tools and skills. **Remote downloading from OpenClaw/ClawHub is intentionally excluded** so every capability running on your Mac remains local, private, and auditable.

Instead, you extend Autobots in two safe ways inside **Tools & Skills Studio**:
1. **Manual Local Import** (`.md`, `.zip`, `.py` files from your disk)
2. **Guided Skill & Tool Creators** (with optional AI drafting and an isolated **Dry-Run Test Sandbox**)

---

## Part A: Creating or Importing Skills (`SKILL.md`)

A **Skill** is a Markdown playbook (`SKILL.md`) with YAML frontmatter teaching a bot *how* to execute a recurring workflow.

### `SKILL.md` Template
```markdown
---
name: Weekly Portfolio Briefing
description: Compiles key project updates and memory notes into an executive summary.
category: Productivity
origin_inspiration: Custom Workflow
recommended_tools:
  - memory_recall
  - file_read
  - memory_store
---

# Weekly Portfolio Briefing

## When to Use
Use whenever the user asks for a weekly status report or portfolio summary.

## Step-by-Step Instructions
1. Query `memory_recall` for recent project milestones.
2. Read relevant status files in the workspace via `file_read`.
3. Present a 3-section brief: Highlights, Risks, Next Actions.
```

### Importing Locally
- Open **Tools & Skills Studio → Manual Local Import**.
- Choose a `.md` file or a `.zip` archive containing `SKILL.md`.
- Autobots automatically parses frontmatter and scans for risky shell patterns (e.g., `curl | bash`, `.env` credential references) before letting you confirm and assign to bots.

### Guided Skill Creator
- Open **Tools & Skills Studio → Guided Skill Creator**.
- Optionally enter a plain-English idea and click **Draft with AI** to auto-populate the title, triggers, recommended tools, and steps, then customize and save.

---

## Part B: Creating or Importing Custom Python Tools (`.py`)

A **Custom Tool** is a Python module saved in `~/.autobots/custom/tools/<name>.py` that exports:
1. **`TOOL_SPEC`** (`dict` with `name`, `description`, `category`, `risk_level`, `parameters` JSON Schema)
2. **`run(args: dict, ctx: dict) -> str`** (sync or async function)

### Custom Python Tool Template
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
            "text": {
                "type": "string",
                "description": "Text to analyze",
            }
        },
        "required": ["text"],
    },
}


def run(args: dict, ctx: dict) -> str:
    text = str(args.get("text", ""))
    words = len(text.split())
    return f"Words: {words}, Characters: {len(text)}"
```

### Guided Tool Creator & Dry-Run Sandbox
1. Go to **Tools & Skills Studio → Guided Tool Creator + Sandbox**.
2. Pick **Python**, **CLI Wrapper**, or **HTTP/Webhook**, add parameters visually, and select `safe` vs `requires_approval`.
3. Click **Generate Python Tool Code →**, enter sample JSON arguments, and click **Dry-Run Test**. Autobots runs your code inside an isolated temporary directory with a 15-second timeout before you ever save or assign it to a bot.
4. For `.py` files imported manually, Autobots runs a Python **AST security inspection** flagging imports (`subprocess`, `os`, `socket`, `httpx`) and dynamic `eval`/`exec` calls so you always stay in control.
