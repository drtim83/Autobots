# Autobots Security Posture Assessment & `@red_tamer` Day-1 Report

> **Author:** `@red_tamer` (Defensive Security Auditor & Guardrail Validator)  
> **Owner:** Dr. Timothy Tok (`@drtim83`)  
> **Date:** 2026-12-23  
> **Scope:** Autobots v1.1.0 Backend, Telegram Gateway, Custom Studio, Dual-Brain LLM Loop, MCP Server, and Azure VM Terraform IaC  
> **Status:** Day-1 Assessment Complete · Critical/High/Medium Code Hardening Applied

---

## 1. Executive Summary & Alignment with Dr. Tok's Vision

Autobots is designed as a lean, local-first, privacy-respecting multi-agent cockpit with strong foundational design choices: loopback binding (`127.0.0.1`), `chmod 0600` secret storage, no third-party remote skill downloads, AST inspection of custom Python tools, and human-in-the-loop Telegram/Web approvals for high-impact tools.

This Day-1 security posture assessment audited the full repository (`backend/autobots/`, `scripts/`, `infra/azure-vm/`) and implemented targeted, non-breaking hardening patches for all code-level **Critical**, **High**, and key **Medium** findings, alongside introducing the least-privilege `@red_tamer` persona, `security-posture-audit` curated skill, and read-only `security_posture_scan` tool.

---

## 2. Primary Attack Surface Map

| # | Attack Surface | Key Files | Trust Boundary | Primary Threats |
| :- | :--- | :--- | :--- | :--- |
| 1 | **FastAPI REST + WebSocket API** | `backend/autobots/server.py`, `ws_hub.py` | Loopback HTTP/WS (`127.0.0.1:8787`) | Path traversal, DNS rebinding, CSWSH, OAuth reflected XSS, unauthenticated local callers |
| 2 | **Telegram Gateway** | `backend/autobots/telegram_gateway.py` | Telegram Bot API long-polling | First-time pairing takeover, ambiguous plain-text approvals, unauthorized user IDs |
| 3 | **Tool Execution Engine & Sandbox** | `backend/autobots/library/curated_tools.py` | Bot sandbox & `allowed_workspace_roots` | SSRF, credential file read/write, shell metacharacter bypass, env secret leakage, unapproved cron persistence |
| 4 | **Custom Studio (Tools & Skills)** | `backend/autobots/custom_studio.py` | User-supplied Python `.py` / `SKILL.md` | Dynamic code execution (`eval`/`exec`/`__import__`), AST bypass, spoofed `risk_level="safe"` |
| 5 | **Dual-Brain LLM & Agent Loop** | `backend/autobots/agent_loop.py`, `llm_router.py` | Untrusted web/email/PDF/KB content → LLM | Indirect prompt injection, attachment-marker arbitrary file exfiltration |
| 6 | **Self-Upgrade Watchdog** | `backend/autobots/self_upgrade.py` | Repo code roots & Linux `systemd` | Unauthorized code edits, `sudoers` over-privilege, rollback integrity |
| 7 | **Native Mac / Browser Bridges** | `curated_tools.py`, `server.py` (`:8788` / `:8789`) | Reverse SSH tunnel + `X-Autobots-Token` | Token exposure, offline/timeout fallback, AppleScript/GUI typing abuse |
| 8 | **Local MCP Server** | `scripts/autobots_mcp.py` | Antigravity stdio JSON-RPC + SSH to VM | Sensitive local file read, SSH host-key TOFU, unauthenticated VM tunnel calls |
| 9 | **Azure VM Infrastructure (IaC)** | `infra/azure-vm/main.tf` | Cloud public IP & NSG port 22 | Overly wide `allowed_ssh_cidr`, plaintext secrets on VM disk |

---

## 3. Cross-Functional Support Mapping

Per Dr. Tok's fleet mapping decision, the `@red_tamer` specification roles map to existing Autobots personas:

