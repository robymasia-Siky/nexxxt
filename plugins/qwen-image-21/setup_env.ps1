$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$VenvDir = Join-Path $RootDir ".venv-image"
$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
$ComfyDir = Join-Path $RootDir "ComfyUI"

if (-not (Test-Path $VenvPy)) {
    Write-Host "[1/4] Creazione ambiente isolato Python 3.12 in $VenvDir ..." -ForegroundColor Cyan
    uv venv $VenvDir --python 3.12
} else {
    Write-Host "[1/4] Ambiente .venv-image già presente." -ForegroundColor Green
}

Write-Host "[2/4] Installazione PyTorch CUDA 12.8 + Diffusers + Transformers + Accelerate + Pillow ..." -ForegroundColor Cyan
uv pip install --python $VenvPy torch torchvision --index-url https://download.pytorch.org/whl/cu128
uv pip install --python $VenvPy "transformers>=5.17" accelerate pillow "git+https://github.com/huggingface/diffusers"

if (-not (Test-Path (Join-Path $ComfyDir "main.py"))) {
    Write-Host "[3/4] Download di ComfyUI in $ComfyDir ..." -ForegroundColor Cyan
    git clone https://github.com/comfyanonymous/ComfyUI.git $ComfyDir
} else {
    Write-Host "[3/4] ComfyUI già presente." -ForegroundColor Green
}

Write-Host "[4/4] Installazione dipendenze ComfyUI + ComfyUI-GGUF ..." -ForegroundColor Cyan
$ComfyReq = Join-Path $ComfyDir "requirements.txt"
if (Test-Path $ComfyReq) {
    uv pip install --python $VenvPy -r $ComfyReq
}

$GgufNode = Join-Path $ComfyDir "custom_nodes\ComfyUI-GGUF"
if (-not (Test-Path $GgufNode)) {
    git clone https://github.com/city96/ComfyUI-GGUF.git $GgufNode
    $GgufReq = Join-Path $GgufNode "requirements.txt"
    if (Test-Path $GgufReq) {
        uv pip install --python $VenvPy -r $GgufReq
    }
}

$VhsNode = Join-Path $ComfyDir "custom_nodes\ComfyUI-VideoHelperSuite"
if (-not (Test-Path $VhsNode)) {
    git clone https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git $VhsNode
    $VhsReq = Join-Path $VhsNode "requirements.txt"
    if (Test-Path $VhsReq) {
        uv pip install --python $VenvPy -r $VhsReq
    }
}

Write-Host "Setup ambiente immagini completato con successo!" -ForegroundColor Green
