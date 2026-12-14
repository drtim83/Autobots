# Autobots — User Guide

*Designed & Created by Dr. Timothy Tok ([@drtim83](https://github.com/drtim83))*

---

## 1. Installing & Launching on macOS

1. Double-click **`Autobots.dmg`** and drag **`Autobots.app`** to **`Applications`**.
2. Open **Autobots** from `/Applications`. (If macOS Gatekeeper warns on an ad-hoc build, right-click `Autobots.app` → **Open**.)
3. Autobots appears in your **macOS Menu Bar** and opens the **Bot Studio** window (`http://127.0.0.1:8787`).

---

## 2. First-Run Setup Wizard

Open **Setup & Prerequisites** in the sidebar:
1. Check system status (Homebrew, `uv`, `llama-server`, local GGUFs).
2. Click **Install llama.cpp via Homebrew** if missing, and download `Qwen 2.5 3B Instruct (Q4_K_M)` (~2.0 GB).
3. Paste your **GEMINI_API_KEY** and click **Save & Test Gemini Connection**.
4. Paste your **TELEGRAM_BOT_TOKEN** (from `@BotFather`) and your numeric **Telegram User ID** (from `@userinfobot`), then click **Save, Connect & Test Telegram Bot**.

---

## 3. Managing Your Bot Fleet

Go to **Bot Fleet** to view your 4 starter Autobots (`@optimus`, `@wheeljack`, `@perceptor`, `@bumblebee`) or click **Create Bot**:
- **Routing Policies:**
  - `auto`: Local `llama-server` handles heartbeats & light queries; heavy multi-tool, long-context (>6,000 chars), or image/voice messages route to Gemini.
  - `local`: 100% offline local `llama.cpp` ($0 cost).
  - `gemini`: Google Gemini Flash or Pro.
  - `fallback`: Prefers local, automatically fails over to Gemini if `llama-server` is stopped.
- **Markdown Workspace Editor:** Edit `SOUL.md`, `IDENTITY.md`, `USER.md`, `HEARTBEAT.md`, and `TOOLS.md` directly in the UI.
- **Tools & Skills:** Click pills to toggle curated or custom tools/skills per bot.

---

## 4. Using Telegram & Approvals

Once connected, message your bot on Telegram:
- Talk normally to your active bot, or start with `@wheeljack check my repo` to target a specific bot.
- Use `/use <bot_id>` to switch active bots, `/model local|flash|pro|auto` to switch models live, or `/newbot Scout | Fast Summarizer` to create one on the go.
- **Human-in-the-Loop Safety:** Whenever a bot attempts a sensitive shell command (`shell_exec`), file write outside its workspace, or custom `requires_approval` tool, Autobots pauses and sends **Approve / Deny** buttons to **both Telegram and the Live Console UI**.

---

## 5. Multi-Agent Missions (`/swarm`)

From Telegram (`/swarm Research ASEAN AI governance and write an executive summary`) or the **Swarm (/swarm)** tab:
1. **Coordinator** (`@optimus`) decomposes the goal into specialist tasks.
2. **Workers** (`@wheeljack`, `@perceptor`, `@bumblebee`) run tasks and post findings onto the shared **Swarm Board**.
3. **Coordinator** synthesizes all findings into a single final answer delivered back to Telegram and saved in the Swarm Command Center.
