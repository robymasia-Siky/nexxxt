#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
VENV_DIR="$ROOT_DIR/.venv-image"
VENV_PY="$VENV_DIR/bin/python"
COMFY_DIR="$ROOT_DIR/ComfyUI"

if [ ! -f "$VENV_PY" ]; then
  echo "[1/4] Creazione ambiente isolato Python 3.12 in $VENV_DIR ..."
  uv venv "$VENV_DIR" --python 3.12
else
  echo "[1/4] Ambiente .venv-image già presente."
fi

echo "[2/4] Installazione PyTorch + Diffusers + Transformers + Accelerate + Pillow ..."
uv pip install --python "$VENV_PY" torch torchvision
uv pip install --python "$VENV_PY" "transformers>=5.17" accelerate pillow "git+https://github.com/huggingface/diffusers"

if [ ! -f "$COMFY_DIR/main.py" ]; then
  echo "[3/4] Download di ComfyUI in $COMFY_DIR ..."
  git clone https://github.com/comfyanonymous/ComfyUI.git "$COMFY_DIR"
else
  echo "[3/4] ComfyUI già presente."
fi

echo "[4/4] Installazione dipendenze ComfyUI + ComfyUI-GGUF ..."
if [ -f "$COMFY_DIR/requirements.txt" ]; then
  uv pip install --python "$VENV_PY" -r "$COMFY_DIR/requirements.txt"
fi

GGUF_NODE="$COMFY_DIR/custom_nodes/ComfyUI-GGUF"
if [ ! -d "$GGUF_NODE" ]; then
  git clone https://github.com/city96/ComfyUI-GGUF.git "$GGUF_NODE"
  if [ -f "$GGUF_NODE/requirements.txt" ]; then
    uv pip install --python "$VENV_PY" -r "$GGUF_NODE/requirements.txt"
  fi
fi

VHS_NODE="$COMFY_DIR/custom_nodes/ComfyUI-VideoHelperSuite"
if [ ! -d "$VHS_NODE" ]; then
  git clone https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git "$VHS_NODE"
  if [ -f "$VHS_NODE/requirements.txt" ]; then
    uv pip install --python "$VENV_PY" -r "$VHS_NODE/requirements.txt"
  fi
fi

echo "Setup ambiente immagini macOS completato con successo!"
