from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path
from typing import Any

from agent.config import AgentConfig

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "dist",
    "build",
}


def _resolve_path(config: AgentConfig, raw_path: str) -> Path:
    p = Path(raw_path)
    if not p.is_absolute():
        p = config.workspace / p
    return p.resolve()


SYSTEM_DIRS = (
    "c:\\windows",
    "c:\\program files",
    "c:\\program files (x86)",
    "c:\\programdata",
)


def is_system_path(target: Path) -> bool:
    """Return True if path resides inside a critical Windows OS directory."""
    norm = str(target.resolve()).lower()
    return any(norm == d or norm.startswith(d + "\\") for d in SYSTEM_DIRS)


def read_file(
    config: AgentConfig,
    path: str,
    start_line: int | None = None,
    end_line: int | None = None,
) -> str:
    """Read a text file, optionally sliced by 1-based inclusive line numbers."""
    target = _resolve_path(config, path)
    if not target.exists():
        return f"Error: File not found: {target}"
    if target.is_dir():
        return f"Error: Path is a directory: {target}"

    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return f"Error reading file: {exc}"

    total = len(lines)
    start = max(1, start_line or 1)
    end = min(total, end_line or min(total, start + 299))
    if start > total and total > 0:
        return f"Error: start_line {start} exceeds file length ({total} lines)."

    selected = lines[start - 1 : end]
    numbered = [f"{idx}: {line}" for idx, line in enumerate(selected, start=start)]
    header = f"File: {target} (lines {start}-{end} of {total})"
    return header + "\n" + "\n".join(numbered)


def write_file(config: AgentConfig, path: str, content: str) -> str:
    """Create or overwrite a file at the given path (workspace or user folder)."""
    target = _resolve_path(config, path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} chars to {target}"
    except OSError as exc:
        return f"Error writing file: {exc}"


def edit_file(config: AgentConfig, path: str, target_text: str, replacement: str) -> str:
    """Replace exact occurrences of target_text in a file."""
    target = _resolve_path(config, path)
    if not target.exists():
        return f"Error: File not found: {target}"
    try:
        original = target.read_text(encoding="utf-8")
    except OSError as exc:
        return f"Error reading file: {exc}"

    count = original.count(target_text)
    if count > 0:
        updated = original.replace(target_text, replacement)
    else:
        # 1) Try line-ending normalization (CRLF vs LF)
        norm_orig = original.replace("\r\n", "\n")
        norm_target = target_text.replace("\r\n", "\n")
        if norm_orig.count(norm_target) > 0:
            count = norm_orig.count(norm_target)
            updated = norm_orig.replace(norm_target, replacement.replace("\r\n", "\n"))
        else:
            # 2) Try unique stripped-line block match (fixes minor indentation drift)
            orig_lines = norm_orig.splitlines()
            t_lines = [ln.strip() for ln in norm_target.splitlines()]
            while t_lines and not t_lines[0]:
                t_lines.pop(0)
            while t_lines and not t_lines[-1]:
                t_lines.pop()
            matches: list[int] = []
            if len(t_lines) >= 2:
                stripped_orig = [ln.strip() for ln in orig_lines]
                span = len(t_lines)
                for idx in range(0, len(stripped_orig) - span + 1):
                    if stripped_orig[idx : idx + span] == t_lines:
                        matches.append(idx)
            if len(matches) == 1:
                pos = matches[0]
                rep_lines = replacement.replace("\r\n", "\n").splitlines()
                new_lines = orig_lines[:pos] + rep_lines + orig_lines[pos + len(t_lines) :]
                updated = "\n".join(new_lines) + ("\n" if norm_orig.endswith("\n") else "")
                count = 1
            else:
                hint = ""
                first_tok = next((ln.strip() for ln in norm_target.splitlines() if ln.strip()), "")
                if first_tok:
                    near = [i + 1 for i, ln in enumerate(orig_lines) if first_tok[:40] in ln][:3]
                    if near:
                        hint = f" Closest match near line(s): {near}."
                return (
                    f"Error: target_text not found in {target}.{hint} "
                    "Read that exact line range with read_file before retrying."
                )
    try:
        target.write_text(updated, encoding="utf-8")
        return f"Replaced {count} occurrence(s) in {target}"
    except OSError as exc:
        return f"Error writing file: {exc}"


