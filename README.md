# Autobots — Hybrid Local + Cloud Multi-Agent & Telegram Platform

> **Designed, Architected, and Created by Dr. Timothy Tok ([@drtim83](https://github.com/drtim83))**  
> License: MIT

**Autobots** merges the strongest ergonomics of **OpenClaw** and **Hermes Agent** into a lightweight, Apple-Silicon-friendly multi-agent platform with a native macOS app (`Autobots.dmg`), full Bot Studio UI, **dual-brain LLM routing** (local `llama.cpp` + Google Gemini API), **`/swarm`** orchestration, and **Telegram command & approval control**.

---

## Key Capabilities

| Feature | Inspiration | How Autobots Implements It |
| :--- | :--- | :--- |
| **Markdown Bot Workspaces** | OpenClaw | Every bot lives in `~/.autobots/bots/<bot-id>/` with editable `SOUL.md`, `IDENTITY.md`, `USER.md`, `HEARTBEAT.md`, and `TOOLS.md`. |
| **Persistent FTS5 + Vector Memory** | Hermes Agent | Async SQLite (WAL) + FTS5 BM25 recall + optional local `nomic-embed-text` semantic similarity + history compression. |
| **Dual-Brain LLM Router** | Hybrid Architecture | Seamlessly routes between local `llama-server` (`127.0.0.1:8080/v1`) and Google Gemini (`gemini-3.5-flash-lite` or any model on your key), with `asyncio.Semaphore(1)` RAM protection for 8 GB M2 Macs. |
| **Multi-Agent & `/swarm`** | Native Coordinator/Workers | Launch `/swarm <goal>` from Telegram or the UI. Coordinator plans subtasks, specialist bots execute on a shared SQLite board, and results synthesize back to Telegram. |
| **Telegram Command Center** | OpenClaw + Hermes | Allowlist/pairing security, `@botname` routing, Telegram Forum Topics, multimodal photos/voice/docs, and inline **Approve / Deny** buttons for risky shell/file commands. |
| **Proactive Heartbeats & Cron** | OpenClaw + Hermes | Local-LLM heartbeats ($0 cost) + 5-field cron jobs that only alert Telegram when actionable. |
| **Curated Local Library & Studio** | Curated Local Design | Built-in OpenClaw/Hermes-style tools & skills with **zero remote ClawHub/OpenClaw registry downloads**. Extend via **Manual Local Import** (`.md`/`.zip`/`.py`) or **Guided Creators + Dry-Run Sandbox**. |

---

## Quickstart

### Option A: macOS App (`Autobots.dmg`)
1. Build or open `dist/Autobots.dmg` and drag **Autobots.app** into `/Applications`.
2. Launch **Autobots** from Spotlight or the Menu Bar icon.
3. Complete the **Setup & Prerequisites** wizard inside the app (install `llama.cpp`, download an 8 GB-friendly GGUF model, add your Gemini API key & Telegram Bot Token).

### Option B: CLI / Development Mode
```bash
uv venv --python 3.11
uv pip install -e ".[dev]"
cd frontend && npm install && npm run build && cd ..
uv run --python 3.11 autobots doctor
uv run --python 3.11 autobots serve
```
Then open **http://127.0.0.1:8787** in your browser.

---

## Telegram Commands Cheat Sheet
- `/bots` — List all registered Autobots
- `/use <bot_id>` — Switch active bot in the current chat
- `/newbot <name> | <role>` — Create a new bot directly from Telegram
- `/model <local|flash|pro|auto|fallback>` — Change model routing live
- `/swarm <goal>` — Start a Coordinator + Worker multi-agent mission
- `/swarm_status [run_id]` — Check swarm task progress
- `/swarm_stop <run_id>` — Stop an active swarm
- `/delegate <bot_id> <task>` — Hand off a single task to a specialist bot
- `/memory <query>` — Search persistent FTS5 memories
- `/skills` · `/cron` · `/status`

---

## Documentation
- [Prerequisites & Hardware Guide](docs/PREREQUISITES.md)
- [User Guide](docs/USER_GUIDE.md)
- [Custom Tools & Skills Authoring Guide](docs/CUSTOM_TOOLS_AND_SKILLS_GUIDE.md)

---

## Author & Credits
**Dr. Timothy Tok** ([@drtim83](https://github.com/drtim83)) — Architecture, Backend Runtime, Dual-Brain Router, Bot Studio UI, Curated Library, and macOS Packaging.
