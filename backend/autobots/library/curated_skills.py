"""Curated local OpenClaw + Hermes inspired skills library (100% local, no external ClawHub fetches)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from ..config import ConfigManager


CURATED_SKILLS: list[dict[str, Any]] = [
    {
        "slug": "morning-briefing-heartbeat",
        "name": "Daily Briefing & Heartbeat Watcher",
        "category": "Proactivity",
        "origin_inspiration": "OpenClaw HEARTBEAT.md + Hermes Routines",
        "description": "Lightweight periodic check-in designed for local llama.cpp ($0 cost). Only notifies Telegram when actionable items or system warnings exist.",
        "recommended_tools": ["memory_recall", "cron_manage", "file_read"],
        "instructions": """# Daily Briefing & Heartbeat Watcher

## Purpose
Run inexpensive background check-ins without waking the user unnecessarily.

## Procedure
1. Recall recent high-importance memories (`memory_recall`) and inspect active cron schedules (`cron_manage`).
2. Check if any deadline, alert, or follow-up item is overdue or requires user action.
3. **Zero-Noise Rule:** If nothing requires attention during a heartbeat run, reply strictly with `HEARTBEAT_OK`.
4. When something IS actionable, deliver a concise 3-bullet summary (Priority, Context, Recommended Next Step).
""",
    },
    {
        "slug": "deep-research-synthesis",
        "name": "Deep Research & Executive Synthesis",
        "category": "Research",
        "origin_inspiration": "Hermes Research Workflow",
        "description": "Multi-source web search, page extraction, cross-verification, and structured executive report generation.",
        "recommended_tools": ["web_search", "web_fetch", "memory_store", "memory_recall"],
        "instructions": """# Deep Research & Executive Synthesis

## Procedure
1. Check existing knowledge first using `memory_recall`.
2. Run focused queries via `web_search` covering multiple angles (official docs, benchmarks, counter-arguments).
3. Fetch top primary sources with `web_fetch` rather than relying on snippets alone.
4. Synthesize into:
   - **Executive Answer** (2-3 sentences)
   - **Key Findings** (with exact source URLs)
   - **Risks / Trade-offs**
   - **Recommended Action**
5. Save durable facts for future sessions using `memory_store`.
""",
    },
    {
        "slug": "codebase-auditor",
        "name": "Codebase Reviewer & Architecture Auditor",
        "category": "Engineering",
        "origin_inspiration": "Hermes Engineering Skill",
        "description": "Inspects local repositories for bugs, security issues, architecture drift, and test gaps without blind edits.",
        "recommended_tools": ["file_search", "file_read", "shell_exec", "memory_store"],
        "instructions": """# Codebase Reviewer & Architecture Auditor

## Procedure
1. Map the repository layout using `file_search` before reading individual files.
2. Inspect entry points, configuration, auth boundaries, and dependency manifests via `file_read`.
3. Look specifically for:
   - Hardcoded secrets or unsafe subprocess/SQL patterns
   - Missing error handling, race conditions, or unbounded resource usage
   - Test coverage gaps
4. Run existing read-only checks/tests (`pytest`, `npm test`, `git status`) via `shell_exec` when asked.
5. Report findings ordered by severity (`Critical`, `High`, `Medium`, `Low`) with exact file paths.
""",
    },
    {
        "slug": "document-summarizer",
        "name": "Document & Meeting Notes Summarizer",
        "category": "Productivity",
        "origin_inspiration": "OpenClaw Workspace Skill",
        "description": "Distills long documents, specs, or meeting transcripts into decisions, owners, action items, and persistent memories.",
        "recommended_tools": ["file_read", "memory_store", "memory_recall"],
        "instructions": """# Document & Meeting Notes Summarizer

## Procedure
1. Read the source text completely (`file_read` or user message).
2. Extract:
   - **TL;DR** (max 3 lines)
   - **Decisions Made**
   - **Action Items** (Owner, Deliverable, Due Date)
   - **Open Questions / Blockers**
3. Store key decisions and deadlines via `memory_store` tagged with the project name.
""",
    },
    {
        "slug": "macos-system-health",
        "name": "macOS Resource & Local LLM Health Check",
        "category": "Operations",
        "origin_inspiration": "OpenClaw + Apple Silicon Ops",
        "description": "Monitors Apple Silicon memory pressure, disk space, and local llama-server responsiveness via safe read-only checks.",
        "recommended_tools": ["shell_exec", "memory_recall"],
        "instructions": """# macOS Resource & Local LLM Health Check