def list_dir(config: AgentConfig, path: str = ".") -> str:
    """List files and subdirectories in a directory."""
    target = _resolve_path(config, path)
    if not target.exists():
        return f"Error: Directory not found: {target}"
    if not target.is_dir():
        return f"Error: Not a directory: {target}"

    entries: list[str] = []
    for item in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if item.name in SKIP_DIRS:
            continue
        suffix = "/" if item.is_dir() else f" ({item.stat().st_size} B)"
        entries.append(f"{item.name}{suffix}")
    return "\n".join(entries) if entries else "(empty directory)"


def search_files(config: AgentConfig, pattern: str = "*", path: str = ".") -> str:
    """Find files matching a glob pattern."""
    root = _resolve_path(config, path)
    if not root.exists():
        return f"Error: Directory not found: {root}"

    matches: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fname in filenames:
            full = Path(dirpath) / fname
            rel = str(full.relative_to(root))
            if fnmatch.fnmatch(fname, pattern) or fnmatch.fnmatch(rel, pattern):
                matches.append(rel)
                if len(matches) >= 200:
                    return "\n".join(matches) + "\n... (truncated at 200 results)"
    return "\n".join(matches) if matches else "No files matched."


def grep_search(
    config: AgentConfig,
    pattern: str,
    path: str = ".",
    is_regex: bool = False,
) -> str:
    """Search for text or regex across files in a directory."""
    root = _resolve_path(config, path)
    if not root.exists():
        return f"Error: Path not found: {root}"

    try:
        regex = re.compile(pattern if is_regex else re.escape(pattern))
    except re.error as exc:
        return f"Error in regex pattern: {exc}"

    results: list[str] = []
    files = [root] if root.is_file() else []
    if root.is_dir():
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fname in filenames:
                files.append(Path(dirpath) / fname)

    for fpath in files:
        if fpath.stat().st_size > 1_000_000:
            continue
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                rel = fpath.relative_to(config.workspace) if fpath.is_relative_to(config.workspace) else fpath
                results.append(f"{rel}:{lineno}: {line.strip()[:200]}")
                if len(results) >= 100:
                    return "\n".join(results) + "\n... (truncated at 100 matches)"
    return "\n".join(results) if results else "No matches found."


def get_filesystem_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a file's contents with line numbers. Use start_line and end_line for large files.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "File path (relative to workspace or absolute)."},
                        "start_line": {"type": "integer", "description": "1-based start line (optional)."},
                        "end_line": {"type": "integer", "description": "1-based end line (optional)."},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Create a new file or overwrite an existing file.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "File path to write."},
                        "content": {"type": "string", "description": "Full file content."},
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "edit_file",
                "description": "Edit an existing file by replacing exact target_text with replacement.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "File path to edit."},
                        "target_text": {"type": "string", "description": "Exact existing text to replace."},
                        "replacement": {"type": "string", "description": "New text to insert."},
                    },
                    "required": ["path", "target_text", "replacement"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_dir",
                "description": "List files and directories inside a folder.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Directory path (default '.')."},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_files",
                "description": "Find files matching a glob pattern (e.g. '*.py').",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string", "description": "Glob pattern (default '*')."},
                        "path": {"type": "string", "description": "Root directory (default '.')."},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "grep_search",
                "description": "Search for a text or regex pattern across files.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string", "description": "Text or regex pattern to find."},
                        "path": {"type": "string", "description": "File or directory to search (default '.')."},
                        "is_regex": {"type": "boolean", "description": "Treat pattern as regex (default false)."},
                    },
                    "required": ["pattern"],
                },
            },
        },
    ]