| Spec Role | Mapped Autobot | Responsibility | Tooling / Privilege |
| :--- | :--- | :--- | :--- |
| **`@red_tamer`** | `@red_tamer` | Defensive security audits, guardrail validation, root-cause analysis, prioritized fix list | Read-only (`security_posture_scan`, `file_read`, `file_search`, `memory_*`, `delegate_agent`, `swarm_post`, `knowledge_search`) |
| **Perceptor** | `@perceptor` | Security research, OWASP/CWE mapping, authoritative URL documentation | Web research, PDF triage, KB & memory synthesis |
| **Bumblebee** | `@bumblebee` | Fast local validation, quick health/permission checks ($0 local LLM) | Local `llama.cpp`, `file_read`, `cron_manage`, heartbeats |
| **Riot** | `@optimus` | Cross-functional coordination, triage, threat response, `/swarm` command | Chief Coordinator & Swarm Commander |
| **Striker (Code)** | `@wheeljack` | Tactical code patches, tests, and safe rollback-backed deployments | `self_upgrade`, `file_edit`, `file_write`, `shell_exec` |
| **Striker (MacOps)** | `@ironhide` | macOS endpoint operations, bridge hygiene, and permission checks | Native Mac bridge tooling |

---

## 4. Detailed Findings, Root Causes & Remediation Status

### Critical Findings

