from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from agent.config import AgentConfig


def _detect_verify_command(target_dir: Path) -> tuple[str, str] | None:
    if (target_dir / "tests").is_dir() and (target_dir / "pyproject.toml").exists():
        if (target_dir / ".venv").is_dir():
            return ("python-unittest", "uv run python -m unittest discover -s tests -v")
        return ("python-unittest", "python -m unittest discover -s tests -v")

    if (target_dir / "package.json").exists():
        try:
            pkg = json.loads((target_dir / "package.json").read_text(encoding="utf-8"))
            scripts = pkg.get("scripts", {})
            if "test" in scripts and "no test specified" not in str(scripts["test"]).lower():
                return ("npm-test", "npm test")
        except Exception:
            pass
        if (target_dir / "tsconfig.json").exists():
            return ("tsc", "npx tsc --noEmit")

    if (target_dir / "Cargo.toml").exists():
        return ("cargo-check", "cargo check")

    if (target_dir / "go.mod").exists():
        return ("go-test", "go test ./...")

    if (target_dir / "CMakeLists.txt").exists() and (target_dir / "build").is_dir():
        return ("cmake-build", "cmake --build build --config Release")

    return None


def auto_verify(config: AgentConfig, path: str = ".", custom_command: str | None = None) -> str:
    """Auto-detect and run project tests/build/typecheck for self-healing loops."""
    target = Path(path)
    if not target.is_absolute():
        target = config.workspace / target
    target = target.resolve()
    if not target.exists():
        return f"Error: Directory not found: {target}"

    if custom_command:
        kind, cmd = ("custom", custom_command)
    else:
        detected = _detect_verify_command(target)
        if detected is None:
            return "VERIFY: SKIP (no test/build configuration auto-detected; pass custom_command if needed)."
        kind, cmd = detected

    env = os.environ.copy()
    env["MSBUILDDISABLENODEREUSE"] = "1"
    proc = None
    try:
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", cmd],
            cwd=str(target),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        stdout, stderr = proc.communicate(timeout=240)
    except subprocess.TimeoutExpired:
        if proc is not None:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5,
            )
            try:
                proc.kill()
                proc.communicate(timeout=2)
            except Exception:
                pass
        return f"VERIFY: FAIL ({kind}) — command timed out after 240s (process tree terminated): {cmd}"
    except OSError as exc:
        return f"VERIFY: FAIL ({kind}) — {exc}"

    out = ((stdout or "") + ("\n" + stderr if stderr else "")).strip()
    key_errors: list[str] = []
    if proc.returncode != 0 and out:
        for ln in out.splitlines():
            low = ln.lower()
            if any(k in low for k in (": error ", "fatal error", "failed", "traceback", "assertionerror", "syntaxerror")):
                key_errors.append(ln.strip())
                if len(key_errors) >= 25:
                    break
    if len(out) > 6000:
        out = out[:2500] + "\n... (truncated) ...\n" + out[-3000:]

    status = "PASS" if proc.returncode == 0 else "FAIL"
    err_block = ("[Key Errors]\n" + "\n".join(key_errors) + "\n\n") if key_errors else ""
    return f"VERIFY: {status} ({kind} | exit={proc.returncode})\nCommand: {cmd}\n{err_block}{out}"


def get_verify_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "auto_verify",
                "description": (
                    "Auto-detect and run tests, build, or typecheck for Python, Node/TS, C++/CMake, Rust, or Go. "
                    "Use after code edits to self-heal any errors until VERIFY: PASS."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Project directory (default '.')."},
                        "custom_command": {"type": "string", "description": "Optional explicit verify command."},
                    },
                },
            },
        }
    ]
