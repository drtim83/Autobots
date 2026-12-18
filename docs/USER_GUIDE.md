# Autobots — Operator Manual & Use-Case Playbook

> *Designed & Created by **Dr. Timothy Tok ([@drtim83](https://github.com/drtim83))***  
> Complete operational manual covering installation, Collaborative Workspaces, Knowledge Base RAG, `/swarm`, Proactive Cron, Telegram, OAuth integrations, and 24/7 Cloud Relay mode.

---

## Table of Contents

1. [Deployment Modes (Local Mac vs. 24/7 Cloud + Mac Relay)](#1-deployment-modes-local-mac-vs-247-cloud--mac-relay)
2. [Installation & First-Run Setup Wizard](#2-installation--first-run-setup-wizard)
3. [Workspace Email & Calendar Integrations (Google & Microsoft)](#3-workspace-email--calendar-integrations-google--microsoft)
4. [Collaborative Workspaces, Folders & Multi-Mate Threads](#4-collaborative-workspaces-folders--multi-mate-threads)
5. [Knowledge Base (SQLite FTS5 RAG & Citations)](#5-knowledge-base-sqlite-fts5-rag--citations)
6. [Managing Your Bot Fleet & Dual-Brain Routing](#6-managing-your-bot-fleet--dual-brain-routing)
7. [Autonomous Multi-Agent Missions (`/swarm`)](#7-autonomous-multi-agent-missions-swarm)
8. [Proactive Cron Schedules & Heartbeats (`NO_ALERT` Pattern)](#8-proactive-cron-schedules--heartbeats-no_alert-pattern)
9. [Telegram Command Center & Human-in-the-Loop Approvals](#9-telegram-command-center--human-in-the-loop-approvals)
10. [macOS Native Bridge, Signing & Troubleshooting](#10-macos-native-bridge-signing--troubleshooting)

---

## 1. Deployment Modes (Local Mac vs. 24/7 Cloud + Mac Relay)

Autobots supports two seamless ways to run:

1. **All-Local on macOS:** Both `uvicorn` and optional `llama-server` run directly on your MacBook (`127.0.0.1:8787`), ideal for 100% offline local-LLM work.
2. **24/7 Cloud VM + MacBook Relay (Recommended for Always-On Telegram & Cron):**
   - Deploy Autobots on a lightweight Ubuntu 24.04 cloud VM (`systemd` service `autobots`) so Telegram bots and scheduled Cron jobs keep running even when your MacBook lid is closed.
   - Configure `~/.autobots/relay.json` on your MacBook so `Autobots.app` opens SSH tunnels (`-L 8787` UI, `-R 8080` chat `llama-server`, `-R 8788` `NativeMacBridge`), while dedicated LaunchAgents tunnel `-R 8789` (Harnessed Browser Bridge + `/mac/health` + jailed `/mac/read_doc`) and `-R 8081` (`Nomic Embed Text v1.5` embedding sidecar).
   - Both **Local LLM Manager** and **Setup & Prerequisites** display live telemetry for **both** the Azure/Linux Cloud VM and the connected MacBook Relay (`chip`, RAM, disk, battery, `llama-server` RAM, and `Embed :8081` status).
   - The Cockpit sidebar telemetry footer displays live **Telegram**, **llama-server** (`ONLINE` / `STOPPED` / `CLOUD ONLY`), and **Mac Relay** (`ONLINE` / `OFFLINE`) health.

---

## 2. Installation & First-Run Setup Wizard

### macOS App (`Autobots.dmg`)
1. Build or download `dist/Autobots.dmg`, open it, and drag **Autobots.app** into `/Applications`.
2. Launch **Autobots**. The native Swift window opens the Studio UI at `http://127.0.0.1:8787` and starts `NativeMacBridge` on `127.0.0.1:8788` (authenticated by `~/.autobots/mac_bridge.token`).
3. Open **Setup & Prerequisites** in the sidebar:
   - **Local LLM (Optional):** Install `llama.cpp` via Homebrew and download a compact `Q4_K_M` GGUF model (saved in `~/.autobots/models/`).
   - **Google Gemini API Key:** Add your `GEMINI_API_KEY` from Google AI Studio and click **Save & Test Gemini Connection**.
   - **Telegram Bot:** Create a bot with `@BotFather` for `TELEGRAM_BOT_TOKEN`, add your numeric User ID from `@userinfobot` (or pair with `/pair <code>`), and click **Save, Connect & Test**.

### CLI / Developer Mode
```bash
uv venv --python 3.11
uv pip install -e ".[dev]"
cd frontend && npm install && npm run build && cd ..
uv run --python 3.11 autobots doctor
uv run --python 3.11 autobots serve
```

---

## 3. Workspace Email & Calendar Integrations (Google & Microsoft)

### Google Workspace (Gmail, Calendar, Drive, Docs, Sheets, Slides)
1. In Google Cloud Console, enable **Gmail, Calendar, Drive, Docs, Sheets, and Slides** APIs.
2. Configure OAuth Consent Screen (External, add your Gmail as a Test User) and create a **Desktop app** OAuth Client ID.
3. Save the downloaded `client_secret_*.json` to `~/Downloads` (or click **Import from Downloads** in Setup), then click **Connect Google Workspace** (`/api/google/oauth/start`).
4. Verify inside Telegram with `/google` or `@ratchet check my google calendar for the next 3 days`.

### Microsoft Outlook & Work/School M365 (Graph OAuth PKCE)
1. In Azure Portal (`portal.azure.com`) → **App registrations** → **New registration**:
   - Account types: **Accounts in any organizational directory and personal Microsoft accounts**.
   - Redirect URI (Web/Public client): `http://127.0.0.1:8787/api/microsoft/oauth/callback`.
   - Delegated permissions: `offline_access`, `User.Read`, `Mail.Read`, `Mail.ReadWrite`, `Mail.Send`, `Calendars.ReadWrite`.
2. Save the **Application (client) ID** via Setup UI (or `POST /api/microsoft/config`), then open `/api/microsoft/oauth/start?account=outlook` (or `?account=work` / `?account=utp` for organizational accounts).
3. Verify inside Telegram with `/outlook`. *(Note: Organizational accounts may require tenant IT admin consent; read-only fallback via macOS Apple Mail/Outlook scripts is available locally when Graph isn't consented yet.)*

---

## 4. Collaborative Workspaces, Folders & Multi-Mate Threads

The **Workspaces (Mates)** view gives you a 3-pane collaborative cockpit:

- **Left Pane (Workspaces, Folders & Threads):**
  - Switch between Workspaces (`General HQ`, `Career & Job Hunt`, `Research & Projects`) or click **+ New** to create custom project workspaces.
  - Organize conversations using **Folders** (`+` folder icon) and **Threads**; pin critical threads (`Pin` icon) or delete stale folders/threads cleanly.
- **Center Pane (Multi-Mate Shared Thread):**
  - **Shared Brief & Assigned Mates:** Click **Brief & Mates** to edit the workspace's standing instructions, select which Mates belong to the workspace, pick the default Mate (used when you don't type `@`), or delete non-default workspaces.
  - **Interactive `@mention` Composer:** Type `@` for live autocomplete or click any Mate pill in the thread header to insert `@mate` at your cursor.
  - **Multi-Mate Collaboration & Handoffs:**
    - Send `@perceptor @wheeljack compare SQLite FTS5 vs pgvector for a 1 GB VM and give a concrete schema`. Both Mates execute sequentially; `@wheeljack` reads `@perceptor`'s reply automatically.
    - Mates can also delegate to another specialist mid-thread with `HANDOFF @mate_id: <instruction>` (automatically capped to prevent infinite loops).
    - Inline error resilience: if one Mate in a chain hits an API/timeout error, its card reports the error without discarding earlier Mates' replies.
    - Email safety: typing email addresses like `recruiter@company.com` never falsely triggers `@bot` mentions.

---

## 5. Knowledge Base (SQLite FTS5 RAG & Citations)

The right-hand **Knowledge Base** drawer provides lightweight, citation-backed retrieval without any heavy external vector database:

- **Two Scopes:**
  - **Workspace Knowledge:** Shared across all Mates participating in the active Workspace.
  - **Mate Knowledge:** Private handbook/memory scoped to a specific bot (`@jazz`, `@wheeljack`, etc.)—also accessible via the `knowledge_search` tool in Telegram and 1-on-1 Live Console chats.
- **Supported Sources (up to 15 MB per file):**
  - **File Upload:** `.pdf` (page-labeled via `pypdf`), `.docx` (stdlib XML extraction), `.md`, `.txt`, `.csv`, `.json`, `.py`, `.html`.
  - **Quick Notes (`+ Note`):** Paste SOPs, briefs, or rubrics directly.
  - **Google Drive Import (`Drive`):** Import a Google Doc/Sheet/Slide/PDF by File ID.
- **Controls & Citations:**
  - Mute/unmute individual documents (`Active` / `Muted`) or delete them (automatically deletes chunk rows + files on disk; deleting a workspace or custom bot also cleans up its scoped KB files).
  - Run **Test RAG search** (supports Unicode text as well as punctuation/underscores) directly in the drawer.
  - Click any green `[Source: title, p.X]` badge beneath a Mate's message to inspect the exact retrieved passage.
- **Semantic Vector Sidecar (`Nomic Embed Text v1.5`, port `8081`) & `kb` Swarm:**
  - Running `nomic-embed-text-v1.5.Q4_K_M.gguf` as a dedicated `llama-server --embedding` sidecar (~71 MB RAM) enables hybrid **FTS5 + 768-dim cosine similarity** search across both `memories` and `knowledge_base.db` (`local_kb.py`).
  - Use **`kb index <filename|all>`** (searches local `~/.autobots/documents/`, Mac `~/Downloads`, or Google Drive), **`kb list`**, **`kb delete <filename>`**, or **`kb <question>`** (or `/kb ...` in Telegram) for grounded local `Qwen3-4B` RAG with inline chunk citations.

---

## 6. Managing Your Bot Fleet & Dual-Brain Routing

Open **Bot Fleet** to inspect or customize any of the 10 starter Mates (or create new ones):

- **Routing Policies (`model_policy`):**
  - `auto`: Local `llama-server` handles lightweight turns & heartbeats; complex tools, long prompts (>6,000 chars), or multimodal audio/image inputs route to Gemini.
  - `local`: 100% local `llama.cpp` inference (\$0 cost, full offline privacy).
  - `gemini`: Uses Google Gemini (`gemini_tier`: `flash` or `pro` as configured in **Settings**).
  - `fallback`: Prefers local `llama-server`, falling back automatically to Gemini if `llama-server` is offline.
- **Markdown Workspace Editor:** Edit `SOUL.md` (personality/constraints), `IDENTITY.md`, `USER.md`, `HEARTBEAT.md` (recurring checklist), and `TOOLS.md` live per bot.
- **Tool & Skill Toggles:** Grant or revoke curated/custom tools and `SKILL.md` playbooks with one click.

---

## 7. Autonomous Multi-Agent Missions (`/swarm`)

Use **`/swarm`** when you want **end-to-end delivery** of a complex multi-step project instead of manually prompting multiple rounds:

1. Start from **Swarm (`/swarm`)** in the UI or type `/swarm <goal>` in Telegram.
2. `@optimus` (Coordinator) plans subtasks and assigns specialist workers onto a shared SQLite Swarm Board.
3. Workers run across steps (respecting `asyncio.Semaphore(1)` on local LLMs so 8 GB Macs never thrash swap), and `@optimus` synthesizes one cohesive final report back to Telegram and the UI.

### 5 Ready-to-Use Swarm Playbooks
1. **Pre-Sales Solution Pack:**  
   `/swarm Prepare an enterprise AI Lakehouse solution brief for a regional telecom: 2026 cost/latency benchmarks, reference architecture, top security/governance risks, and a 1-page CTO pitch.`
2. **Pre-Call Company & Interview Dossier:**  
   `/swarm Build an interview prep dossier for <Company> — <Role>. Research recent news & strategy, likely technical/leadership questions, tailored positioning points, and 5 sharp questions to ask the VP.`
3. **Architecture Decision Record (ADR):**  
   `/swarm Evaluate SQLite FTS5 vs pgvector vs Qdrant for a 50-user internal RAG workspace. Compare TCO, operational complexity, and latency, then write a concrete decision memo.`
4. **Multi-Inbox Career Outreach Prep:**  
   `/swarm Check recent recruiter threads in Gmail and Outlook, prioritize the top 3 active opportunities, research each company, and draft tailored follow-up replies (present drafts for review; do NOT send).`
5. **Thought-Leadership Content Sprint:**  
   `/swarm Research top 5 enterprise Agentic AI adoption blockers in 2026, synthesize 3 actionable architectural patterns, and draft a 3-post LinkedIn series.`

### On-Demand 100% Local-LLM Swarms (`Qwen3-4B`, \$0 Cloud Calls)
All deterministic Swarms follow a strict **Python-for-facts + local-4B-for-synthesis** pattern with Telegram 1-tap approvals for irreversible actions:

| Trigger / Slash Command | Coordinator | Purpose |
| :--- | :--- | :--- |
| `job hunt` / `/jobhunt` | `@job-hunter` + `@browser-agent` | Gmail dedup, LinkedIn alert triage, harnessed Chrome Easy Apply & External ATS autofill, 2-step Telegram Approve-to-Submit |
| `briefing` / `morning brief` / `/brief` | `@ratchet` | Gmail + Calendar + Outlook/M365 + job-tracker follow-ups executive briefing |
| `prep <company>` / `dossier <company>` / `/prep` | `@perceptor` | Prior Gmail threads, tracker history, resume mapping & web news → 1-page interview cheat sheet |
| `ops check` / `watchdog` / `/ops` | `@ironhide` | Read-only Cloud VM + cron + MacBook `/mac/health` Green/Yellow/Red health report |
| `watch <https://url> [note]` / `monitor list\|run` / `/watch` | `@browser-agent` | Harnessed Chrome snapshot, screenshot & SHA-256 change diff |
| `review doc <file>` / `rfp <file>` / `/review` | `@hound` | Jailed PDF/doc chunking & sequential confidential red-flag Go/No-Go synthesis |
| `kb <index\|list\|delete\|question>` / `/kb` | `@hound` | Hybrid FTS5 + `Nomic Embed Text v1.5` semantic Knowledge Base & grounded RAG |

> **Harnessed Browser Bridge (`127.0.0.1:8789`) & Mac-Local Keychain Vault:** Automated Chrome runs behind a domain allowlist, emergency kill switch, `.pdf`-only upload jail, action rate limit, and daily submit cap. Store optional external ATS logins (Workday, SuccessFactors, etc.) exclusively in macOS Login Keychain via `~/.autobots/bin/job-vault add <domain>` — zero passwords are ever visible to any LLM.

---

## 8. Proactive Cron Schedules & Heartbeats (`NO_ALERT` Pattern)

Open **Memory & Cron** to create 5-field cron schedules (`minute hour day month weekday`) assigned to any Mate:

- **Silent Cron Convention:** If a scheduled bot's response begins with **`NO_ALERT`**, **`CRON_OK`**, or **`HEARTBEAT_OK`**, Autobots records `last_run_at`, `next_run_at`, and `last_result` in **Memory & Cron** **without** sending a noisy Telegram push. Telegram is notified only when an actionable condition or error occurs!
- **Example Schedules:**
  - **Weekday Morning Executive Brief (`0 8 * * 1-5` on `@ratchet`):**  
    *"Summarize unread urgent Gmail/Outlook emails from the last 24h and today's calendar schedule."*
  - **2-Hour Cloud Watchdog (`0 */2 * * *` on `@bumblebee`):**  
    *"Run my monitoring tool. If status is unchanged, reply strictly starting with `NO_ALERT — ` + one-line timestamp. If ready or degraded, report full details without `NO_ALERT`."*
- **Local Heartbeats:** Enable `heartbeat_minutes` (> 0) and edit a bot's `HEARTBEAT.md` checklist for zero-cost periodic local checks.

---

## 9. Telegram Command Center & Human-in-the-Loop Approvals

### Commands
| Command | Action |
| :--- | :--- |
| `/bots` | List all bots, roles, and active model policies |
| `/use <bot_id>` | Switch active bot for your Telegram chat |
| `/newbot <name> \| <role>` | Create a new specialist bot on the fly |
| `/model <local\|flash\|pro\|auto\|fallback>` | Update default model routing live |
| `/think <on\|off\|status>` | Toggle Gemini reasoning/thinking mode |
| `/swarm <goal>` | Start a Coordinator + Worker Swarm mission |
| `/swarm_status [id]` · `/swarm_stop <id>` | Inspect or halt Swarm runs |
| `/jobhunt` · `/brief` · `/prep <co>` · `/ops` · `/watch` · `/review` · `/kb` | Launch deterministic 100% local-LLM Swarms |
| `/delegate <bot_id> <task>` | Delegate one task to a specific Mate |
| `/google` · `/outlook` · `/gmail` | Inspect Google Workspace / Microsoft Graph connection status |
| `/screenshot` | Take a Mac screenshot via NativeMacBridge and send to Telegram |
| `/awake <on\|off>` | Toggle macOS `caffeinate` (on local Mac hosts) |
| `/memory <query>` · `/skills` · `/cron` · `/status` | Inspect FTS5 memory, skills, cron jobs, and system health |

### Multimodal Input & Multi-`@mention` Teams
- **Voice Notes:** Hold the mic button in Telegram—Autobots transcribes via local `whisper-cli` (if configured) or passes `audio/ogg` directly to Gemini.
- **Photos & PDFs:** Send screenshots or PDF contracts directly with a caption like `@hound extract payment terms and key risks`.
- **Multi-Mate Teams:** `@perceptor @wheeljack review this API design` executes both Mates in sequence with shared context.

### Approval & Routing Safety Gates
- **No Silent `@mention` Fallback:** Typo handles (e.g., `@wreackgar`) return an error with close suggestions instead of routing silently to `@optimus`.
- **Hardened MacOps:** `mac_type_in_app` blocks terminal/shell/Finder apps and requires explicit confirmation; destructive shell patterns are blocked in `curated_tools.py`.
- Mutating or privileged actions (`shell_exec`, outside-sandbox `file_write`, `gws_gmail` / `ms_mail` send, `gws_calendar` / `ms_calendar` create event, `mac_type_in_app`, final browser application submits, or `requires_approval` custom tools) pause until you click **Approve / Deny** in Telegram, the Desktop Cockpit banner, or reply `approve` / `deny` in Telegram.

---

## 10. macOS Native Bridge, Signing & Troubleshooting

- **Persistent Code Signature (Optional Local Keychain):** macOS TCC permissions (Accessibility / Screen Recording) break if each rebuild uses an ad-hoc signature. Sign with a persistent local code-signing identity (`AUTOBOTS_SIGN_IDENTITY` / `AUTOBOTS_CODESIGN_KEYCHAIN` in `macos_app/build_dmg.sh`) so permissions persist across rebuilds.
- **macOS Permission Naming:** Depending on macOS version, grant **Autobots** permission in **System Settings → Privacy & Security → Accessibility** (labeled **Device Control and Data Access** on newer macOS releases) and **Screen & System Audio Recording**.
- **Diagnostics:** Run `uv run --python 3.11 autobots doctor` in Terminal or inspect `/api/health` and `/api/system/service`.
- **Decoupled Runtime Sync:** Run `./scripts/sync_runtime.sh` to update Python/frontend files in `~/.autobots/runtime/` without modifying the signed `/Applications/Autobots.app` bundle.

---

*Autobots — Created & Maintained by **Dr. Timothy Tok ([@drtim83](https://github.com/drtim83))** under the MIT License.*
