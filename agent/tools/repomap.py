from __future__ import annotations

import ast
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from agent.config import AgentConfig
from agent.tools.filesystem import SKIP_DIRS

CODE_EXTENSIONS = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".cpp",
    ".cc",
    ".cxx",
    ".hpp",
    ".h",
    ".c",
    ".rs",
    ".go",
}

GENERIC_SYMBOL_PATTERNS = [
    re.compile(r"^\s*(?:export\s+)?(?:abstract\s+)?(?:class|struct|interface|enum)\s+([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\("),
    re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*\("),
    re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\("),
]
IDENT_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{2,})\b")

# In-memory cache keyed by resolved path -> (mtime, symbol_lines, defined_names, referenced_names)
_PARSE_CACHE: dict[str, tuple[float, list[str], set[str], set[str]]] = {}


def _extract_python(path: Path) -> tuple[list[str], set[str], set[str]]:
    source = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(source)
    except Exception:
        return [], set(), set()

    lines: list[str] = []
    defs: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            defs.add(node.name)
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))][:10]
            method_str = f" ({', '.join(methods)})" if methods else ""
            lines.append(f"  L{node.lineno} class {node.name}{method_str}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs.add(node.name)
            args = [a.arg for a in node.args.args if a.arg != "self"][:6]
            lines.append(f"  L{node.lineno} def {node.name}({', '.join(args)})")
    refs = set(IDENT_RE.findall(source)) - defs
    return lines[:25], defs, refs


def _extract_generic(path: Path) -> tuple[list[str], set[str], set[str]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines_out: list[str] = []
    defs: set[str] = set()
    for lineno, line in enumerate(text.splitlines(), start=1):
        for pat in GENERIC_SYMBOL_PATTERNS:
            m = pat.search(line)
            if m:
                defs.add(m.group(1))
                lines_out.append(f"  L{lineno} {line.strip()[:90]}")
                break
        if len(lines_out) >= 25:
            break
    refs = set(IDENT_RE.findall(text)) - defs
    return lines_out, defs, refs


def _parse_cached(path: Path) -> tuple[list[str], set[str], set[str]]:
    key = str(path.resolve())
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return [], set(), set()
    cached = _PARSE_CACHE.get(key)
    if cached and cached[0] == mtime:
        return cached[1], cached[2], cached[3]
    try:
        data = _extract_python(path) if path.suffix.lower() == ".py" else _extract_generic(path)
    except OSError:
        data = ([], set(), set())
    _PARSE_CACHE[key] = (mtime, data[0], data[1], data[2])
    return data


def _git_modified_files(workspace: Path) -> set[str]:
    try:
        proc = subprocess.run(
            ["git", "status", "--short"],
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=5,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            return set()
        modified: set[str] = set()
        for line in proc.stdout.splitlines():
            if len(line) > 3:
                rel = line[3:].strip().replace("\\", "/")
                modified.add(rel)
        return modified
    except Exception:
        return set()


def _pagerank(nodes: list[str], edges: dict[str, set[str]], bias: dict[str, float], damping: float = 0.85, iters: int = 12) -> dict[str, float]:
    n = len(nodes)
    if n == 0:
        return {}
    total_bias = sum(bias.get(u, 1.0) for u in nodes) or float(n)
    base = {u: bias.get(u, 1.0) / total_bias for u in nodes}
    rank = dict(base)
    for _ in range(iters):
        new_rank = {u: (1.0 - damping) * base[u] for u in nodes}
        for u in nodes:
            nbrs = edges.get(u, set())
            if not nbrs:
                continue
            share = damping * rank[u] / len(nbrs)
            for v in nbrs:
                if v in new_rank:
                    new_rank[v] += share
        rank = new_rank
    return rank


def repo_map(config: AgentConfig, path: str = ".", max_files: int = 60, max_chars: int = 6000) -> str:
    """Build a PageRank-ordered, git-aware, cached AST/symbol map of the codebase."""
    root = Path(path)
    if not root.is_absolute():
        root = config.workspace / root
    root = root.resolve()
    if not root.exists():
        return f"Error: Path not found: {root}"

    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            if fpath.suffix.lower() in CODE_EXTENSIONS:
                files.append(fpath)
                if len(files) >= max(1, min(max_files, 150)):
                    break
        if len(files) >= max(1, min(max_files, 150)):
            break

    if not files:
        return "No source files found for repo_map."

    # Parse symbols & build definition index
    parsed: dict[str, tuple[list[str], set[str], set[str]]] = {}
    def_index: dict[str, set[str]] = {}
    rel_map: dict[str, str] = {}
    for fpath in files:
        try:
            rel = str(fpath.relative_to(config.workspace)).replace("\\", "/")
        except ValueError:
            rel = str(fpath)
        key = rel
        rel_map[key] = rel
        sym_lines, defs, refs = _parse_cached(fpath)
        parsed[key] = (sym_lines, defs, refs)
        for d in defs:
            def_index.setdefault(d, set()).add(key)

    # Build directed reference graph (file A -> file B if A references a symbol defined in B)
    nodes = list(parsed.keys())
    edges: dict[str, set[str]] = {u: set() for u in nodes}
    for u, (_, _, refs) in parsed.items():
        for ident in refs:
            targets = def_index.get(ident)
            if targets:
                for v in targets:
                    if v != u:
                        edges[u].add(v)

    git_mod = _git_modified_files(config.workspace)
    bias = {u: (3.0 if u in git_mod else 1.0) for u in nodes}
    scores = _pagerank(nodes, edges, bias)
    ordered = sorted(nodes, key=lambda u: scores.get(u, 0.0), reverse=True)

    output_parts: list[str] = []
    used = 0
    for key in ordered:
        sym_lines, _, _ = parsed[key]
        tag = " [git-modified]" if key in git_mod else ""
        block_lines = [f"{key}{tag}"]
        if sym_lines:
            block_lines.extend(sym_lines)
        else:
            block_lines.append("  (no top-level symbols)")
        block = "\n".join(block_lines)
        if used + len(block) > max_chars and output_parts:
            output_parts.append("... (truncated to fit token budget)")
            break
        output_parts.append(block)
        used += len(block) + 1

    return "\n".join(output_parts)


def get_repomap_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "repo_map",
                "description": (
                    "Generate a PageRank-ranked, git-aware, cached AST/symbol map (classes, functions, structs, methods) "
                    "for Python, C++/JUCE, JS/TS, Rust, and Go projects without reading full files."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Directory to map (default '.')."},
                        "max_files": {"type": "integer", "description": "Maximum source files to scan (default 60)."},
                    },
                },
            },
        }
    ]
