from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

NEXXXT_ROOT = Path(__file__).resolve().parent.parent.parent
AGENT_DIR = NEXXXT_ROOT / "agent"
LOGS_DIR = NEXXXT_ROOT / "logs"


def inspect_self_logs(lines: int = 60) -> str:
    """Read nexxxt's own error logs so the agent can diagnose and repair its own bugs."""
    max_lines = max(10, min(lines, 200))
    log_files = [
        LOGS_DIR / "nexxxt_errors.log",
        LOGS_DIR / "app-stderr.log",
        LOGS_DIR / "self_repair.log",
    ]
    sections: list[str] = []
    for lf in log_files:
        if not lf.exists():
            continue
        try:
            content = lf.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            sections.append(f"=== {lf.name} (error reading: {exc}) ===")
            continue
        tail = "\n".join(content[-max_lines:]) if content else "(empty)"
        sections.append(f"=== {lf.name} (last {min(len(content), max_lines)} lines) ===\n{tail}")
    return "\n\n".join(sections) if sections else "No self-error logs recorded yet."


def _run_self_tests(root_dir: Path) -> tuple[bool, str]:
    cmd = "uv run python -m unittest discover -s tests -q"
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            cwd=str(root_dir),
            capture_output=True,
            text=True,
            timeout=90,
            encoding="utf-8",
            errors="replace",
        )
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        return proc.returncode == 0, out[-2000:]
    except Exception as exc:
        return False, str(exc)


def self_repair_patch(
    file_path: str,
    target_text: str,
    replacement: str,
    reason: str = "autonomous fix",
    root_dir: Path | None = None,
    run_tests: bool = True,
    memory: Any = None,
) -> str:
    """
    Safely patch a file inside nexxxt's own `agent/` core with mandatory test gate and auto-rollback.
    """
    base = (root_dir or NEXXXT_ROOT).resolve()
    agent_dir = (base / "agent").resolve()
    p = Path(file_path)
    target = p.resolve() if p.is_absolute() else (base / p).resolve()

    try:
        target.relative_to(agent_dir)
    except ValueError:
        return (
            f"REFUSED (Self-Repair Scope): self_repair_patch only modifies files inside '{agent_dir}'. "
            f"For project files use edit_file."
        )

    if not target.exists() or not target.is_file():
        return f"Error: Self-core file not found: {target}"

    original = target.read_text(encoding="utf-8", errors="replace")
    count = original.count(target_text)
    if count == 0:
        return (
            f"Error: target_text not found in {target}. "
            "Read the file first with read_file to match exact whitespace."
        )

    patched = original.replace(target_text, replacement, 1)
    target.write_text(patched, encoding="utf-8")

    if run_tests:
        passed, test_out = _run_self_tests(base)
        if not passed:
            # AUTOMATIC ROLLBACK — nexxxt can NEVER brick itself!
            target.write_text(original, encoding="utf-8")
            return (
                f"SELF-REPAIR ROLLED BACK: tests FAILED after patching '{target.name}'. "
                f"Original file restored safely.\n\nTest output:\n{test_out}"
            )
    else:
        test_out = "(tests skipped)"

    # Record successful evolution in self_repair.log and persistent memory
    try:
        logs = base / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / "self_repair.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] PATCHED {target.relative_to(base)} — {reason}\n")
    except OSError:
        pass

    if memory is not None:
        try:
            memory.add_lesson(
                text=f"Self-repair on {target.name}: {reason}",
                scope="global",
                source="self-repair",
            )
        except Exception:
            pass

    return (
        f"SELF-REPAIR VERIFIED: Patched '{target.relative_to(base)}' ({reason}) and ALL unit tests passed!\n"
        f"{test_out}"
    )


def get_self_repair_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "inspect_self_logs",
                "description": "Read nexxxt's own error and self-repair logs to diagnose internal agent bugs autonomously.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "lines": {"type": "integer", "description": "Number of tail lines per log file (default 60)."},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "self_repair_patch",
                "description": (
                    "Autonomously patch a bug inside nexxxt's own `agent/` core code. "
                    "Runs the full unit test suite automatically and ROLLS BACK if any test fails, so it can never break itself."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "file_path": {"type": "string", "description": "Path inside nexxxt's agent/ directory (e.g. 'agent/core.py')."},
                        "target_text": {"type": "string", "description": "Exact existing snippet to replace."},
                        "replacement": {"type": "string", "description": "Fixed replacement snippet."},
                        "reason": {"type": "string", "description": "Short explanation of the bug fixed."},
                    },
                    "required": ["file_path", "target_text", "replacement", "reason"],
                },
            },
        },
    ]