#### C-1: SPA Static File Path Traversal (`backend/autobots/server.py`)
- **Root Cause:** `serve_spa(full_path)` joined `dist_dir / full_path` without resolving canonical paths or verifying containment inside `dist_dir`.
- **Impact:** Crafted URLs containing `..` segments could potentially read arbitrary files readable by the Autobots process outside `frontend/dist/`.
- **Reference:** [CWE-22: Improper Limitation of a Pathname to a Restricted Directory](https://cwe.mitre.org/data/definitions/22.html) · [OWASP Path Traversal](https://owasp.org/www-community/attacks/Path_Traversal)
- **Status:** **Fixed** — Rejects any `..` path segment and verifies `(dist_root / full_path).resolve()` remains strictly within `dist_root`. Returns HTTP `403`.
- **Trade-off:** None for legitimate SPA assets.

#### C-2: Attachment Marker Arbitrary File Exfiltration (`backend/autobots/agent_loop.py`)
- **Root Cause:** `extract_attachments()` parsed `[AUTOBOTS_IMAGE:<path>]` and `[AUTOBOTS_FILE:<path>]` markers from **both** any tool output and final LLM-generated text without verifying tool origin, allowed workspace roots, or sensitive credential paths.
- **Impact:** An indirect prompt injection (via web page, email, or PDF) could instruct the model to emit `[AUTOBOTS_FILE:~/.autobots/.env]`, causing Telegram to attach sensitive local files.
- **Reference:** [OWASP LLM01: Prompt Injection](https://genai.owasp.org/llmrisk/llm01-prompt-injection/) · [OWASP LLM06: Excessive Agency](https://genai.owasp.org/llmrisk/llm06-excessive-agency/)
- **Status:** **Fixed** — Only trusted tools (`mac_screenshot`, `mac_send_file`) may produce attachments; `extract_attachments()` resolves canonical paths, blocks sensitive files (`is_sensitive_path`), and enforces `allowed_roots`. Markers emitted inside LLM final text are stripped without attaching files.
- **Trade-off:** Bots can no longer trigger arbitrary file attachments purely by echoing a marker string; they must call `mac_send_file` or `mac_screenshot`.

#### C-3: `web_fetch` Server-Side Request Forgery (`backend/autobots/library/curated_tools.py`)
- **Root Cause:** `web_fetch` only checked that the URL started with `http://` or `https://` and followed redirects blindly (`follow_redirects=True`).
- **Impact:** Untrusted prompts could probe `http://127.0.0.1:8787/api/settings`, local bridges (`:8788`/`:8789`), private RFC1918 networks, or cloud metadata (`http://169.254.169.254/`).
- **Reference:** [CWE-918: Server-Side Request Forgery (SSRF)](https://cwe.mitre.org/data/definitions/918.html) · [OWASP SSRF Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)
- **Status:** **Fixed** — Added `_validate_public_http_url()` blocking `localhost`, `.local`, `.internal`, `metadata.google.internal`, and all loopback/private/link-local/reserved/multicast/unspecified IPs (literal and DNS-resolved). Disabled automatic redirects and re-validated every redirect `Location` target (up to 5 hops).
- **Trade-off:** Bots cannot use `web_fetch` to hit intranet/localhost services (intentional defensive boundary; use dedicated local tools/APIs instead).

---

### High Findings

#### H-1: Sensitive Credential & Token File Access via File Tools (`backend/autobots/library/curated_tools.py`)
- **Root Cause:** Default `allowed_workspace_roots` includes `~/.autobots`, allowing `file_read`, `file_write`, `file_edit`, and `file_search` to reach `.env`, `mac_bridge.token`, `google_token.json`, `ms_tokens.json`, `relay.json`, and `autobots.db`.
- **Impact:** Accidental or injected tool calls could read or tamper with API keys, OAuth refresh tokens, or SQLite state.
- **Reference:** [CWE-522: Insufficiently Protected Credentials](https://cwe.mitre.org/data/definitions/522.html) · [OWASP Secrets Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)
- **Status:** **Fixed** — Added `is_sensitive_path()` enforced inside `_resolve_safe_path()` and filtered from `file_search`. Blocks exact credential filenames, `.ssh`/`.aws`/`.oci`/`.gnupg` segments, and DB/token/secret/credential/key files inside `AUTOBOTS_HOME`.
- **Trade-off:** Bots cannot directly inspect `.env` or token JSONs via file tools; use `security_posture_scan(scope='permissions')` for metadata-only checks.

#### H-2: `shell_exec` Readonly Auto-Approval Bypass & Env Secret Leakage (`backend/autobots/library/curated_tools.py`)
- **Root Cause:** `is_readonly` did not block background `&`, process substitution (`<(` / `>(`), or references to credential files, and prefix checks lacked word-boundary enforcement for commands like `ls`. Subprocesses inherited the full `os.environ`, including API keys/tokens.
- **Impact:** Commands like `ls & ...` or `cat ~/.autobots/.env` could bypass approval gates; approved commands received secret env vars unnecessarily.
- **Reference:** [CWE-78: OS Command Injection](https://cwe.mitre.org/data/definitions/78.html) · [CWE-526: Exposure of Sensitive Information Through Environmental Variables](https://cwe.mitre.org/data/definitions/526.html)
- **Status:** **Fixed** — Added `curl`/`wget` and `base64 -d` pipe-to-shell blocks to `DANGEROUS_SHELL_PATTERNS`, tightened readonly prefix word-boundary matching, blocked `&`/`<(`/`>(`/null bytes and sensitive filenames from readonly auto-approval, and scrubbed `*_KEY`/`*_TOKEN`/`*_SECRET`/`*_PASSWORD` from subprocess `env`.
- **Trade-off:** Legitimate shell commands containing `&`, pipes, or mentioning `.env` now require explicit human approval.

#### H-3: Reflected XSS in Google & Microsoft OAuth Callbacks (`backend/autobots/server.py`)
- **Root Cause:** Query parameters (`error`, `error_description`), returned `email`/`account`, and exception strings were interpolated directly into `HTMLResponse`.
- **Impact:** Crafted callback URLs could execute JavaScript inside the local Autobots origin (`127.0.0.1:8787`), which has full access to local unauthenticated API endpoints.
- **Reference:** [CWE-79: Cross-site Scripting (XSS)](https://cwe.mitre.org/data/definitions/79.html) · [OWASP XSS Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Cross_Site_Scripting_Prevention_Cheat_Sheet.html)
- **Status:** **Fixed** — All interpolated dynamic values in both OAuth callback handlers are escaped with `html.escape()`.
- **Trade-off:** None.

#### H-4: WebSocket Cross-Site WebSocket Hijacking (CSWSH) (`backend/autobots/server.py`)
- **Root Cause:** `/ws` accepted connections from any browser `Origin`.
- **Impact:** Any visited malicious webpage could subscribe to live Autobots WebSocket events (chat messages, tool calls, approvals).
- **Reference:** [CWE-1385: Missing Origin Validation in WebSockets](https://cwe.mitre.org/data/definitions/1385.html)
- **Status:** **Fixed** — Validates browser `Origin` header against loopback UI origins (`127.0.0.1`/`localhost` on `:8787`/`:5173` and configured host/port); rejects disallowed origins with WS close code `1008`.
- **Trade-off:** Custom remote browser origins must be accessed via SSH tunnel/localhost or explicitly added to the allowlist.

#### H-5: Advisory-Only Custom Tool AST Checks & Risk-Level Spoofing (`backend/autobots/custom_studio.py`, `curated_tools.py`)
- **Root Cause:** `inspect_python_tool_ast()` only appended warnings for `eval`/`exec` without blocking import or dry-run execution; `load_custom_tools()` trusted `TOOL_SPEC["risk_level"] = "safe"` even when the script imported `subprocess`, `os`, or `httpx`.
- **Impact:** Malicious or flawed custom tools could run arbitrary dynamic code or execute sensitive modules without approval.
- **Reference:** [CWE-94: Improper Control of Generation of Code](https://cwe.mitre.org/data/definitions/94.html)
- **Status:** **Fixed** — Expanded `SENSITIVE_AST_MODULES`, added hard blocks for `eval`/`exec`/`compile`/`__import__`, `ctypes`/`pty`, and dunder escapes (`__subclasses__`, `__globals__`, `__builtins__`, `__code__`, `__closure__`) enforced in `confirm_import_tool()`, `dry_run_tool()`, and `load_custom_tools()`. Custom tools importing sensitive modules are forced to `risk_level = "requires_approval"` at load time.
- **Trade-off:** Existing legitimate custom tools using `os`/`subprocess`/`httpx` continue to work, but now require approval if they didn't already.

---

### Medium Findings

#### M-1: Telegram First-Time Pairing Code Disclosure & Bare `yes`/`no` Approval (`backend/autobots/telegram_gateway.py`)
- **Root Cause:** When `telegram_allowed_user_ids` was empty, `_guard()` sent the generated pairing code straight back to the unauthenticated Telegram caller. Separately, bare `"yes"`, `"no"`, or `"allow"` messages could resolve a pending approval without replying to the approval card.
- **Impact:** First stranger to message an unconfigured bot could pair themselves as owner; casual chat replies could accidentally approve/deny a pending risky tool.
- **Reference:** [CWE-287: Improper Authentication](https://cwe.mitre.org/data/definitions/287.html)
- **Status:** **Fixed** — Pairing code is persisted to config and printed locally to server logs (never echoed to the unauthenticated Telegram sender). Bare `"yes"`/`"no"`/`"allow"` now only resolve when sent as a direct reply matching an `apr_*` message ID; explicit `approve`/`approved`/`deny`/`denied`/`reject` remain supported for a single pending request.
- **Trade-off:** First-time Telegram setup requires reading the code from Autobots Settings or server logs (or adding your numeric user ID directly).

#### M-2: Unapproved Persistent Cron Job Creation (`backend/autobots/library/curated_tools.py`)
- **Root Cause:** `cron_manage(action='add')` inserted recurring prompts into `cron_jobs` without validation or approval.
- **Impact:** Prompt injection could install persistent recurring tasks.
- **Reference:** [OWASP LLM06: Excessive Agency](https://genai.owasp.org/llmrisk/llm06-excessive-agency/)
- **Status:** **Fixed** — Validates 5-field cron expression and requires explicit approval before inserting; `cron_manage(action='list')` remains read-only.
- **Trade-off:** Minor friction when asking a bot to add a new recurring job.

#### M-3: Local REST API Host Header / DNS Rebinding (`backend/autobots/server.py`)
- **Root Cause:** FastAPI endpoints on `127.0.0.1:8787` lacked `Host` header validation and optional API token authentication.
- **Impact:** DNS-rebinding attacks from a malicious webpage could invoke local API endpoints.
- **Reference:** [CWE-352: Cross-Site Request Forgery](https://cwe.mitre.org/data/definitions/352.html) · [OWASP REST Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html)
- **Status:** **Partially Fixed** — Added `validate_host_header` middleware rejecting non-loopback `Host` headers with HTTP `403` when bound to loopback. **Recommended Phase 2:** Add optional local session/Bearer token auth for multi-user or proxied deployments (trade-off: adds auth header wiring for `Autobots.app`, React SPA, and MCP scripts).

#### M-4: Indirect Prompt Injection Trust Boundary (`backend/autobots/agent_loop.py`)
- **Root Cause:** System prompt lacked an explicit instruction boundary separating untrusted external content (web, email, PDFs, KB) from owner commands.
- **Reference:** [OWASP LLM01: Prompt Injection](https://genai.owasp.org/llmrisk/llm01-prompt-injection/)
- **Status:** **Fixed (Defense-in-Depth)** — Added `## Security & Trust Boundary` directive to `_build_system_prompt()` and paired it with hard tool-layer gates (C-2, C-3, H-1, H-2, M-2). Note: prompt framing alone is never a security boundary; deterministic tool checks remain the primary control.

#### M-5: Approval Double-Resolution Race (`backend/autobots/approvals.py`)
- **Root Cause:** `resolve()` updated rows unconditionally without checking `status = 'pending'`.
- **Reference:** [CWE-362: Race Condition](https://cwe.mitre.org/data/definitions/362.html)
- **Status:** **Fixed** — Returns existing row immediately if not pending and guards SQL `UPDATE` with `AND status = 'pending'`.

#### M-6: MCP Local File Access Check & SSH Host-Key TOFU (`scripts/autobots_mcp.py`)
- **Root Cause:** `_extract_local_file()` only matched filename tokens, not parent directories like `.ssh` or specific `AUTOBOTS_HOME` state files. Also note: SSH defaulted to `StrictHostKeyChecking=accept-new` (TOFU).
- **Status:** **Fixed (File Check + Configurable Strict SSH)** — Blocks `.ssh`/`.aws`/`.oci`/`.gnupg` path segments and sensitive files in `AUTOBOTS_HOME`. Added `AUTOBOTS_SSH_STRICT_HOST_KEY` env var (`yes` | `accept-new` | `ask`, default `accept-new`) so operators can enforce pinned `StrictHostKeyChecking=yes` once the VM key is in `~/.ssh/known_hosts`.

---

### Low & Infrastructure Recommendations (Phase 2 Backlog)

| ID | Area | Observation | Recommended Action | Trade-off |
| :--- | :--- | :--- | :--- | :--- |
| L-1 | OAuth Scopes & Storage | `google_workspace.py` & `microsoft_workspace.py` request broad read/write scopes and store tokens in `0600` JSON files | Consider least-privilege split (read-only vs compose/send) and optional macOS Keychain storage on desktop | Keychain prompts on unsigned rebuilds; JSON works seamlessly on Linux VMs |
| L-2 | Azure VM NSG (`infra/azure-vm/main.tf`) | Security rule permits TCP 22 from `var.allowed_ssh_cidr` | Ensure `terraform.tfvars` pins a `/32` IP or VPN range (never `0.0.0.0/0`), plus fail2ban/unattended-upgrades | Home ISP IP changes require updating NSG rule |
| L-3 | `self_upgrade.py` Sudoers | Uses `sudo -n systemctl restart autobots` and `sudo -n systemd-run` | Scope `/etc/sudoers.d/` strictly to those exact commands and validate script paths | Requires exact unit naming |
| L-4 | Custom Studio HTTP Tool | `generate_tool_code(template_kind="http")` generated unrestricted `httpx.Client` code | **Fixed** — Generated HTTP tools now embed `_validate_public_http_url()` and manual redirect validation (`follow_redirects=False`, max 5 hops) | Blocks internal LAN webhooks unless allowlisted |
| L-5 | Multi-Tenant / Reverse Proxy | REST/WS API trusts loopback callers | **Fixed (Opt-in)** — Added `AUTOBOTS_API_TOKEN` enforcement (`X-Autobots-Token` / `Authorization: Bearer` on `/api/*` except health/OAuth callbacks; `?token=`/header on `/ws`) using `hmac.compare_digest` | Requires setting token in SPA & MCP clients when enabled |

---

## 5. Deliverables Checklist

### Immediate (Day 1)
- [x] Security posture assessment complete (`docs/SECURITY_POSTURE_ASSESSMENT.md`)
- [x] Primary attack surface identified (9 surfaces mapped)
- [x] Cross-functional support mapped (`@red_tamer`, `@optimus`, `@perceptor`, `@bumblebee`, `@wheeljack`, `@ironhide`)
- [x] `@red_tamer` least-privilege persona, `security-posture-audit` skill, and `security_posture_scan` tool implemented
- [x] Critical, High, and key Medium code-level hardening patches applied

### Short-term (Day 7)
- [ ] Run automated defensive guardrail test suite (`tests/test_security_posture.py`) in CI/pre-release
- [ ] Schedule periodic `@red_tamer` / `@bumblebee` posture checks via cron (`security_posture_scan`)
- [ ] Complete Phase 2 review of `L-1`–`L-5` (OAuth scope minimization, SSH known_hosts pinning, `sudoers` audit)
- [ ] Execute dry-run prompt-injection regression scenarios against local Qwen3-4B & Gemini in isolated sandbox

### Long-term (Day 30)
- [ ] Optional `AUTOBOTS_API_TOKEN` enforcement if ever accessed beyond loopback/SSH tunnel
- [ ] Automated supply-chain dependency scanning (`pip-audit` / `npm audit`) integrated into release workflow
- [ ] Full `@red_tamer` continuous validation playbook operational across Mac + Cloud VM deployments
