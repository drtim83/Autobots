# Autobots — Hybrid Local + Cloud Multi-Agent Cockpit

> **Designed, Architected, and Created by Dr. Timothy Tok ([@drtim83](https://github.com/drtim83))**  
> **License:** MIT

**Autobots** is a lightweight, self-hosted multi-agent platform combining **Collaborative Workspaces** (multi-`@mention` Mates & SQLite FTS5 Knowledge Base RAG with page citations), **Autonomous `/swarm` Missions**, **Dual-Brain LLM Routing** (local `llama.cpp` + Google Gemini), **Google Workspace + Microsoft Outlook/M365 OAuth**, a **Telegram Command Center**, and an optional **24/7 Cloud VM + Native macOS Relay** (`Autobots.app` / `.dmg`).

Engineered to stay ultra-lean on both **8–16 GB Apple Silicon Macs** and **1 GiB Linux Cloud VMs** without heavy vector-DB or Electron memory overhead.

---

## Architecture Overview

```text
+----------------------------------+      +-------------------------------------+
|   Desktop Cockpit (React + UI)   |      |       Telegram Bot (@BotFather)     |
|  • Workspaces, Folders, Threads  |      |  • @mate & multi-@mate teams        |
|  • @mention & HANDOFF Threads    |      |  • Voice notes (Whisper / Gemini)   |
|  • Knowledge Base (PDF/DOCX/MD)  |      |  • Photos, PDFs & Approve/Deny UI   |
+----------------+-----------------+      +------------------+------------------+
                 | REST + WebSocket                          | Long Polling
                 +---------------------+---------------------+
                                       v
+-------------------------------------------------------------------------------+
|               Autobots Core (FastAPI + SQLite WAL / FTS5, ~50 MB)             |
|                                                                               |
|  WorkspaceManager (Threads, Multi-@mention, HANDOFF chains)                   |
|  KnowledgeManager (PDF/DOCX/MD/Drive chunking, FTS5 BM25 + [Source:] cites)   |
|  SwarmOrchestrator (/swarm Coordinator + Workers on shared SQLite board)      |
|  ProactiveScheduler (5-field Cron with NO_ALERT silence + Heartbeats)         |
|  ApprovalManager (Human-in-the-loop gate for shell, write, email, MacOps)     |
+------------------+-----------------------------------------+------------------+
                   |                                         |
        Dual-Brain LLMRouter                        Native / Cloud Integrations
                   |                                         |
      +------------+------------+               +------------+------------+
      v                         v               v            v            v
llama-server              Google Gemini    Google       Microsoft     Mac Relay Bridges
(127.0.0.1:8080)          API (Flash/Pro)  Workspace    Graph API     • NativeMacBridge :8788
+ Nomic Embed :8081       Thinking toggle  (Gmail/Cal/  (Outlook &    • BrowserBridge :8789
Semaphore(1) RAM guard                     Drive/Docs)  M365 OAuth)   • Keychain Vault (blind)
```

---

## Key Capabilities

| Capability | How Autobots Implements It |
| :--- | :--- |
| **Collaborative Workspaces & Multi-Mate Threads** | Organize projects into **Workspaces** (with shared Briefs) and **Folders → Threads**. Mention one or multiple Mates (`@perceptor @wheeljack ...`) in a single message; Mates read shared thread context and can hand off via `HANDOFF @mate: ...` (loop-capped). |
| **Grounded Knowledge Base (FTS5 RAG + Citations)** | Upload PDFs (`pypdf`), DOCX, Markdown, CSV, HTML, Notes, or Google Drive files scoped to a **Workspace** or an individual **Mate**. Retrieved chunks are cited inline (`[Source: title, p.X]`) with click-to-preview excerpts. Zero external vector DB required. |
| **Dual-Brain LLM Router** | Route per bot or live (`auto`, `local`, `gemini`, `fallback`). `llama-server` handles private/free local inference with an `asyncio.Semaphore(1)` RAM guard; Google Gemini handles heavy reasoning, coding, and multimodal voice/images with toggleable thinking mode. |
| **Autonomous `/swarm` & 6 Local-LLM Swarms** | Launch `/swarm <goal>` for general multi-agent missions, or 1-trigger **100% local-LLM (`Qwen3-4B`) Swarms**: `job hunt` (`/jobhunt`), `briefing` (`/brief`), `prep <company>` (`/prep`), `ops check` (`/ops`), `watch <url>` (`/watch`), `review doc <file>` (`/review`), and `kb <query>` (`/kb`). |
| **Dedicated `Nomic Embed Text v1.5` Sidecar (`:8081`)** | Tiny ~71 MB RAM `llama-server --embedding` sidecar serving 768-dim vectors (`search_document:` / `search_query:`) for hybrid **SQLite FTS5 + cosine semantic Memory** and the local **`kb`** Knowledge Base (`knowledge_base.db`) with zero chat-semaphore blocking. |
| **Harnessed Browser Bridge (`:8789`) & Keychain Vault** | Playwright-driven Chrome bridge with strict domain allowlist, emergency kill switch, `.pdf`-only upload jail, rolling rate limit, daily submit cap, **2-step Telegram Approve-to-Submit**, and a Mac-local **macOS Keychain Vault (`job-vault`)** for zero-LLM-exposure blind logins. |
| **Dual Cloud VM + MacBook Relay Telemetry** | **Local LLM Manager** and **Setup & Prerequisites** display live stats for **both** the 24/7 Cloud VM and the connected Apple Silicon MacBook Relay (`chip`, RAM, disk, battery, `llama-server` RAM, and `Embed :8081` health), merging Mac chat models first in the selector. |
| **Hardened `@mention` & MacOps Safety** | Unknown `@bot` mentions return an explicit error instead of silently falling back to `@optimus`. `mac_type_in_app` blocks shells/Finder and requires approval; dangerous shell patterns are blocked directly in `curated_tools.py`. |
| **Proactive Cron & Heartbeats** | Schedule 5-field cron jobs or periodic local-LLM heartbeats (`HEARTBEAT.md`). Supports silent **`NO_ALERT` / `CRON_OK` / `HEARTBEAT_OK`** responses so background checks stay quiet until something actually needs attention. |
| **Google Workspace & Microsoft 365** | OAuth 2.0 PKCE integrations for **Gmail, Google Calendar, Drive, Docs, Sheets, Slides**, plus multi-account **Microsoft Outlook & Work/University M365** (with macOS Apple Mail/Calendar fallback). |
| **Curated Local Studio & Security Gates** | Zero remote third-party skill registry downloads. Build or import custom `.py` tools (with **AST security inspection** & **15s Dry-Run Sandbox**) and `SKILL.md` playbooks. Mutating tools require explicit **Approve / Deny** via Telegram or UI. |
| **Native macOS App & Cloud Relay Mode** | Tiny Swift `WebKit` wrapper (`Autobots.app` / `.dmg`) featuring **NativeMacBridge** (`CGEvent` keystrokes + `screencapture` inside the signed app bundle so TCC permissions persist) and reverse SSH Cloud Relay support. |

---

## Choosing the Right Mode: Workspaces vs. Cron vs. `/swarm`

| Mode | Best When You Want... | Example Prompt / Setup |
| :--- | :--- | :--- |
| **Workspaces (`@mention` threads)** | Interactive multi-expert collaboration where you steer step-by-step and ground answers in uploaded PDFs/notes. | `@jazz analyze my fit against this JD using my uploaded resume, then @blaster draft a 5-line outreach note.` |
| **Cron (`Memory & Cron`)** | Repeatable checks on a clock, 24/7, with Telegram alerts only when actionable (`NO_ALERT` otherwise). | Cron `0 */2 * * *` checking cloud capacity, inbox urgencies, or morning calendar briefings at `0 8 * * 1-5`. |
| **Swarm (`/swarm`)** | Fire-and-forget autonomous delivery of a multi-stage deliverable requiring 3+ specialist skills. | `/swarm Build an interview dossier on <Company>: 2026 strategy, competitors, technical architecture angles, and 5 VP questions.` |
| **Telegram Direct (`@bot`)** | Fast mobile actions, voice notes, photos, and remote MacBook control on the move. | `@ratchet summarize unread Gmail & Outlook today` or `/screenshot` |

---

## Starter Bot Fleet (10 Preconfigured Personas)

Each bot lives in `~/.autobots/bots/<bot-id>/` with editable `SOUL.md`, `IDENTITY.md`, `USER.md`, `HEARTBEAT.md`, and `TOOLS.md`:

| Handle | Name | Specialty |
| :--- | :--- | :--- |
| `@optimus` | Optimus | Chief Coordinator & `/swarm` Commander |
| `@ratchet` | Ratchet | Executive Chief of Staff (Gmail, Google Calendar, Outlook, M365) |
| `@teletraan` | Teletraan-1 | Live Web Search & Gemini Research Oracle |
| `@perceptor` | Perceptor | Deep Technical Researcher & Synthesis Analyst |
| `@wheeljack` | Wheeljack | Software Architect, Builder & IaC Specialist |
| `@jazz` | Jazz | Career & Job-Hunt Strategist |
| `@blaster` | Blaster | Executive Communications & Content Drafter |
| `@hound` | Hound | Document & PDF Contract/RFP Analyst |
| `@ironhide` | Ironhide | MacOps & Remote macOS Controller |
| `@bumblebee` | Bumblebee | Fast Assistant, Reminders & Proactive Cron/Heartbeat Watcher |

---

## Real-World Use Cases

1. **Executive Pre-Sales & RFP War Room:** Upload an RFP PDF + architecture notes to a Workspace → run `@hound extract mandatory requirements and deadlines, then @wheeljack draft the cloud architecture and @blaster write the executive summary`.
2. **Grounded Career & Job-Hunt Cockpit:** Upload your PDF resume to **Career & Job Hunt** → ask `@jazz` to score your fit against a pasted JD using `[Source: resume, p.1]` citations, then hand off to `@blaster` for tailored outreach.
3. **Unified Morning Briefing (Gmail + Outlook):** Schedule `@ratchet` on weekdays (`0 8 * * 1-5`) or message Telegram to summarize unread Gmail + Outlook threads and today's calendar events before your first meeting.
4. **24/7 Cloud Resource & API Watchers:** Run Autobots on a free/low-cost Linux cloud VM with a custom Python tool and `0 */2 * * *` cron job using the `NO_ALERT` convention so you are only pinged on Telegram when an event triggers.
5. **Remote MacBook Control Over Reverse SSH:** Leave `Autobots.app` running in Cloud Relay mode on macOS so `@ironhide` can capture screenshots or paste text into Mac apps securely from Telegram while away from your desk.

---

## Quickstart

### Option A: Native macOS App (`Autobots.dmg`)
```bash
# 1. Install frontend dependencies & build static UI
cd frontend && npm install && npm run build && cd ..

# 2. Build Autobots.app and dist/Autobots.dmg
./macos_app/build_dmg.sh
```
Open `dist/Autobots.dmg`, drag **Autobots.app** into `/Applications`, launch it, and complete the **Setup & Prerequisites** wizard inside the app.

### Option B: CLI / Development Mode (macOS or Linux)
```bash
uv venv --python 3.11
uv pip install -e ".[dev]"
cd frontend && npm install && npm run build && cd ..

# Verify system health & prerequisites
uv run --python 3.11 autobots doctor

# Start FastAPI + React UI on http://127.0.0.1:8787
uv run --python 3.11 autobots serve
```
Run automated tests anytime with:
```bash
uv run --python 3.11 pytest -q
```

### Option C: 24/7 Cloud VM + MacBook Relay (Terraform Included)
Deploy Autobots 24/7 on an Ubuntu 24.04 cloud VM (`systemd` + 2 GiB swap for 1 GiB instances) and link your Mac via SSH tunnel (`-L 8787` UI + `-R 8788` `NativeMacBridge`):
- See the Terraform stack & deployment guide in [infra/azure-vm/README.md](infra/azure-vm/README.md).
- To enable Cloud Relay on macOS, configure `~/.autobots/relay.json` as documented in [docs/USER_GUIDE.md](docs/USER_GUIDE.md).

---

## Telegram Commands Cheat Sheet

- `@botname <prompt>` — Route directly to one Mate (e.g., `@ratchet check my calendar`)
- `@bot1 @bot2 <prompt>` — Run up to 4 Mates sequentially in one Telegram thread
- `/bots` — List active bots and routing policies
- `/use <bot_id>` — Set active default bot for the current Telegram chat
- `/newbot <name> | <role>` — Create a new bot directly from Telegram
- `/model <local|flash|pro|auto|fallback>` — Switch routing policy live
- `/think <on|off|status>` — Toggle Gemini thinking mode cleanly
- `/swarm <goal>` · `/swarm_status [run_id]` · `/swarm_stop <run_id>` — Manage autonomous Swarm missions
- `/jobhunt` (`job hunt`) · `/brief` (`briefing`) · `/prep <company>` · `/ops` (`ops check`) · `/watch <url|list|run>` · `/review <file>` · `/kb <index|list|question>` — Launch 100% local-LLM Swarms
- `/delegate <bot_id> <task>` — Hand off a task to another Mate
- `/google` · `/outlook` · `/gmail` — Check connected Workspace email/calendar integrations
- `/screenshot` · `/awake <on|off>` — Capture Mac screen via NativeMacBridge or toggle `caffeinate`
- `/memory <query>` · `/skills` · `/cron` · `/status` · `/help`
- Reply **`approve`** / **`deny`** (or tap inline buttons) whenever an action requests human approval.

---

## Security & Privacy by Design

- **Local Secret Storage:** API keys and OAuth tokens stay strictly in `~/.autobots/` (`chmod 0600`) — never committed to git.
- **No Unaudited Remote Skill Downloads:** Third-party OpenClaw/ClawHub remote downloads are disabled; custom tools undergo AST safety checks and run in a 15s isolated dry-run sandbox before saving.
- **Human-in-the-Loop Approvals:** High-impact actions (`shell_exec`, outside-sandbox `file_write`, sending Gmail/Outlook emails, creating calendar events, Mac UI typing) pause for explicit confirmation via Telegram or Web UI.
- **Persistent macOS TCC Permissions:** `NativeMacBridge` executes inside the signed Swift app bundle (`Autobots.app`) rather than spawning external `osascript` subprocesses, keeping macOS permissions reliable across updates when signed with a local certificate.

---

## Documentation

- **[Operator Manual & Use-Case Playbook](docs/USER_GUIDE.md)** — Complete walkthrough of Workspaces, Knowledge Base RAG, `/swarm`, Cron, Telegram, OAuth setup, and Cloud Relay.
- **[Prerequisites & Hardware Sizing Guide](docs/PREREQUISITES.md)** — Apple Silicon (8 GB / 16 GB+), 1 GiB Cloud VM tuning, OAuth setup, and Whisper voice setup.
- **[Custom Tools & Skills Authoring Guide](docs/CUSTOM_TOOLS_AND_SKILLS_GUIDE.md)** — Writing `SKILL.md` playbooks and sync/async `.py` tools with `NO_ALERT` cron support.
- **[Azure Cloud VM Terraform Guide](infra/azure-vm/README.md)** — Provisioning and syncing a 24/7 Ubuntu cloud host.

---

## Author & Credits

**Autobots v1.1.0 — Created, Designed, and Maintained by Dr. Timothy Tok ([@drtim83](https://github.com/drtim83))**  
Architecture, FastAPI/SQLite/FTS5 Runtime, Dual-Brain LLM Router, `Nomic Embed Text v1.5` Semantic Memory & Local KB, 6 On-Demand 100%-Local Swarms, Harnessed Browser Bridge & macOS Keychain Vault, Dual VM/Mac Relay Telemetry, Hardened Safety Gates, Cloud Terraform IaC, and Native macOS Packaging.

If Autobots helps your workflow, feel free to star the repository or open an issue/PR!
