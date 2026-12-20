#!/usr/bin/env bash
# Sync this repo into a remote ComfyUI's custom_nodes and (optionally) restart it.
# Usage: ./deploy.sh <host> [--restart]   (COMFYUI_CUSTOM_NODES overrides the remote custom_nodes path)
set -euo pipefail
HOST="${1:?usage: ./deploy.sh <ssh-host> [--restart]}"
DEST="${COMFYUI_CUSTOM_NODES:-~/ComfyUI/custom_nodes}/ComfyUI-For-Dummies"
cd "$(dirname "$0")"
rsync -az --delete --exclude .git --exclude __pycache__ --exclude tests ./ "$HOST:$DEST/"
if [[ "${2:-}" == "--restart" ]]; then
  ssh "$HOST" "bash -c 'systemctl --user restart comfyui.service'"
  echo "restarted comfyui on $HOST"
fi
