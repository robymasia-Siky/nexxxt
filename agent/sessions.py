from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any


class SessionManager:
    """Persists multi-chat conversations to disk in sessions/*.json."""

    def __init__(self, root_dir: Path) -> None:
        self.sessions_dir = root_dir.resolve() / "sessions"
        self.sessions_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, session_id: str) -> Path:
        safe = "".join(ch for ch in session_id if ch.isalnum() or ch in ("-", "_"))
        return self.sessions_dir / f"{safe}.json"

    def create(self, workspace: Path, title: str = "Nuova chat") -> dict[str, Any]:
        sid = uuid.uuid4().hex[:10]
        now = int(time.time())
        data: dict[str, Any] = {
            "id": sid,
            "title": title,
            "workspace": str(workspace.resolve()),
            "created_at": now,
            "updated_at": now,
            "messages": [],
            "ui_messages": [],
            "plan": [],
        }
        self._path(sid).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return data

    def load(self, session_id: str) -> dict[str, Any] | None:
        p = self._path(session_id)
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    def save(
        self,
        session_id: str,
        workspace: Path,
        messages: list[dict[str, Any]],
        ui_messages: list[dict[str, Any]],
        plan: list[dict[str, str]],
        title: str | None = None,
    ) -> dict[str, Any]:
        existing = self.load(session_id) or self.create(workspace)
        if title:
            existing["title"] = title[:60]
        elif existing.get("title") == "Nuova chat":
            for m in ui_messages:
                if m.get("role") == "user" and m.get("text"):
                    existing["title"] = str(m["text"]).strip().replace("\n", " ")[:48]
                    break
        existing["workspace"] = str(workspace.resolve())
        existing["updated_at"] = int(time.time())
        # Save non-system messages only (system prompt is rebuilt dynamically)
        existing["messages"] = [m for m in messages if m.get("role") != "system"][-80:]
        existing["ui_messages"] = ui_messages[-120:]
        existing["plan"] = plan
        self._path(session_id).write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
        return existing

    def delete(self, session_id: str) -> bool:
        p = self._path(session_id)
        if p.exists():
            p.unlink()
            return True
        return False

    def list_sessions(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for p in self.sessions_dir.glob("*.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                items.append(
                    {
                        "id": data.get("id", p.stem),
                        "title": data.get("title", "Chat"),
                        "workspace": data.get("workspace", ""),
                        "updated_at": data.get("updated_at", 0),
                        "count": len(data.get("ui_messages", [])),
                    }
                )
            except Exception:
                continue
        items.sort(key=lambda x: x["updated_at"], reverse=True)
        return items[:30]
