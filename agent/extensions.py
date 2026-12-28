from __future__ import annotations

import importlib.util
import json
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent.config import AgentConfig

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}, text
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip().strip('"').strip("'")
    return meta, match.group(2).strip()


@dataclass
class SkillEntry:
    id: str
    name: str
    description: str
    path: Path
    source: str  # "native" | "claude-plugin" | "external"
    enabled: bool = False
    content: str = ""


@dataclass
class PluginEntry:
    id: str
    name: str
    description: str
    path: Path
    kind: str  # "native" | "claude"
    enabled: bool = True
    tool_schemas: list[dict[str, Any]] = field(default_factory=list)
    tool_executor: Any = None
    bundled_skills: list[str] = field(default_factory=list)
    mcp_servers: list[str] = field(default_factory=list)


class ExtensionManager:
    """Loads native nexxxt plugins/skills and Claude-format skills/plugins."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self.skills_dir = self.root_dir / "skills"
        self.plugins_dir = self.root_dir / "plugins"
        self.state_file = self.root_dir / "extensions_state.json"
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.plugins_dir.mkdir(parents=True, exist_ok=True)

        self.skills: dict[str, SkillEntry] = {}
        self.plugins: dict[str, PluginEntry] = {}
        self._state: dict[str, Any] = self._load_state()
        self.reload()

    def _load_state(self) -> dict[str, Any]:
        if self.state_file.exists():
            try:
                return json.loads(self.state_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"enabled_skills": [], "disabled_plugins": []}

    def _save_state(self) -> None:
        self.state_file.write_text(json.dumps(self._state, indent=2), encoding="utf-8")

    def reload(self) -> None:
        self.skills.clear()
        self.plugins.clear()
        enabled_skills = set(self._state.get("enabled_skills", []))
        disabled_plugins = set(self._state.get("disabled_plugins", []))

        # 1. Native / imported skills in skills/*/SKILL.md or skills/*.md
        for item in sorted(self.skills_dir.iterdir()):
            if item.is_dir() and (item / "SKILL.md").exists():
                self._register_skill(item / "SKILL.md", source="native", enabled_set=enabled_skills)
            elif item.is_file() and item.suffix.lower() == ".md":
                self._register_skill(item, source="native", enabled_set=enabled_skills)

        # 2. Plugins in plugins/*
        for item in sorted(self.plugins_dir.iterdir()):
            if not item.is_dir():
                continue
            self._register_plugin(item, enabled_skills=enabled_skills, disabled_plugins=disabled_plugins)

    def _register_skill(
        self,
        md_path: Path,
        source: str,
        enabled_set: set[str],
        prefix: str = "",
    ) -> str:
        raw = md_path.read_text(encoding="utf-8", errors="replace")
        meta, body = _parse_frontmatter(raw)
        fallback_name = md_path.parent.name if md_path.name.upper() == "SKILL.MD" else md_path.stem
        name = meta.get("name") or fallback_name
        description = meta.get("description") or (body.splitlines()[0][:120] if body else "Skill")
        skill_id = f"{prefix}{name}".lower().replace(" ", "-")
        self.skills[skill_id] = SkillEntry(
            id=skill_id,
            name=name,
            description=description,
            path=md_path,
            source=source,
            enabled=skill_id in enabled_set,
            content=body[:4000],
        )
        return skill_id

    def _register_plugin(
        self,
        plugin_dir: Path,
        enabled_skills: set[str],
        disabled_plugins: set[str],
    ) -> None:
        claude_manifest = plugin_dir / ".claude-plugin" / "plugin.json"
        native_manifest = plugin_dir / "plugin.json"
        plugin_id = plugin_dir.name.lower().replace(" ", "-")
        enabled = plugin_id not in disabled_plugins

        if native_manifest.exists():
            try:
                manifest = json.loads(native_manifest.read_text(encoding="utf-8"))
            except Exception:
                manifest = {}
            entry_file = plugin_dir / manifest.get("entry", "tools.py")
            schemas: list[dict[str, Any]] = []
            executor = None
            if entry_file.exists():
                schemas, executor = self._load_python_plugin(plugin_id, entry_file)
            bundled: list[str] = []
            skills_sub = plugin_dir / "skills"
            if skills_sub.is_dir():
                for sk in sorted(skills_sub.iterdir()):
                    if sk.is_dir() and (sk / "SKILL.md").exists():
                        bundled.append(
                            self._register_skill(
                                sk / "SKILL.md",
                                source=f"plugin:{plugin_id}",
                                enabled_set=enabled_skills,
                                prefix=f"{plugin_id}/",
                            )
                        )
            self.plugins[plugin_id] = PluginEntry(
                id=plugin_id,
                name=manifest.get("name", plugin_dir.name),
                description=manifest.get("description", "Native nexxxt plugin"),
                path=plugin_dir,
                kind="native",
                enabled=enabled,
                tool_schemas=schemas,
                tool_executor=executor,
                bundled_skills=bundled,
            )
            return

        if claude_manifest.exists() or (plugin_dir / "skills").is_dir() or (plugin_dir / "commands").is_dir():
            manifest = {}
            if claude_manifest.exists():
                try:
                    manifest = json.loads(claude_manifest.read_text(encoding="utf-8"))
                except Exception:
                    manifest = {}

            bundled_skills: list[str] = []
            skills_sub = plugin_dir / "skills"
            if skills_sub.is_dir():
                for sk in sorted(skills_sub.iterdir()):
                    if sk.is_dir() and (sk / "SKILL.md").exists():
                        bundled_skills.append(
                            self._register_skill(
                                sk / "SKILL.md",
                                source=f"claude:{plugin_id}",
                                enabled_set=enabled_skills,
                                prefix=f"{plugin_id}/",
                            )
                        )
            commands_sub = plugin_dir / "commands"
            if commands_sub.is_dir():
                for cmd_md in sorted(commands_sub.glob("*.md")):
                    bundled_skills.append(
                        self._register_skill(
                            cmd_md,
                            source=f"claude-cmd:{plugin_id}",
                            enabled_set=enabled_skills,
                            prefix=f"{plugin_id}/cmd:",
                        )
                    )

            mcp_servers: list[str] = []
            for mcp_name in (".mcp.json", "mcp.json"):
                mcp_path = plugin_dir / mcp_name
                if mcp_path.exists():
                    try:
                        mcp_data = json.loads(mcp_path.read_text(encoding="utf-8"))
                        servers = mcp_data.get("mcpServers", mcp_data)
                        if isinstance(servers, dict):
                            mcp_servers.extend(str(k) for k in servers.keys())
                    except Exception:
                        pass

            self.plugins[plugin_id] = PluginEntry(
                id=plugin_id,
                name=manifest.get("name", plugin_dir.name),
                description=manifest.get("description", "Claude-format plugin"),
                path=plugin_dir,
                kind="claude",
                enabled=enabled,
                bundled_skills=bundled_skills,
                mcp_servers=mcp_servers,
            )

    def _load_python_plugin(self, plugin_id: str, entry_file: Path) -> tuple[list[dict[str, Any]], Any]:
        spec = importlib.util.spec_from_file_location(f"nexxxt_plugin_{plugin_id}", entry_file)
        if spec is None or spec.loader is None:
            return [], None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        schemas = module.get_schemas() if hasattr(module, "get_schemas") else []
        executor = getattr(module, "execute", None)
        return list(schemas), executor

    def get_plugin_tool_schemas(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for plugin in self.plugins.values():
            if plugin.enabled and plugin.tool_schemas:
                out.extend(plugin.tool_schemas)
        return out

    def execute_plugin_tool(self, name: str, args: dict[str, Any], config: AgentConfig) -> str | None:
        for plugin in self.plugins.values():
            if not plugin.enabled or plugin.tool_executor is None:
                continue
            names = {s["function"]["name"] for s in plugin.tool_schemas if "function" in s}
            if name in names:
                try:
                    return str(plugin.tool_executor(name, args, config))
                except Exception as exc:
                    return f"Error executing plugin tool '{name}': {exc}"
        return None

    def build_skills_prompt(self) -> str:
        active = [s for s in self.skills.values() if s.enabled]
        if not active:
            return ""
        priority_order = [
            "claude-superpowers-engineering",
            "systematic-debugging",
            "test-driven-development",
            "verification-before-completion",
            "clean-code",
            "software-architecture",
        ]
        priority_rank = {name: idx for idx, name in enumerate(priority_order)}
        active.sort(key=lambda s: (priority_rank.get(s.name, len(priority_order)), s.name))

        blocks = ["\n\nActive Skills & Plugin Instructions:"]
        budget = 24000
        per_skill_cap = 3600
        for sk in active:
            content = sk.content.strip()
            if len(content) > per_skill_cap:
                content = content[:per_skill_cap] + "\n... (skill truncated)"
            chunk = f"\n### Skill: {sk.name}\n{content}\n"
            if len(chunk) > budget:
                chunk = chunk[:budget] + "\n... (truncated)"
            blocks.append(chunk)
            budget -= len(chunk)
            if budget <= 200:
                break
        return "\n".join(blocks)

    def set_skill_enabled(self, skill_id: str, enabled: bool) -> bool:
        if skill_id not in self.skills:
            return False
        current = set(self._state.get("enabled_skills", []))
        if enabled:
            current.add(skill_id)
        else:
            current.discard(skill_id)
        self._state["enabled_skills"] = sorted(current)
        self._save_state()
        self.skills[skill_id].enabled = enabled
        return True

    def set_plugin_enabled(self, plugin_id: str, enabled: bool) -> bool:
        if plugin_id not in self.plugins:
            return False
        disabled = set(self._state.get("disabled_plugins", []))
        if enabled:
            disabled.discard(plugin_id)
        else:
            disabled.add(plugin_id)
        self._state["disabled_plugins"] = sorted(disabled)
        self._save_state()
        self.plugins[plugin_id].enabled = enabled
        return True

    def import_path(self, source_path: Path, kind: str = "auto") -> dict[str, Any]:
        src = source_path.expanduser().resolve()
        if not src.exists():
            return {"ok": False, "error": f"Percorso non trovato: {src}"}

        if src.is_file() and src.suffix.lower() == ".zip":
            dest_name = src.stem
            target_parent = self.plugins_dir if kind != "skill" else self.skills_dir
            dest = target_parent / dest_name
            if dest.exists():
                shutil.rmtree(dest)
            dest.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(src, "r") as zf:
                zf.extractall(dest)
            # If zip had a single top-level folder, keep structure clean
            children = list(dest.iterdir())
            if len(children) == 1 and children[0].is_dir():
                inner = children[0]
                if (inner / "SKILL.md").exists() and kind == "auto":
                    final_dest = self.skills_dir / inner.name
                    if final_dest.exists():
                        shutil.rmtree(final_dest)
                    shutil.move(str(inner), str(final_dest))
                    shutil.rmtree(dest)
                    dest = final_dest
                elif kind == "auto":
                    final_dest = self.plugins_dir / inner.name
                    if final_dest.exists():
                        shutil.rmtree(final_dest)
                    shutil.move(str(inner), str(final_dest))
                    shutil.rmtree(dest)
                    dest = final_dest
            self.reload()
            return {"ok": True, "imported": str(dest)}

        if src.is_file() and src.suffix.lower() == ".md":
            dest = self.skills_dir / (src.parent.name if src.name.upper() == "SKILL.MD" else src.stem)
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / "SKILL.md")
            self.reload()
            return {"ok": True, "imported": str(dest)}

        if src.is_dir():
            is_skill = kind == "skill" or (kind == "auto" and (src / "SKILL.md").exists())
            dest_root = self.skills_dir if is_skill else self.plugins_dir
            dest = dest_root / src.name
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(src, dest)
            self.reload()
            return {"ok": True, "imported": str(dest)}

        return {"ok": False, "error": "Formato non supportato. Usa una cartella, un file .md o un archivio .zip."}

    def remove(self, item_type: str, item_id: str) -> bool:
        if item_type == "skill" and item_id in self.skills:
            p = self.skills[item_id].path
            target_dir = p.parent if p.name.upper() == "SKILL.MD" and p.parent.parent == self.skills_dir else p
            if target_dir.is_dir() and target_dir.parent == self.skills_dir:
                shutil.rmtree(target_dir)
            elif target_dir.is_file() and target_dir.parent == self.skills_dir:
                target_dir.unlink()
            else:
                return False
            self.set_skill_enabled(item_id, False)
            self.reload()
            return True

        if item_type == "plugin" and item_id in self.plugins:
            target_dir = self.plugins[item_id].path
            if target_dir.is_dir() and target_dir.parent == self.plugins_dir:
                shutil.rmtree(target_dir)
                self.set_plugin_enabled(item_id, True)
                self.reload()
                return True
        return False

    def summary(self) -> dict[str, Any]:
        return {
            "skills": [
                {
                    "id": s.id,
                    "name": s.name,
                    "description": s.description,
                    "source": s.source,
                    "enabled": s.enabled,
                }
                for s in sorted(self.skills.values(), key=lambda x: x.name.lower())
            ],
            "plugins": [
                {
                    "id": p.id,
                    "name": p.name,
                    "description": p.description,
                    "kind": p.kind,
                    "enabled": p.enabled,
                    "tools": [s["function"]["name"] for s in p.tool_schemas if "function" in s],
                    "bundled_skills": p.bundled_skills,
                    "mcp_servers": p.mcp_servers,
                }
                for p in sorted(self.plugins.values(), key=lambda x: x.name.lower())
            ],
        }
