from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any


def _workspace_key(workspace: Path) -> str:
    norm = str(workspace.resolve()).lower()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:12]


class MemoryManager:
    """Persistent global + per-project memory with auto-improve lessons."""

    def __init__(self, root_dir: Path) -> None:
        self.memory_dir = root_dir.resolve() / "memory"
        self.projects_dir = self.memory_dir / "projects"
        self.global_file = self.memory_dir / "global_memory.json"
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.global_data = self._load_json(self.global_file, {"lessons": []})

    def _load_json(self, path: Path, default: dict[str, Any]) -> dict[str, Any]:
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return json.loads(json.dumps(default))

    def _save_json(self, path: Path, data: dict[str, Any]) -> None:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def _project_path(self, workspace: Path) -> Path:
        return self.projects_dir / f"{_workspace_key(workspace)}.json"

    def get_project(self, workspace: Path) -> dict[str, Any]:
        p = self._project_path(workspace)
        return self._load_json(
            p,
            {
                "workspace": str(workspace.resolve()),
                "lessons": [],
                "approved_plan": None,
                "updated_at": 0,
            },
        )

    def add_lesson(self, text: str, scope: str = "global", workspace: Path | None = None, source: str = "auto") -> bool:
        clean = " ".join(text.strip().split())
        if not clean or len(clean) < 6:
            return False
        norm = clean.lower()

        if scope == "project" and workspace is not None:
            proj = self.get_project(workspace)
            lessons = proj.setdefault("lessons", [])
            if any(str(x.get("text", "")).lower() == norm for x in lessons):
                return False
            lessons.append({"text": clean[:300], "source": source, "ts": int(time.time())})
            proj["lessons"] = lessons[-50:]
            proj["updated_at"] = int(time.time())
            self._save_json(self._project_path(workspace), proj)
            return True

        lessons = self.global_data.setdefault("lessons", [])
        if any(str(x.get("text", "")).lower() == norm for x in lessons):
            return False
        lessons.append({"text": clean[:300], "source": source, "ts": int(time.time())})
        self.global_data["lessons"] = lessons[-80:]
        self._save_json(self.global_file, self.global_data)
        return True

    def save_approved_plan(self, workspace: Path, title: str, summary: str, steps: list[str]) -> None:
        proj = self.get_project(workspace)
        proj["approved_plan"] = {
            "title": title,
            "summary": summary,
            "steps": steps,
            "approved_at": int(time.time()),
        }
        proj["updated_at"] = int(time.time())
        self._save_json(self._project_path(workspace), proj)

    def delete_lesson(self, scope: str, index: int, workspace: Path | None = None) -> bool:
        if scope == "project" and workspace is not None:
            proj = self.get_project(workspace)
            lessons = proj.get("lessons", [])
            if 0 <= index < len(lessons):
                lessons.pop(index)
                self._save_json(self._project_path(workspace), proj)
                return True
            return False

        lessons = self.global_data.get("lessons", [])
        if 0 <= index < len(lessons):
            lessons.pop(index)
            self._save_json(self.global_file, self.global_data)
            return True
        return False

    def recall(self, query: str = "", workspace: Path | None = None) -> str:
        q = query.strip().lower()
        results: list[str] = []

        if workspace is not None:
            proj = self.get_project(workspace)
            plan = proj.get("approved_plan")
            if plan and (not q or q in str(plan).lower()):
                results.append(f"[Project Plan] {plan.get('title')}: {plan.get('summary')}")
            for item in proj.get("lessons", []):
                t = str(item.get("text", ""))
                if not q or q in t.lower():
                    results.append(f"[Project] {t}")

        for item in self.global_data.get("lessons", []):
            t = str(item.get("text", ""))
            if not q or q in t.lower():
                results.append(f"[Global] {t}")

        return "\n".join(results[-25:]) if results else "No matching memories yet."

    def build_memory_prompt(self, workspace: Path) -> str:
        proj = self.get_project(workspace)
        proj_lessons = proj.get("lessons", [])[-12:]
        all_global = self.global_data.get("lessons", [])
        # Prioritize explicit user/agent/mentor memories (newest first) so they are never drowned out by auto-improve notes
        explicit_global = [x for x in all_global if x.get("source") != "auto-improve"][-25:]
        auto_global = [x for x in all_global if x.get("source") == "auto-improve"][-6:]
        glob_lessons = list(reversed(explicit_global)) + list(reversed(auto_global))
        plan = proj.get("approved_plan")

        if not proj_lessons and not glob_lessons and not plan:
            return ""

        lines = ["\n\nPersistent Memory (ALWAYS follow these user rules and learned lessons):"]
        if plan:
            lines.append(f"- Approved Project Plan: {plan.get('title')} — {plan.get('summary')}")
        if glob_lessons:
            lines.append("Global memory (explicit user rules & persistent facts):")
            for item in glob_lessons:
                lines.append(f"  - {item.get('text')}")
        if proj_lessons:
            lines.append("Project-specific lessons:")
            for item in reversed(proj_lessons):
                lines.append(f"  - {item.get('text')}")

        out: list[str] = []
        total_chars = 0
        budget = 8000
        for line in lines:
            if total_chars + len(line) + 1 > budget:
                break
            out.append(line)
            total_chars += len(line) + 1
        return "\n".join(out)

    def summary(self, workspace: Path) -> dict[str, Any]:
        proj = self.get_project(workspace)
        return {
            "global_lessons": self.global_data.get("lessons", []),
            "project_lessons": proj.get("lessons", []),
            "approved_plan": proj.get("approved_plan"),
            "workspace": str(workspace.resolve()),
        }
