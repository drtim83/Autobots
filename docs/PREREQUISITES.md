# Autobots — Prerequisites & Apple Silicon Sizing Guide

*By Dr. Timothy Tok ([@drtim83](https://github.com/drtim83))*

---

## 1. Software Prerequisites

Autobots includes a built-in **Setup & Prerequisites** page (`autobots doctor` in CLI) that automatically inspects your Mac and guides you through installing or configuring each component:

| Component | Required? | Purpose | How to Install / Configure |
| :--- | :--- | :--- | :--- |
| **macOS 13+** (Apple Silicon recommended) | Yes | Native `.app` & Metal GPU acceleration | Built into macOS |
| **Homebrew** | Recommended | Installs `llama.cpp` cleanly | `/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"` |
| **Python 3.11+ & `uv`** | Yes (CLI/Dev) | Runs `autobots-core` FastAPI backend | `brew install uv` |
| **`llama.cpp` (`llama-server`)** | For Local LLM | Serves `.gguf` models locally on Metal GPU | One-click inside Setup Wizard or `brew install llama.cpp` |
| **Local `.gguf` Model** | For Local LLM | Offline, $0 inference & heartbeats | 1-click download in Setup Wizard (saved to `~/.autobots/models/`) |
| **Google Gemini API Key** | For Cloud / Heavy Tasks | Reasoning, coding, long context, Telegram photos/voice | Get key from Google AI Studio (`aistudio.google.com`) and save in Setup |
| **Telegram Bot Token & User ID** | For Telegram Control | Command bots, launch `/swarm`, approve risky actions | Create bot with `@BotFather`; get your ID with `@userinfobot` |

> You only need **either** a local GGUF model **or** a Gemini API key to start chatting—though having both unlocks Autobots' full **Hybrid `auto` Router**.

---

## 2. Apple Silicon RAM & Model Sizing Guide (8 GB vs 16 GB+)

### 8 GB Unified Memory (e.g., Apple M1/M2 8 GB)
- **Target GGUF size:** **1.1 GB – 2.5 GB** (`Q4_K_M`, 1.5B–3B parameters)
- **Recommended Models (available in Setup Wizard):**
  - `Qwen 2.5 3B Instruct (Q4_K_M)` (~2.0 GB) — great balance of speed & tool use
  - `Qwen 2.5 1.5B Instruct (Q4_K_M)` (~1.1 GB) — ultra-fast $0 heartbeats
  - `Nomic Embed Text v1.5 (Q4_K_M)` (~84 MB) — local semantic memory vectors
- **Autobots 8 GB Safeguards:**
  - `LLMRouter` enforces `asyncio.Semaphore(1)` around local `llama-server` requests so parallel `/swarm` workers never trigger unified-memory swap storms.
  - Native Swift `Autobots.app` consumes ~50 MB RAM instead of Electron's 500 MB.

### 16 GB+ Unified Memory
- Comfortably runs `7B–8B Q4_K_M` GGUFs (`-ngl 99`, `-c 8192`) alongside background workers.

---

## 3. Verifying from Terminal
```bash
uv run --python 3.11 autobots doctor
```
All configured secrets are written strictly locally to `~/.autobots/.env` with `chmod 0600` permissions.
