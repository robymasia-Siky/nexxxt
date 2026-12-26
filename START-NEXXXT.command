#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
  echo "[NEXXXT] Installazione automatica di uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

echo "[NEXXXT] Sincronizzazione dipendenze..."
uv sync

echo "[NEXXXT] Avvio interfaccia web su http://127.0.0.1:8765 ..."
(sleep 2 && open "http://127.0.0.1:8765") &
uv run qwen4-app
