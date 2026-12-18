# Autobots — Prerequisites & Hardware Sizing Guide

> *Created by **Dr. Timothy Tok ([@drtim83](https://github.com/drtim83))***

---

## 1. Software Prerequisites

Autobots includes a built-in **Setup & Prerequisites** page (`autobots doctor` in CLI) that inspects your environment and guides setup:

| Component | Required? | Purpose | How to Install / Configure |
| :--- | :--- | :--- | :--- |
| **macOS 13+** or **Ubuntu 22.04/24.04+** | Yes | Host OS (macOS `.app` or Linux 24/7 service) | Native OS |
| **Python 3.11+ & `uv`** | Yes (CLI / Server) | Runs `autobots` FastAPI + SQLite/FTS5 core | `curl -LsSf https://astral.sh/uv/install.sh \| sh` or `brew install uv` |
| **Node.js 18+** | For UI build | Compiles React + Vite frontend bundle | `brew install node` / `apt install nodejs` |
| **Google Gemini API Key** | Recommended (or local GGUF) | Reasoning, coding, web search, audio/image inputs | Google AI Studio (`aistudio.google.com`) → save in Setup |
| **`llama.cpp` (`llama-server`) & `.gguf` Model** | For 100% Local LLM | Offline, \$0 inference & local heartbeats | 1-click install inside Setup Wizard or `brew install llama.cpp` |
| **Telegram Bot Token & User ID** | For Telegram Control | Multi-`@mention` chat, voice notes, approvals, alerts | `@BotFather` + `@userinfobot` → save in Setup |
| **Google OAuth Client (`client_secret_*.json`)** | Optional | Gmail, Google Calendar, Drive, Docs, Sheets, Slides | Google Cloud Console (Desktop App OAuth) |
| **Azure App Registration (`client_id`)** | Optional | Microsoft Outlook & M365 Graph email/calendar | Azure Portal → App registrations (PKCE public/web) |
| **`whisper-cli` + `ffmpeg`** | Optional (macOS local) | Offline Telegram voice-note transcription (falls back to Gemini audio if absent) | `brew install whisper-cpp ffmpeg` |

> You only need **either** a Gemini API key **or** a local `.gguf` model to start—having both unlocks Autobots' Hybrid `auto` Router.

---

## 2. Apple Silicon RAM & Local Model Sizing (8 GB vs. 16 GB+)

### 8 GB Unified Memory (M1 / M2 / M3)
- **Target GGUF size:** **1.1 GB – 2.5 GB** (`Q4_K_M`, 1.5B–4B parameters)
- **Recommended Models (Setup Wizard & Local LLM Manager):**
  - `Qwen3-4B-Instruct-2507-Q4_K_M` (~2.33 GB) — crisp tool-calling & synthesis for local Swarms (`~1.05 GB` RSS active)
  - `Qwen3.5-2B-Uncensored-HauhauCS-Aggressive-Q4_K_M` (~1.18 GB) — fast lightweight fallback / low-RAM model
  - `Qwen 2.5 3B Instruct (Q4_K_M)` (~2.0 GB) — balanced alternative
  - `Nomic Embed Text v1.5 (Q4_K_M)` (~80 MB disk, **~71 MB RAM** sidecar on port `8081`) — powers hybrid semantic memory & local `kb` Knowledge Base without interfering with chat model switching on port `8080`
- **Built-in 8 GB Safeguards:**
  - `LLMRouter` enforces `asyncio.Semaphore(1)` around local `llama-server` calls so parallel `/swarm` workers never trigger unified-memory swap storms.
  - Native Swift `Autobots.app` consumes ~50 MB RAM instead of heavy Electron wrappers.

### 16 GB+ Unified Memory
- Comfortably runs `7B–8B Q4_K_M` GGUFs (`-ngl 99`, `-c 8192`) alongside background workers.

---

## 3. Lightweight Linux Cloud VM Sizing (24/7 Hosting)

Autobots runs cleanly on an entry-level **1 GiB RAM / 2 vCPU Ubuntu 24.04 VM** when paired with cloud Gemini inference (`llama-server` not needed on the VM):

- Add **2 GiB swap** (`/swapfile`) on 1 GiB instances so `uv pip install` and PDF parsing (`pypdf`) never OOM.
- Knowledge Base RAG uses **SQLite WAL + FTS5 BM25** (with optional 768-dim **Nomic Embed Text v1.5** vectors served from the MacBook sidecar over SSH `-R 8081`) with a 15 MB per-file upload cap—no Qdrant, Chroma, or PyTorch containers required.
- **Dual-Host Telemetry:** Both **Setup & Prerequisites** and **Local LLM Manager** automatically display side-by-side Cloud VM and MacBook Relay stats (merging Mac chat models ahead of VM embedding models in the selector).
- See [infra/azure-vm/README.md](../infra/azure-vm/README.md) for a complete Terraform + `systemd` reference deployment.

---

## 4. Security & Verification

```bash
uv run --python 3.11 autobots doctor
uv run --python 3.11 pytest -q
```
All configured secrets are stored locally in `~/.autobots/.env` and OAuth token files with `chmod 0600`.
