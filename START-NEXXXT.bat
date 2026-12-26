@echo off
setlocal
cd /d "%~dp0"

where uv >nul 2>nul
if errorlevel 1 (
    echo [NEXXXT] Installazione automatica di uv...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)

echo [NEXXXT] Sincronizzazione dipendenze...
uv sync

echo [NEXXXT] Avvio interfaccia web su http://127.0.0.1:8765 ...
start "" "http://127.0.0.1:8765"
uv run qwen4-app
pause
