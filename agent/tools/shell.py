from __future__ import annotations

import os
import re
import subprocess
import threading
from typing import Any

from agent.config import AgentConfig

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_PROCS: set[subprocess.Popen[str]] = set()


def terminate_active_commands() -> None:
    """Immediately kill all active shell subprocess trees (called on Stop)."""
    with _ACTIVE_LOCK:
        procs = list(_ACTIVE_PROCS)
        _ACTIVE_PROCS.clear()
    for p in procs:
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(p.pid)],
                capture_output=True,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
        except Exception:
            try:
                p.kill()
            except Exception:
                pass

# Patterns that can modify/damage Windows OS and require explicit user approval even in auto mode.
SYSTEM_RISK_PATTERNS: list[tuple[str, str]] = [
    (r"\b(reg\s+(add|delete|import|copy|restore))\b", "Modifica registro di Windows"),
    (r"\b(set-itemproperty|new-itemproperty|remove-itemproperty)\b", "Modifica proprietà/registro di sistema"),
    (r"\b(hklm:|hkcu:|registry::)\b", "Accesso al registro di Windows"),
    (r"\b(set-executionpolicy|setenvironmentvariable|setx)\b", "Modifica policy o variabili d'ambiente globali"),
    (r"\b(winget\s+(install|uninstall|upgrade)|choco\s+(install|uninstall|upgrade)|msiexec|scoop\s+(install|uninstall))\b", "Installazione/disinstallazione software di sistema"),
    (r"\b(net\s+(user|localgroup|stop|start)|sc(\.exe)?\s+(create|config|delete|stop|start)|bcdedit|diskpart|format\s+[a-z]:|icacls|takeown|sfc\s+/|dism\s+/)\b", "Comando amministrativo di sistema Windows"),
    (r"\b(shutdown|restart-computer|stop-computer|logoff)\b", "Arresto o riavvio del PC"),
    (r"\b(set-content|add-content|out-file|new-item|copy-item|move-item|remove-item|rm|del|erase|rd|rmdir|mkdir)\b.*(c:\\windows|c:\\program files|c:\\programdata|\$env:windir|\$env:programfiles)", "Modifica/cancellazione dentro cartelle di sistema Windows"),
]


def needs_system_approval(command: str) -> str | None:
    """Return risk description if command could damage Windows OS, else None."""
    lowered = command.lower()
    for pattern, reason in SYSTEM_RISK_PATTERNS:
        if re.search(pattern, lowered, re.IGNORECASE):
            return reason
    return None


def check_command_allowed(command: str) -> str | None:
    """Backward-compatible helper: returns risk reason if system approval is required."""
    return needs_system_approval(command)


def run_command(config: AgentConfig, command: str, timeout: int | None = None) -> str:
    """Execute a PowerShell command in the active workspace."""
    if re.search(r"\bpython(?:\.exe)?\b", command, re.IGNORECASE) and re.search(r"\s-c\s", command):
        if "\n" in command or ";" in command or len(command) > 100:
            return (
                "ERROR: Inline 'python -c' with semicolons, newlines, or >100 chars is blocked because PowerShell "
                "quoting/JSON truncation breaks it. Use `write_file` to create a `.py` script (e.g. `_check.py`) "
                "and run `python _check.py` instead."
            )
    effective_timeout = timeout or config.command_timeout
    env = os.environ.copy()
    # Prevent Windows MSBuild from leaving zombie nodeReuse workers holding stdout open forever
    env["MSBUILDDISABLENODEREUSE"] = "1"
    proc = None
    try:
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", command],
            cwd=str(config.workspace),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        with _ACTIVE_LOCK:
            _ACTIVE_PROCS.add(proc)
        stdout, stderr = proc.communicate(timeout=effective_timeout)
    except subprocess.TimeoutExpired as exc:
        if proc is not None:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
            try:
                proc.kill()
            except Exception:
                pass
            try:
                rem_out, rem_err = proc.communicate(timeout=2)
                proc.wait(timeout=1)
            except Exception:
                rem_out, rem_err = "", ""
        else:
            rem_out, rem_err = "", ""
        partial_out = (exc.stdout or rem_out or "")
        partial_err = (exc.stderr or rem_err or "")
        if isinstance(partial_out, bytes):
            partial_out = partial_out.decode("utf-8", errors="replace")
        if isinstance(partial_err, bytes):
            partial_err = partial_err.decode("utf-8", errors="replace")
        tail = (partial_out + "\n" + partial_err).strip()[-1500:]
        hint = ""
        if "pluginval" in command.lower():
            hint = (
                "\n[Hint: pluginval timed out — likely hung on a GUI/audio test or needs a larger timeout. "
                "Re-run non-interactively with `--strictness-level 5 --timeout-ms 60000 --skip-gui-tests --validate \"<path>\"` "
                "and pass `timeout: 300`, or inspect the pluginval log/crash output.]"
            )
        else:
            hint = (
                "\n[Hint: Command timed out. Inspect partial output above, pass non-interactive/headless flags, "
                "split into smaller steps, or increase `timeout` (e.g. 300) if it is a heavy build/validation.]"
            )
        return (
            f"Error: Command timed out after {effective_timeout}s (process tree terminated)."
            + (f"\n[Partial output before timeout]\n{tail}" if tail else "")
            + hint
        )
    except OSError as exc:
        return f"Error executing command: {exc}"
    finally:
        if proc is not None:
            with _ACTIVE_LOCK:
                _ACTIVE_PROCS.discard(proc)

    output_parts: list[str] = []
    if stdout and stdout.strip():
        output_parts.append(stdout.strip())
    if stderr and stderr.strip():
        output_parts.append(f"[stderr]\n{stderr.strip()}")
    combined = "\n".join(output_parts) or "(no output)"

    if len(combined) > 8000:
        combined = combined[:4000] + "\n... (truncated) ...\n" + combined[-3500:]

    return f"Exit code: {proc.returncode}\n{combined}"


def get_shell_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "run_command",
                "description": (
                    "Run a PowerShell command (builds, tests, git, python, file operations). "
                    "Commands that could modify/damage Windows system settings require explicit user approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "PowerShell command to execute."},
                        "timeout": {"type": "integer", "description": "Timeout in seconds (optional)."},
                    },
                    "required": ["command"],
                },
            },
        }
    ]