## Procedure
1. Run read-only diagnostics via `shell_exec`:
   - `df -h /` (disk usage)
   - `vm_stat` / `memory_pressure` (RAM pressure on 8 GB Apple Silicon)
   - `ps aux | grep -E "llama-server|autobots" | head -n 10`
2. Flag immediately if free disk < 10 GB or memory pressure is high.
3. Recommend unloading unused GGUF models or switching heavy tasks to Gemini when RAM is tight.
""",
    },
    {
        "slug": "workflow-skill-capturer",
        "name": "Hermes Workflow-to-Skill Capturer",
        "category": "Meta-Learning",
        "origin_inspiration": "Hermes Self-Improving Skills",
        "description": "Turns a successfully solved multi-step workflow into a clean, reusable SKILL.md draft for the owner to review and save.",
        "recommended_tools": ["memory_recall", "file_write"],
        "instructions": """# Workflow-to-Skill Capturer

## Procedure
1. After solving a repeatable multi-step task, summarize the exact trigger condition, tools used, ordered steps, and edge cases.
2. Format it as a valid `SKILL.md` document with YAML frontmatter (`name`, `description`, `recommended_tools`).
3. Present the draft to the user (or save into their bot workspace `skills/` only with explicit confirmation) so they can review and enable it in the Skills Studio.
""",
    },
]


def render_skill_markdown(
    name: str,
    description: str,
    recommended_tools: list[str],
    body: str,
    category: str = "Custom",
    origin_inspiration: str = "User Authored",
) -> str:
    """Render a clean SKILL.md document with YAML frontmatter."""
    fm = {
        "name": name,
        "description": description,
        "category": category,
        "origin_inspiration": origin_inspiration,
        "recommended_tools": recommended_tools,
    }
    yaml_text = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{yaml_text}\n---\n\n{body.strip()}\n"


def parse_skill_markdown(raw_text: str) -> tuple[dict[str, Any], str]:
    """Parse YAML frontmatter + markdown body from a SKILL.md string."""
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", raw_text, re.DOTALL)
    if not match:
        return {"name": "", "description": ""}, raw_text.strip()
    meta = yaml.safe_load(match.group(1)) or {}
    if not isinstance(meta, dict):
        meta = {}
    return meta, match.group(2).strip()


class CuratedSkillManager:
    """Materializes curated local skills and merges them with user-imported/created skills."""

    def __init__(self, cfg_mgr: ConfigManager) -> None:
        self.cfg_mgr = cfg_mgr
        self._materialize_curated()

    def _materialize_curated(self) -> None:
        for sk in CURATED_SKILLS:
            sdir = self.cfg_mgr.library_dir / "skills" / sk["slug"]
            sdir.mkdir(parents=True, exist_ok=True)
            sfile = sdir / "SKILL.md"
            content = render_skill_markdown(
                name=sk["name"],
                description=sk["description"],
                recommended_tools=sk["recommended_tools"],
                body=sk["instructions"],
                category=sk["category"],
                origin_inspiration=sk["origin_inspiration"],
            )
            sfile.write_text(content, encoding="utf-8")

    def list_all_skills(self) -> list[dict[str, Any]]:
        skills: list[dict[str, Any]] = []
        for source, root in (
            ("curated", self.cfg_mgr.library_dir / "skills"),
            ("custom", self.cfg_mgr.custom_dir / "skills"),
        ):
            if not root.exists():
                continue
            for entry in sorted(root.iterdir()):
                skill_md = entry / "SKILL.md"
                if not entry.is_dir() or not skill_md.exists():
                    continue
                raw = skill_md.read_text(encoding="utf-8")
                meta, body = parse_skill_markdown(raw)
                skills.append(
                    {
                        "slug": entry.name,
                        "source": source,
                        "name": meta.get("name") or entry.name,
                        "description": meta.get("description") or "",
                        "category": meta.get("category") or ("Custom" if source == "custom" else "General"),
                        "origin_inspiration": meta.get("origin_inspiration") or source,
                        "recommended_tools": meta.get("recommended_tools") or [],
                        "content": raw,
                        "body": body,
                        "path": str(skill_md),
                    }
                )
        return skills

    def get_skill(self, slug: str) -> dict[str, Any] | None:
        for s in self.list_all_skills():
            if s["slug"] == slug:
                return s
        return None
