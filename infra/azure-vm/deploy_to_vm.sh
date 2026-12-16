#!/usr/bin/env bash
set -euo pipefail

# Sync Autobots application code, user config, OAuth credentials, bot profiles,
# and SQLite state from the local Mac to an Ubuntu Azure VM provisioned by Terraform.
#
# Usage:
#   ./deploy_to_vm.sh <VM_PUBLIC_IP> [SSH_KEY_PATH] [VM_USER]

VM_IP="${1:?Usage: $0 <VM_PUBLIC_IP> [SSH_KEY_PATH] [VM_USER]}"
SSH_KEY="${2:-$HOME/.ssh/oci_autobots.key}"
VM_USER="${3:-azureuser}"
VM="${VM_USER}@${VM_IP}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
AUTOBOTS_HOME="${AUTOBOTS_HOME:-$HOME/.autobots}"

if [ ! -f "$REPO_ROOT/frontend/dist/index.html" ]; then
  echo "Building frontend/dist first..."
  (cd "$REPO_ROOT/frontend" && npm install && npm run build)
fi

if [ ! -s "$AUTOBOTS_HOME/mac_bridge.token" ]; then
  umask 077
  /usr/bin/openssl rand -hex 24 > "$AUTOBOTS_HOME/mac_bridge.token"
fi
chmod 600 "$AUTOBOTS_HOME/mac_bridge.token"

TMP_DB="$(mktemp /tmp/autobots_sync.XXXXXX.db)"
trap 'rm -f "$TMP_DB"' EXIT

if [ -f "$AUTOBOTS_HOME/autobots.db" ]; then
  python3 -B - <<PY
import sqlite3
src = sqlite3.connect("$AUTOBOTS_HOME/autobots.db")
dst = sqlite3.connect("$TMP_DB")
with dst:
    src.backup(dst)
dst.close()
src.close()
PY
fi

echo "1. Syncing Autobots source & frontend/dist to $VM..."
ssh -i "$SSH_KEY" -o StrictHostKeyChecking=accept-new "$VM" \
  "mkdir -p /home/${VM_USER}/autobots-app/frontend /home/${VM_USER}/.autobots"

rsync -avz --delete \
  --exclude '__pycache__' \
  --exclude '.venv' \
  --exclude '.git' \
  --exclude 'node_modules' \
  -e "ssh -i $SSH_KEY" \
  "$REPO_ROOT/pyproject.toml" \
  "$REPO_ROOT/README.md" \
  "$REPO_ROOT/backend" \
  "$REPO_ROOT/docs" \
  "$VM:/home/${VM_USER}/autobots-app/"

rsync -avz --delete \
  -e "ssh -i $SSH_KEY" \
  "$REPO_ROOT/frontend/dist/" \
  "$VM:/home/${VM_USER}/autobots-app/frontend/dist/"

echo "2. Syncing ~/.autobots config, secrets, OAuth tokens, and bots..."
SYNC_ITEMS=()
for item in .env config.json google_client_secret.json google_token.json ms_client_config.json ms_tokens.json mac_bridge.token bots custom library; do
  if [ -e "$AUTOBOTS_HOME/$item" ]; then
    SYNC_ITEMS+=("$AUTOBOTS_HOME/$item")
  fi
done

if [ "${#SYNC_ITEMS[@]}" -gt 0 ]; then
  rsync -avz \
    --exclude '__pycache__' \
    -e "ssh -i $SSH_KEY" \
    "${SYNC_ITEMS[@]}" \
    "$VM:/home/${VM_USER}/.autobots/"
fi

if [ -s "$TMP_DB" ]; then
  rsync -avz -e "ssh -i $SSH_KEY" "$TMP_DB" "$VM:/home/${VM_USER}/.autobots/autobots.db"
fi

echo "3. Installing Python 3.11 runtime, adapting VM paths, and starting systemd service..."
ssh -i "$SSH_KEY" "$VM" bash -s "$VM_USER" <<'REMOTE'
set -euo pipefail
VM_USER="$1"
HOME_DIR="/home/${VM_USER}"
AUTOBOTS_DIR="${HOME_DIR}/.autobots"

if [ ! -x "${HOME_DIR}/.local/bin/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

"${HOME_DIR}/.local/bin/uv" venv --python 3.11 "${AUTOBOTS_DIR}/.venv"
"${HOME_DIR}/.local/bin/uv" pip install --python "${AUTOBOTS_DIR}/.venv/bin/python" -r "${HOME_DIR}/autobots-app/pyproject.toml"

for f in .env google_client_secret.json google_token.json ms_client_config.json ms_tokens.json mac_bridge.token; do
  [ -f "${AUTOBOTS_DIR}/$f" ] && chmod 600 "${AUTOBOTS_DIR}/$f"
done

"${AUTOBOTS_DIR}/.venv/bin/python" -B - <<PY
import json
from pathlib import Path

home = Path("${AUTOBOTS_DIR}")
app_dir = Path("${HOME_DIR}/autobots-app")
cfg_path = home / "config.json"
if cfg_path.is_file():
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["allowed_workspace_roots"] = [str(home), str(app_dir)]
    cfg["default_local_model"] = ""
    cfg["default_gemini_flash"] = "gemini-3.5-flash-lite"
    cfg["default_gemini_pro"] = "gemini-3.5-flash-lite"
    cfg["keep_mac_awake"] = False
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

for p in sorted((home / "bots").glob("*/bot.json")):
    d = json.loads(p.read_text(encoding="utf-8"))
    d["model_policy"] = "gemini"
    d["sandbox_dir"] = str(p.parent / "workspace")
    p.write_text(json.dumps(d, indent=2), encoding="utf-8")
PY

sudo systemctl daemon-reload
sudo systemctl enable --now autobots
sudo systemctl restart autobots
sleep 3
systemctl is-active autobots
curl -s http://127.0.0.1:8787/api/health
echo ""
REMOTE
