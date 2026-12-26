from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import httpx

REPO_URL_RE = re.compile(r"(?:https?://github\.com/)?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?(?:/.*)?$")


def normalize_repo(raw: str) -> str | None:
    text = raw.strip()
    if not text:
        return None
    m = REPO_URL_RE.match(text)
    if not m:
        return None
    return m.group(1)


def search_github_repos(query: str, category: str = "all", limit: int = 8) -> dict[str, Any]:
    q = query.strip()
    if not q:
        q = {
            "skills": "claude skills",
            "plugins": "claude plugin",
            "mcp": "mcp server",
        }.get(category, "claude skills")
    else:
        suffix = {
            "skills": "skills",
            "plugins": "plugin",
            "mcp": "mcp",
        }.get(category, "")
        if suffix and suffix.lower() not in q.lower():
            q = f"{q} {suffix}"

    try:
        # Prefer authenticated gh CLI when available (higher rate limit)
        proc = subprocess.run(
            [
                "gh",
                "search",
                "repos",
                q,
                "--limit",
                str(max(1, min(limit, 15))),
                "--json",
                "fullName,description,stargazersCount,url",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode == 0 and proc.stdout.strip():
            items = json.loads(proc.stdout)
            return {
                "ok": True,
                "source": "gh",
                "items": [
                    {
                        "repo": it.get("fullName", ""),
                        "description": it.get("description") or "",
                        "stars": it.get("stargazersCount", 0),
                        "url": it.get("url", ""),
                    }
                    for it in items
                ],
            }
    except Exception:
        pass

    try:
        resp = httpx.get(
            "https://api.github.com/search/repositories",
            params={"q": q, "per_page": max(1, min(limit, 15)), "sort": "stars"},
            headers={"Accept": "application/vnd.github+json", "User-Agent": "nexxxt/0.1"},
            timeout=15.0,
        )
        resp.raise_for_status()
        raw_items = resp.json().get("items", [])
        return {
            "ok": True,
            "source": "api",
            "items": [
                {
                    "repo": it.get("full_name", ""),
                    "description": it.get("description") or "",
                    "stars": it.get("stargazers_count", 0),
                    "url": it.get("html_url", ""),
                }
                for it in raw_items
            ],
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "items": []}


def install_from_github_dir(
    repo_dir: Path,
    repo_name: str,
    skills_dir: Path,
    plugins_dir: Path,
    mcp_config_path: Path,
) -> dict[str, Any]:
    """Detect and install skills, Claude/native plugins, and MCP configs from a cloned folder."""
    installed_plugins: list[str] = []
    installed_skills: list[str] = []
    installed_mcps: list[str] = []

    def _copy_dir(src: Path, dst: Path) -> None:
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules"))

    def _merge_mcp_file(mcp_file: Path) -> None:
        try:
            incoming = json.loads(mcp_file.read_text(encoding="utf-8"))
        except Exception:
            return
        servers = incoming.get("mcpServers", incoming if isinstance(incoming, dict) else {})
        if not isinstance(servers, dict) or not servers:
            return
        current: dict[str, Any] = {"mcpServers": {}}
        if mcp_config_path.exists():
            try:
                current = json.loads(mcp_config_path.read_text(encoding="utf-8"))
            except Exception:
                current = {"mcpServers": {}}
        current.setdefault("mcpServers", {})
        for sname, scfg in servers.items():
            if isinstance(scfg, dict) and scfg.get("command"):
                current["mcpServers"][sname] = scfg
                installed_mcps.append(sname)
        mcp_config_path.write_text(json.dumps(current, indent=2), encoding="utf-8")

    # 1. Merge any top-level .mcp.json / mcp.json
    for mname in (".mcp.json", "mcp.json"):
        mp = repo_dir / mname
        if mp.is_file():
            _merge_mcp_file(mp)

    # 2. Single Claude or native plugin at root
    if (repo_dir / ".claude-plugin" / "plugin.json").is_file() or (repo_dir / "plugin.json").is_file():
        dst = plugins_dir / repo_name
        _copy_dir(repo_dir, dst)
        installed_plugins.append(repo_name)
        return {
            "ok": True,
            "installed_plugins": installed_plugins,
            "installed_skills": installed_skills,
            "installed_mcps": installed_mcps,
        }

    # 3. Claude marketplace repo with plugins/<name>/.claude-plugin/plugin.json
    plugins_sub = repo_dir / "plugins"
    if plugins_sub.is_dir():
        for child in sorted(plugins_sub.iterdir()):
            if child.is_dir() and (
                (child / ".claude-plugin" / "plugin.json").is_file() or (child / "plugin.json").is_file()
            ):
                _copy_dir(child, plugins_dir / child.name)
                installed_plugins.append(child.name)
                for mname in (".mcp.json", "mcp.json"):
                    if (child / mname).is_file():
                        _merge_mcp_file(child / mname)

    # 4. Skills directory or root SKILL.md
    if (repo_dir / "SKILL.md").is_file():
        _copy_dir(repo_dir, skills_dir / repo_name)
        installed_skills.append(repo_name)
    elif (repo_dir / "skills").is_dir():
        for sk in sorted((repo_dir / "skills").iterdir()):
            if sk.is_dir() and (sk / "SKILL.md").is_file():
                _copy_dir(sk, skills_dir / sk.name)
                installed_skills.append(sk.name)

    # 5. Fallback: deep scan for up to 12 SKILL.md files if nothing matched yet
    if not installed_plugins and not installed_skills and not installed_mcps:
        found_skills = list(repo_dir.rglob("SKILL.md"))[:12]
        for sk_file in found_skills:
            sk_dir = sk_file.parent
            _copy_dir(sk_dir, skills_dir / sk_dir.name)
            installed_skills.append(sk_dir.name)

    if not installed_plugins and not installed_skills and not installed_mcps:
        return {
            "ok": False,
            "error": "Nessuna skill (SKILL.md), plugin (.claude-plugin/plugin.json) o MCP (.mcp.json) trovato nel repository.",
        }

    return {
        "ok": True,
        "installed_plugins": installed_plugins,
        "installed_skills": installed_skills,
        "installed_mcps": installed_mcps,
    }


def install_github_repo(
    raw_repo: str,
    skills_dir: Path,
    plugins_dir: Path,
    mcp_config_path: Path,
) -> dict[str, Any]:
    slug = normalize_repo(raw_repo)
    if not slug:
        return {"ok": False, "error": "Inserisci un repo GitHub valido (es. owner/repo o URL GitHub)."}

    repo_name = slug.split("/")[-1]
    url = f"https://github.com/{slug}.git"

    with tempfile.TemporaryDirectory() as tmp:
        clone_dir = Path(tmp) / repo_name
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", url, str(clone_dir)],
            capture_output=True,
            text=True,
            timeout=90,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0 or not clone_dir.exists():
            err = (proc.stderr or proc.stdout or "git clone failed").strip()
            return {"ok": False, "error": f"Errore clone GitHub: {err[:300]}"}

        res = install_from_github_dir(
            repo_dir=clone_dir,
            repo_name=repo_name,
            skills_dir=skills_dir,
            plugins_dir=plugins_dir,
            mcp_config_path=mcp_config_path,
        )
        res["repo"] = slug
        return res
