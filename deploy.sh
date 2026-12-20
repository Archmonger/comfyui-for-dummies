#!/usr/bin/env bash
# Sync this repo into a remote ComfyUI's custom_nodes and (optionally) restart it.
# Usage: ./deploy.sh [host] [--restart]
set -euo pipefail
HOST="${1:-specter-strix-halo}"
DEST='~/Repositories/ComfyUI/custom_nodes/ComfyUI-For-Dummies'
cd "$(dirname "$0")"
rsync -az --delete --exclude .git --exclude __pycache__ --exclude tests ./ "$HOST:$DEST/"
if [[ "${2:-}" == "--restart" ]]; then
  ssh "$HOST" "bash -c 'systemctl --user restart comfyui.service'"
  echo "restarted comfyui on $HOST"
fi
