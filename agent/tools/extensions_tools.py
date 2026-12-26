from __future__ import annotations

from typing import Any

from agent.github_installer import install_github_repo, search_github_repos


def list_available_extensions(extensions: Any) -> str:
    """List locally installed skills and plugins with enabled status."""
    if extensions is None:
        return "Error: ExtensionManager is not available."
    summary = extensions.summary()
    lines = ["[Local Skills]"]
    for s in summary.get("skills", []):
        state = "ENABLED" if s.get("enabled") else "disabled"
        lines.append(f"- {s['id']} ({state}): {s.get('description', '')}")
    lines.append("\n[Local Plugins]")
    for p in summary.get("plugins", []):
        state = "ENABLED" if p.get("enabled") else "disabled"
        lines.append(f"- {p['id']} [{p.get('kind', 'native')}] ({state}): {p.get('description', '')}")
    return "\n".join(lines)


def enable_local_extension(extensions: Any, item_type: str, item_id: str) -> str:
    """Enable an already-installed local skill or plugin."""
    if extensions is None:
        return "Error: ExtensionManager is not available."
    if item_type == "skill":
        ok = extensions.set_skill_enabled(item_id, True)
    elif item_type == "plugin":
        ok = extensions.set_plugin_enabled(item_id, True)
    else:
        return f"Error: Invalid item_type '{item_type}' (expected 'skill' or 'plugin')."
    if not ok:
        return f"Error: Local {item_type} '{item_id}' not found. Run list_available_extensions first."
    return f"Enabled {item_type} '{item_id}'. Its instructions/tools are now active."


def search_github_extensions(query: str, category: str = "all", limit: int = 8) -> str:
    """Search GitHub for skills, Claude/native plugins, or MCP servers."""
    res = search_github_repos(query=query, category=category, limit=limit)
    if not res.get("ok"):
        return f"Error searching GitHub: {res.get('error', 'unknown error')}"
    items = res.get("items", [])
    if not items:
        return f"No GitHub repositories found for query='{query}' category='{category}'."
    lines = [f"GitHub results ({res.get('source', 'api')}) for '{query}':"]
    for it in items:
        lines.append(f"- {it['repo']} (★ {it.get('stars', 0)}): {it.get('description', '')} [{it.get('url', '')}]")
    return "\n".join(lines)


def install_github_extension(
    extensions: Any,
    mcp: Any,
    repo: str,
    reason: str = "",
) -> str:
    """Install a skill/plugin/MCP from GitHub into nexxxt and enable it."""
    if extensions is None:
        return "Error: ExtensionManager is not available."
    mcp_path = mcp.config_path if mcp is not None else (extensions.root_dir / "mcp_servers.json")
    res = install_github_repo(
        raw_repo=repo,
        skills_dir=extensions.skills_dir,
        plugins_dir=extensions.plugins_dir,
        mcp_config_path=mcp_path,
    )
    if not res.get("ok"):
        return f"Error installing from GitHub '{repo}': {res.get('error', 'unknown error')}"

    extensions.reload()
    for skill_id in res.get("installed_skills", []):
        extensions.set_skill_enabled(skill_id, True)
    if mcp is not None and res.get("installed_mcps"):
        mcp.reload()

    return (
        f"Installed from GitHub '{res.get('repo', repo)}': "
        f"skills={res.get('installed_skills', [])}, "
        f"plugins={res.get('installed_plugins', [])}, "
        f"mcps={res.get('installed_mcps', [])}. "
        f"All installed skills are now enabled."
    )


def get_extension_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "list_available_extensions",
                "description": (
                    "List all locally installed skills and plugins (and whether each is ENABLED or disabled). "
                    "Always call this BEFORE starting a new project to check what capabilities nexxxt already has."
                ),
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "enable_local_extension",
                "description": "Enable an already-installed local skill or plugin so its instructions/tools become active immediately.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "item_type": {"type": "string", "enum": ["skill", "plugin"]},
                        "item_id": {"type": "string", "description": "Exact id from list_available_extensions."},
                    },
                    "required": ["item_type", "item_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_github_extensions",
                "description": "Search GitHub for skills, plugins, or MCP servers needed for the user's project when not available locally.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search keywords (e.g. 'juce audio plugin', 'react three fiber')."},
                        "category": {"type": "string", "enum": ["all", "skills", "plugins", "mcp"]},
                        "limit": {"type": "integer", "description": "Max results (1-15, default 8)."},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "install_github_extension",
                "description": (
                    "Download and install a skill, plugin, or MCP server from GitHub (owner/repo or URL) and enable it. "
                    "Automatically prompts the user for explicit permission before downloading."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "repo": {"type": "string", "description": "GitHub repository (owner/repo or full URL)."},
                        "reason": {"type": "string", "description": "Clear explanation for the user of why this skill/plugin is needed."},
                    },
                    "required": ["repo", "reason"],
                },
            },
        },
    ]
