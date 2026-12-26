from __future__ import annotations

import difflib
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class FileCheckpoint:
    id: str
    path: Path
    existed: bool
    previous_content: str
    diff: str
    created_at: int
    undone: bool = False


class CheckpointManager:
    """Stores pre-edit file snapshots and unified diffs for 1-click Undo."""

    def __init__(self, max_items: int = 50) -> None:
        self.max_items = max_items
        self._items: dict[str, FileCheckpoint] = {}
        self._order: list[str] = []

    def capture_before(self, path: Path) -> tuple[bool, str]:
        if path.exists() and path.is_file():
            try:
                return True, path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return True, ""
        return False, ""

    def record_after(
        self,
        path: Path,
        existed: bool,
        previous_content: str,
        workspace: Path | None = None,
    ) -> dict[str, Any] | None:
        if path.exists() and path.is_file():
            try:
                new_content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return None
        else:
            new_content = ""

        if existed and previous_content == new_content:
            return None

        try:
            display = str(path.relative_to(workspace)) if workspace and path.is_relative_to(workspace) else str(path)
        except Exception:
            display = str(path)

        diff_lines = list(
            difflib.unified_diff(
                previous_content.splitlines(),
                new_content.splitlines(),
                fromfile=f"a/{display}" if existed else "/dev/null",
                tofile=f"b/{display}",
                lineterm="",
            )
        )
        diff_text = "\n".join(diff_lines)
        if len(diff_text) > 8000:
            diff_text = diff_text[:8000] + "\n... (diff troncato)"

        cid = uuid.uuid4().hex[:10]
        cp = FileCheckpoint(
            id=cid,
            path=path.resolve(),
            existed=existed,
            previous_content=previous_content,
            diff=diff_text,
            created_at=int(time.time()),
        )
        self._items[cid] = cp
        self._order.append(cid)
        while len(self._order) > self.max_items:
            oldest = self._order.pop(0)
            self._items.pop(oldest, None)

        return {
            "id": cid,
            "path": str(path),
            "display_path": display,
            "created": not existed,
            "diff": diff_text,
        }

    def undo(self, checkpoint_id: str) -> dict[str, Any]:
        cp = self._items.get(checkpoint_id)
        if cp is None:
            return {"ok": False, "error": "Checkpoint non trovato."}
        if cp.undone:
            return {"ok": False, "error": "Modifica già annullata."}

        try:
            if cp.existed:
                cp.path.parent.mkdir(parents=True, exist_ok=True)
                cp.path.write_text(cp.previous_content, encoding="utf-8")
            else:
                if cp.path.exists():
                    cp.path.unlink()
            cp.undone = True
            return {"ok": True, "path": str(cp.path), "restored": cp.existed}
        except OSError as exc:
            return {"ok": False, "error": f"Errore ripristino: {exc}"}
