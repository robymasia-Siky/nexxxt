from __future__ import annotations

import argparse
import asyncio
import json
import mimetypes
import os
import shutil
import subprocess
import threading
import uuid
import zipfile
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agent.checkpoints import CheckpointManager
from agent.config import AgentConfig
from agent.core import CodingAgent
from agent.extensions import ExtensionManager
from agent.github_installer import install_github_repo, search_github_repos
from agent.mcp_client import MCPManager
from agent.memory import MemoryManager
from agent.sessions import SessionManager
from agent.updater import (
    apply_update,
    check_for_updates,
    get_setup_diagnostics,
    get_user_profile,
    restart_current_process,
    save_user_profile,
)

STATIC_DIR = Path(__file__).parent / "static"


class ConfigUpdate(BaseModel):
    workspace: str | None = None
    auto_approve: bool | None = None
    model: str | None = None
    image_model: str | None = None


class ExtensionImport(BaseModel):
    path: str
    kind: str = "auto"


class SetupProfileRequest(BaseModel):
    user_name: str | None = None
    onboarding_completed: bool | None = None


class UpdateRequest(BaseModel):
    repo: str | None = None
    branch: str | None = None


class ExtensionToggle(BaseModel):
    item_type: str  # "skill" | "plugin"
    id: str
    enabled: bool


class ExtensionRemove(BaseModel):
    item_type: str
    id: str


class TTSRequest(BaseModel):
    text: str
    voice: str = "kokoro:if_sara"
    rate: str = "+0%"
    speed: float = 0.78


class GitHubSearchRequest(BaseModel):
    query: str = ""
    category: str = "all"


class GitHubInstallRequest(BaseModel):
    repo: str


class HFImageDownloadRequest(BaseModel):
    repo: str


class SaveFileAsRequest(BaseModel):
    path: str


class RemoveChatMediaRequest(BaseModel):
    path: str


class MemoryAddRequest(BaseModel):
    lesson: str
    scope: str = "global"


class MemoryDeleteRequest(BaseModel):
    scope: str
    index: int


class SessionIdRequest(BaseModel):
    session_id: str


class UndoRequest(BaseModel):
    checkpoint_id: str


class LiveStartRequest(BaseModel):
    tiktok_username: str = ""
    telegram_bot_token: str = ""
    cooldown_seconds: float = 4.0
    persona_prompt: str = ""
    telegram_reply_back: bool = True
    euler_api_key: str = ""


class LiveTestMessageRequest(BaseModel):
    platform: str = "tiktok"
    user: str = "Marco"
    text: str = "Ciao Sara! Come va la live oggi?"
    event_type: str = "chat"


class ApprovalWaiter:
    """Thread-safe bridge between CodingAgent's sync confirm_callback and WebSocket."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[str, tuple[threading.Event, list[Any]]] = {}

    def request(
        self,
        loop: asyncio.AbstractEventLoop,
        ws: WebSocket,
        name: str,
        args: dict[str, Any],
    ) -> tuple[bool, str]:
        req_id = uuid.uuid4().hex[:10]
        ev = threading.Event()
        holder: list[Any] = [False, ""]
        with self._lock:
            self._pending[req_id] = (ev, holder)

        asyncio.run_coroutine_threadsafe(
            ws.send_json({"type": "approval_request", "id": req_id, "name": name, "arguments": args}),
            loop,
        )
        ev.wait(timeout=300)
        with self._lock:
            self._pending.pop(req_id, None)
        return bool(holder[0]), str(holder[1] or "")

    def resolve(self, req_id: str, approved: bool, feedback: str = "") -> None:
        with self._lock:
            item = self._pending.get(req_id)
        if item is not None:
            ev, holder = item
            holder[0] = approved
            holder[1] = feedback
            ev.set()

    def cancel_all(self, feedback: str = "Interrotto dall'utente.") -> None:
        with self._lock:
            items = list(self._pending.values())
            self._pending.clear()
        for ev, holder in items:
            holder[0] = False
            holder[1] = feedback
            ev.set()


def create_app(initial_config: AgentConfig | None = None) -> FastAPI:
    app = FastAPI(title="nexxxt")
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    config = initial_config or AgentConfig()
    root_dir = Path(__file__).parent.parent
    settings_file = root_dir / ".nexxxt_settings.json"
    if initial_config is None and settings_file.is_file():
        try:
            saved_cfg = json.loads(settings_file.read_text(encoding="utf-8-sig"))
            if isinstance(saved_cfg, dict) and saved_cfg.get("image_model"):
                config.image_model = str(saved_cfg["image_model"])
                os.environ["QWEN_IMAGE_MODEL"] = config.image_model
        except Exception:
            pass

    def _save_settings() -> None:
        try:
            settings_file.write_text(
                json.dumps({"image_model": config.image_model}, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass
    extensions = ExtensionManager(root_dir=root_dir)
    mcp_manager = MCPManager(config_path=root_dir / "mcp_servers.json")
    memory = MemoryManager(root_dir=root_dir)
    sessions = SessionManager(root_dir=root_dir)
    checkpoints = CheckpointManager()
    approval_waiter = ApprovalWaiter()
    existing_sessions = sessions.list_sessions()
    active_sid = existing_sessions[0]["id"] if existing_sessions else sessions.create(config.workspace)["id"]
    state: dict[str, Any] = {
        "agent": None,
        "session_id": active_sid,
        "ui_messages": (sessions.load(active_sid) or {}).get("ui_messages", []),
    }

    def get_agent(ws: WebSocket | None = None, loop: asyncio.AbstractEventLoop | None = None) -> CodingAgent:
        def on_event(kind: str, data: Any) -> None:
            if kind == "error":
                try:
                    err_log = root_dir / "logs" / "nexxxt_errors.log"
                    err_log.parent.mkdir(parents=True, exist_ok=True)
                    with err_log.open("a", encoding="utf-8") as fh:
                        fh.write(f"[{__import__('time').strftime('%Y-%m-%d %H:%M:%S')}] {data}\n")
                except OSError:
                    pass
            if kind == "tool_result" and isinstance(data, dict) and data.get("name") in {"generate_image", "generate_video", "run_comfyui_workflow"}:
                out_str = str(data.get("output", ""))
                if "saved to:" in out_str:
                    media_p = out_str.split("saved to:", 1)[1].strip().splitlines()[0].strip()
                    if media_p:
                        is_vid = data.get("name") == "generate_video" or media_p.lower().endswith((".mp4", ".webm"))
                        tag = "NEXXXT_VIDEO" if is_vid else "NEXXXT_IMAGE"
                        state["ui_messages"].append({"role": "assistant", "text": f"[[{tag}:{media_p}]]"})
                        _persist_session()
            if ws is not None and loop is not None:
                asyncio.run_coroutine_threadsafe(
                    ws.send_json({"type": kind, "data": data}),
                    loop,
                )
                if kind == "tool_call" and isinstance(data, dict) and data.get("name") == "update_plan":
                    asyncio.run_coroutine_threadsafe(
                        ws.send_json({"type": "plan_update", "data": data["arguments"].get("steps", [])}),
                        loop,
                    )

        def confirm_cb(name: str, args: dict[str, Any]) -> tuple[bool, str]:
            if ws is None or loop is None:
                return False, ""
            return approval_waiter.request(loop, ws, name, args)

        if state["agent"] is None:
            agent = CodingAgent(
                config=config,
                on_event=on_event,
                confirm_callback=confirm_cb,
                extensions=extensions,
                mcp=mcp_manager,
                memory=memory,
                checkpoints=checkpoints,
            )
            saved = sessions.load(state["session_id"])
            if saved and saved.get("messages"):
                agent.messages = [agent._build_system_message()] + saved["messages"]
            if saved and saved.get("plan"):
                agent.plan_state.update(saved["plan"])
            state["agent"] = agent
        else:
            state["agent"].on_event = on_event
            state["agent"].confirm_callback = confirm_cb
            state["agent"].registry.confirm_callback = confirm_cb
            state["agent"].registry.on_event = on_event
            state["agent"].extensions = extensions
            state["agent"].registry.extensions = extensions
            state["agent"].mcp = mcp_manager
            state["agent"].registry.mcp = mcp_manager
            state["agent"].memory = memory
            state["agent"].registry.memory = memory
            state["agent"].checkpoints = checkpoints
            state["agent"].registry.checkpoints = checkpoints
        return state["agent"]

    def _persist_session() -> None:
        agent = state["agent"]
        if agent is None:
            return
        sessions.save(
            session_id=state["session_id"],
            workspace=config.workspace,
            messages=agent.messages,
            ui_messages=state["ui_messages"],
            plan=agent.plan_state.steps,
        )

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "index.html",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
        )

    @app.get("/api/workspace-file")
    async def serve_workspace_file(path: str, download: bool = False) -> Response:
        target = Path(path)
        if not target.is_absolute():
            target = (config.workspace / target).resolve()
        else:
            target = target.resolve()
        if not target.is_file() or target.suffix.lower() not in {
            ".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif", ".mp4", ".webm", ".mov", ".wav", ".mp3"
        }:
            return Response(status_code=404)
        if download:
            return FileResponse(target, filename=target.name)
        return FileResponse(target)

    @app.post("/api/chat/remove-media")
    async def remove_chat_media(body: RemoveChatMediaRequest) -> dict[str, Any]:
        target_p = (body.path or "").strip()
        if not target_p:
            return {"ok": False}
        norm = target_p.replace("\\", "/").lower()
        new_msgs = []
        removed = 0
        for m in state["ui_messages"]:
            txt = str(m.get("text", ""))
            txt_norm = txt.replace("\\", "/").lower()
            if (f"[[nexxxt_image:{norm}]]" in txt_norm) or (f"[[nexxxt_video:{norm}]]" in txt_norm):
                removed += 1
                continue
            new_msgs.append(m)
        state["ui_messages"] = new_msgs
        _persist_session()
        return {"ok": True, "removed": removed}

    @app.post("/api/save-file-as")
    async def save_file_as(body: SaveFileAsRequest) -> dict[str, Any]:
        import shutil

        src = Path(body.path)
        if not src.is_absolute():
            src = (config.workspace / src).resolve()
        else:
            src = src.resolve()
        if not src.is_file():
            return {"ok": False, "error": f"File non trovato: {src}"}

        def _pick_dest() -> str:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            chosen = filedialog.asksaveasfilename(
                initialdir=str(src.parent),
                initialfile=src.name,
                defaultextension=src.suffix or ".png",
                filetypes=[("Immagine", "*.png;*.jpg;*.jpeg;*.webp;*.svg;*.gif"), ("Tutti i file", "*.*")],
            )
            root.destroy()
            return chosen or ""

        try:
            dest_str = await asyncio.to_thread(_pick_dest)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if not dest_str:
            return {"ok": False, "cancelled": True}
        dest = Path(dest_str).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        return {"ok": True, "saved_to": str(dest)}

    def _read_image_gen_status() -> dict[str, Any]:
        default_state: dict[str, Any] = {
            "online": False,
            "running": False,
            "phase": "idle",
            "percent": 0,
            "step": 0,
            "total_steps": 0,
            "message": "Pronto",
        }
        status_file = root_dir / "logs" / "image_gen_status.json"
        if status_file.is_file():
            try:
                data = json.loads(status_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    default_state.update(data)
            except Exception:
                pass
        return default_state

    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        strata_online = False
        strata_models: list[str] = []
        image_gen = _read_image_gen_status()
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                try:
                    resp = await client.get(f"{config.base_url.rstrip('/')}/models")
                    if resp.status_code == 200:
                        strata_online = True
                        strata_models = [m.get("id", "") for m in resp.json().get("data", [])]
                except Exception:
                    pass
                # Also probe ComfyUI live queue if not already marked done/idle
                if image_gen.get("running") or image_gen.get("online"):
                    try:
                        c_resp = await client.get("http://127.0.0.1:8188/queue", timeout=0.5)
                        if c_resp.status_code == 200:
                            image_gen["online"] = True
                    except Exception:
                        pass
        except Exception:
            pass

        agent = state["agent"]
        plan = agent.plan_state.steps if agent else []
        token_usage = (
            agent.get_token_usage()
            if agent
            else {"used": 0, "limit": config.context_limit, "trigger": int(config.context_limit * config.compact_threshold), "percent": 0}
        )
        return {
            "strata_online": strata_online,
            "strata_models": strata_models,
            "image_gen": image_gen,
            "user_name": get_user_profile(root_dir).get("user_name", ""),
            "base_url": config.base_url,
            "model": config.model,
            "image_model": config.image_model,
            "workspace": str(config.workspace),
            "auto_approve": config.auto_approve,
            "plan": plan,
            "token_usage": token_usage,
        }

    def _apply_workspace(target: Path) -> None:
        config.workspace = target
        if state["agent"] is not None:
            state["agent"].config.workspace = target
            state["agent"].registry.config.workspace = target
            state["agent"].reset()
        _persist_session()

    @app.post("/api/config")
    async def update_config(body: ConfigUpdate) -> dict[str, Any]:
        if body.workspace is not None:
            target = Path(body.workspace).expanduser().resolve()
            if not target.exists() or not target.is_dir():
                return {"ok": False, "error": f"Cartella non trovata: {target}"}
            _apply_workspace(target)
        if body.auto_approve is not None:
            config.auto_approve = body.auto_approve
        if body.model is not None and body.model.strip():
            config.model = body.model.strip()
        if body.image_model is not None and body.image_model.strip():
            cleaned = body.image_model.strip().removeprefix("https://huggingface.co/").removeprefix("http://huggingface.co/").strip("/")
            parts = cleaned.split("/")
            if len(parts) >= 2:
                cleaned = f"{parts[0]}/{parts[1]}"
            config.image_model = cleaned
            os.environ["QWEN_IMAGE_MODEL"] = cleaned
            if state["agent"] is not None:
                state["agent"].config.image_model = cleaned
                state["agent"].registry.config.image_model = cleaned
            _save_settings()
        return {
            "ok": True,
            "workspace": str(config.workspace),
            "auto_approve": config.auto_approve,
            "model": config.model,
            "image_model": config.image_model,
        }

    @app.get("/api/hf/image-models")
    async def search_hf_image_models(query: str = "Qwen-Image", limit: int = 12) -> dict[str, Any]:
        q = (query or "Qwen-Image").strip()
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                r = await client.get(
                    "https://huggingface.co/api/models",
                    params={
                        "search": q,
                        "sort": "downloads",
                        "direction": "-1",
                        "limit": max(1, min(limit, 25)),
                    },
                    headers={"User-Agent": "nexxxt/0.1"},
                )
                r.raise_for_status()
                raw = r.json()
            items = [
                {
                    "id": it.get("id", ""),
                    "downloads": it.get("downloads", 0),
                    "likes": it.get("likes", 0),
                    "pipeline_tag": it.get("pipeline_tag", ""),
                    "url": f"https://huggingface.co/{it.get('id', '')}",
                }
                for it in raw
                if it.get("id")
            ]
            return {"ok": True, "items": items}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "items": []}

    def _get_image_plugin_module() -> Any:
        import importlib.util
        import sys

        cached = sys.modules.get("nexxxt_qi21_dl")
        if cached is not None:
            return cached
        plugin_tools = root_dir / "plugins" / "qwen-image-21" / "tools.py"
        if not plugin_tools.is_file():
            return None
        spec = importlib.util.spec_from_file_location("nexxxt_qi21_dl", plugin_tools)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules["nexxxt_qi21_dl"] = mod
        spec.loader.exec_module(mod)
        return mod

    @app.post("/api/hf/image-models/download")
    async def download_hf_image_model_route(body: HFImageDownloadRequest) -> dict[str, Any]:
        mod = _get_image_plugin_module()
        if mod is None:
            return {"ok": False, "error": "Plugin qwen-image-21 non trovato."}
        res = mod.start_hf_image_download(body.repo)
        return {**res, "image_model": config.image_model}

    @app.post("/api/hf/video-models/download")
    async def download_wan_video_models_route() -> dict[str, Any]:
        mod = _get_image_plugin_module()
        if mod is None or not hasattr(mod, "start_wan_video_download"):
            return {"ok": False, "error": "Plugin qwen-image-21 non trovato."}
        return mod.start_wan_video_download()

    @app.get("/api/hf/image-models/download/status")
    async def download_hf_image_model_status_route() -> dict[str, Any]:
        mod = _get_image_plugin_module()
        if mod is None:
            return {"running": False, "done": False, "ok": False, "error": "Plugin non trovato."}
        st = mod.get_hf_image_download_status()
        if st.get("done") and st.get("ok") and st.get("repo") and st.get("kind") != "comfyui-video":
            repo_clean = str(st["repo"])
            if config.image_model != repo_clean:
                config.image_model = repo_clean
                os.environ["QWEN_IMAGE_MODEL"] = repo_clean
                if state["agent"] is not None:
                    state["agent"].config.image_model = repo_clean
                    state["agent"].registry.config.image_model = repo_clean
                _save_settings()
        return {**st, "image_model": config.image_model}

    @app.post("/api/browse")
    async def browse_folder() -> dict[str, Any]:
        def _pick() -> str:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            chosen = filedialog.askdirectory(initialdir=str(config.workspace))
            root.destroy()
            return chosen or ""

        try:
            chosen = await asyncio.to_thread(_pick)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if not chosen:
            return {"ok": False, "cancelled": True}
        target = Path(chosen).resolve()
        _apply_workspace(target)
        return {"ok": True, "workspace": str(config.workspace)}

    @app.post("/api/reset")
    async def reset_chat() -> dict[str, Any]:
        new_s = sessions.create(config.workspace)
        state["session_id"] = new_s["id"]
        state["ui_messages"] = []
        if state["agent"] is not None:
            state["agent"].reset()
        return {"ok": True, "session_id": new_s["id"], "sessions": sessions.list_sessions()}

    @app.get("/api/sessions")
    async def get_sessions() -> dict[str, Any]:
        current = sessions.load(state["session_id"]) or {"ui_messages": [], "plan": []}
        return {
            "active_id": state["session_id"],
            "sessions": sessions.list_sessions(),
            "active_ui_messages": current.get("ui_messages", []),
            "active_plan": current.get("plan", []),
        }

    @app.post("/api/sessions/new")
    async def new_session() -> dict[str, Any]:
        new_s = sessions.create(config.workspace)
        state["session_id"] = new_s["id"]
        state["ui_messages"] = []
        if state["agent"] is not None:
            state["agent"].reset()
        return {"ok": True, "active_id": new_s["id"], "sessions": sessions.list_sessions()}

    @app.post("/api/sessions/load")
    async def load_session(body: SessionIdRequest) -> dict[str, Any]:
        loaded = sessions.load(body.session_id)
        if loaded is None:
            return {"ok": False, "error": "Sessione non trovata."}
        state["session_id"] = loaded["id"]
        state["ui_messages"] = loaded.get("ui_messages", [])
        if loaded.get("workspace") and Path(loaded["workspace"]).is_dir():
            config.workspace = Path(loaded["workspace"]).resolve()
        if state["agent"] is not None:
            state["agent"].reset()
            if loaded.get("messages"):
                state["agent"].messages = [state["agent"]._build_system_message()] + loaded["messages"]
            if loaded.get("plan"):
                state["agent"].plan_state.update(loaded["plan"])
        return {
            "ok": True,
            "active_id": loaded["id"],
            "workspace": str(config.workspace),
            "ui_messages": state["ui_messages"],
            "plan": loaded.get("plan", []),
            "sessions": sessions.list_sessions(),
        }

    @app.post("/api/sessions/delete")
    async def delete_session(body: SessionIdRequest) -> dict[str, Any]:
        sessions.delete(body.session_id)
        if body.session_id == state["session_id"]:
            remaining = sessions.list_sessions()
            if remaining:
                state["session_id"] = remaining[0]["id"]
                loaded = sessions.load(state["session_id"]) or {}
                state["ui_messages"] = loaded.get("ui_messages", [])
            else:
                fresh = sessions.create(config.workspace)
                state["session_id"] = fresh["id"]
                state["ui_messages"] = []
            if state["agent"] is not None:
                state["agent"].reset()
        return {"ok": True, "active_id": state["session_id"], "sessions": sessions.list_sessions()}

    @app.post("/api/stop")
    async def stop_generation() -> dict[str, Any]:
        approval_waiter.cancel_all()
        if state["agent"] is not None:
            state["agent"].request_stop()
        return {"ok": True}

    @app.post("/api/checkpoints/undo")
    async def undo_checkpoint(body: UndoRequest) -> dict[str, Any]:
        return checkpoints.undo(body.checkpoint_id)

    @app.post("/api/compact")
    async def compact_chat() -> dict[str, Any]:
        agent = state["agent"]
        if agent is None:
            return {"ok": True, "compacted": False, "before": 0, "after": 0, "limit": config.context_limit}
        result = await asyncio.to_thread(agent.compact, True)
        return {"ok": True, **result, "token_usage": agent.get_token_usage()}

    @app.post("/api/upload")
    async def upload_chat_file(file: UploadFile = File(...)) -> dict[str, Any]:
        uploads_dir = config.workspace / ".nexxxt_uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(file.filename or "file.bin").name
        dest = uploads_dir / safe_name
        data = await file.read()
        dest.write_bytes(data)

        size = len(data)
        mime, _ = mimetypes.guess_type(safe_name)
        suffix = dest.suffix.lower()
        preview = ""
        kind = "binary"

        if suffix == ".pdf":
            kind = "pdf"
            try:
                from pypdf import PdfReader

                reader = PdfReader(str(dest))
                pages: list[str] = []
                for idx, page in enumerate(reader.pages[:25], start=1):
                    txt = (page.extract_text() or "").strip()
                    if txt:
                        pages.append(f"[Page {idx}]\n{txt}")
                preview = "\n\n".join(pages)[:12000]
                if not preview:
                    preview = "(PDF without extractable text — may be scanned images.)"
            except Exception as exc:
                preview = f"(Could not extract PDF text: {exc})"
        elif suffix == ".zip":
            kind = "zip"
            try:
                with zipfile.ZipFile(dest, "r") as zf:
                    names = zf.namelist()[:100]
                preview = "Archive contents:\n" + "\n".join(f"- {n}" for n in names)
            except Exception as exc:
                preview = f"(Could not read zip: {exc})"
        elif suffix in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
            kind = "image"
            try:
                from PIL import Image

                with Image.open(dest) as img:
                    preview = f"Image dimensions: {img.size[0]}x{img.size[1]}, mode: {img.mode}, format: {img.format}"
            except Exception:
                preview = f"Image file ({size} bytes)."
        else:
            # Try decoding as text/code/log/csv/json/etc.
            if b"\x00" not in data[:4096]:
                kind = "text"
                try:
                    decoded = data.decode("utf-8", errors="replace")
                    if len(decoded) > 12000:
                        preview = decoded[:12000] + "\n... (truncated; use read_file with line ranges for more)"
                    else:
                        preview = decoded
                except Exception:
                    kind = "binary"

        return {
            "ok": True,
            "name": safe_name,
            "path": str(dest),
            "size": size,
            "mime": mime or "application/octet-stream",
            "kind": kind,
            "preview": preview,
        }

    @app.post("/api/tts")
    async def synthesize_speech(body: TTSRequest) -> Response:
        text = (body.text or "").strip()
        if not text:
            return Response(content=b"", media_type="audio/wav", status_code=400)
        voice = (body.voice or "kokoro:if_sara").strip()
        from agent.tts_local import is_local_voice, synthesize_local_wav

        if is_local_voice(voice):
            wav_bytes = await asyncio.to_thread(synthesize_local_wav, text[:4000], voice, speed=body.speed)
            return Response(content=wav_bytes, media_type="audio/wav")

        import edge_tts

        communicate = edge_tts.Communicate(text=text[:4000], voice=voice, rate=body.rate or "+0%")
        chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                chunks.append(chunk["data"])
        return Response(content=b"".join(chunks), media_type="audio/mpeg")

    @app.get("/api/extensions")
    async def list_extensions() -> dict[str, Any]:
        return extensions.summary()

    @app.get("/api/mcp")
    async def list_mcp() -> dict[str, Any]:
        return mcp_manager.summary()

    @app.get("/api/memory")
    async def get_memory() -> dict[str, Any]:
        return memory.summary(config.workspace)

    @app.post("/api/memory/add")
    async def add_memory(body: MemoryAddRequest) -> dict[str, Any]:
        ok = memory.add_lesson(body.lesson, scope=body.scope, workspace=config.workspace, source="user")
        if state["agent"] is not None:
            state["agent"].refresh_system_prompt()
        return {"ok": ok, **memory.summary(config.workspace)}

    @app.post("/api/memory/delete")
    async def delete_memory(body: MemoryDeleteRequest) -> dict[str, Any]:
        ok = memory.delete_lesson(body.scope, body.index, workspace=config.workspace)
        if state["agent"] is not None:
            state["agent"].refresh_system_prompt()
        return {"ok": ok, **memory.summary(config.workspace)}

    @app.post("/api/github/search")
    async def github_search(body: GitHubSearchRequest) -> dict[str, Any]:
        return await asyncio.to_thread(search_github_repos, body.query, body.category, 8)

    @app.post("/api/github/install")
    async def github_install(body: GitHubInstallRequest) -> dict[str, Any]:
        result = await asyncio.to_thread(
            install_github_repo,
            body.repo,
            extensions.skills_dir,
            extensions.plugins_dir,
            root_dir / "mcp_servers.json",
        )
        if result.get("ok"):
            extensions.reload()
            if result.get("installed_mcps"):
                await asyncio.to_thread(mcp_manager.reload)
            if state["agent"] is not None:
                state["agent"].refresh_system_prompt()
        return {**result, **extensions.summary(), "mcp": mcp_manager.summary()}

    @app.post("/api/extensions/import")
    async def import_extension(body: ExtensionImport) -> dict[str, Any]:
        result = extensions.import_path(Path(body.path), kind=body.kind)
        if state["agent"] is not None:
            state["agent"].refresh_system_prompt()
        return {**result, **extensions.summary()}

    @app.post("/api/extensions/browse")
    async def browse_extension() -> dict[str, Any]:
        def _pick() -> str:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            chosen = filedialog.askdirectory(initialdir=str(Path.home()))
            root.destroy()
            return chosen or ""

        try:
            chosen = await asyncio.to_thread(_pick)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if not chosen:
            return {"ok": False, "cancelled": True}
        result = extensions.import_path(Path(chosen), kind="auto")
        if state["agent"] is not None:
            state["agent"].refresh_system_prompt()
        return {**result, **extensions.summary()}

    @app.post("/api/extensions/upload")
    async def upload_extension(file: UploadFile = File(...)) -> dict[str, Any]:
        tmp_dir = extensions.root_dir / "logs" / "uploads"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        fname = Path(file.filename or "upload.zip").name
        tmp_path = tmp_dir / fname
        content = await file.read()
        tmp_path.write_bytes(content)
        result = extensions.import_path(tmp_path, kind="auto")
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        if state["agent"] is not None:
            state["agent"].refresh_system_prompt()
        return {**result, **extensions.summary()}

    @app.post("/api/extensions/toggle")
    async def toggle_extension(body: ExtensionToggle) -> dict[str, Any]:
        if body.item_type == "skill":
            ok = extensions.set_skill_enabled(body.id, body.enabled)
        elif body.item_type == "plugin":
            ok = extensions.set_plugin_enabled(body.id, body.enabled)
        else:
            ok = False
        if state["agent"] is not None:
            state["agent"].refresh_system_prompt()
        return {"ok": ok, **extensions.summary()}

    @app.post("/api/extensions/remove")
    async def remove_extension(body: ExtensionRemove) -> dict[str, Any]:
        ok = extensions.remove(body.item_type, body.id)
        if state["agent"] is not None:
            state["agent"].refresh_system_prompt()
        return {"ok": ok, **extensions.summary()}

    active_websockets: set[WebSocket] = set()
    setup_env_lock = threading.Lock()
    setup_env_state: dict[str, Any] = {
        "running": False,
        "done": False,
        "ok": False,
        "log": [],
        "error": "",
    }

    def _run_setup_env_worker() -> None:
        is_win = os.name == "nt"
        script = root_dir / "plugins" / "qwen-image-21" / ("setup_env.ps1" if is_win else "setup_env.sh")
        with setup_env_lock:
            setup_env_state.update(running=True, done=False, ok=False, log=[f"Avvio {script.name}..."], error="")
        if not script.is_file():
            with setup_env_lock:
                setup_env_state.update(running=False, done=True, ok=False, error=f"{script.name} non trovato.")
            return
        try:
            cmd = (
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
                if is_win
                else ["bash", str(script)]
            )
            proc = subprocess.Popen(
                cmd,
                cwd=str(root_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if is_win else 0,
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                clean = line.rstrip("\r\n")
                if clean:
                    with setup_env_lock:
                        setup_env_state["log"].append(clean)
                        if len(setup_env_state["log"]) > 200:
                            setup_env_state["log"] = setup_env_state["log"][-200:]
            rc = proc.wait()
            with setup_env_lock:
                setup_env_state.update(
                    running=False,
                    done=True,
                    ok=(rc == 0),
                    error="" if rc == 0 else f"Script terminato con codice {rc}",
                )
        except Exception as exc:
            with setup_env_lock:
                setup_env_state.update(running=False, done=True, ok=False, error=str(exc))

    @app.get("/api/setup/status")
    async def setup_status() -> dict[str, Any]:
        strata_online = False
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                r = await client.get(f"{config.base_url.rstrip('/')}/models")
                strata_online = r.status_code == 200
        except Exception:
            pass
        diag = get_setup_diagnostics(root_dir, config, strata_online=strata_online)
        with setup_env_lock:
            env_install = {
                "running": setup_env_state["running"],
                "done": setup_env_state["done"],
                "ok": setup_env_state["ok"],
                "log": list(setup_env_state["log"][-40:]),
                "error": setup_env_state["error"],
            }
        return {**diag, "env_install": env_install}

    @app.post("/api/setup/install-image-env")
    async def setup_install_image_env() -> dict[str, Any]:
        with setup_env_lock:
            if setup_env_state["running"]:
                return {"ok": True, "already_running": True}
        t = threading.Thread(target=_run_setup_env_worker, daemon=True)
        t.start()
        return {"ok": True, "started": True}

    @app.post("/api/setup/start-strata")
    async def setup_start_strata() -> dict[str, Any]:
        start_script = root_dir / "start-strata.ps1"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if start_script.is_file():
            subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(start_script)],
                cwd=str(root_dir),
                creationflags=creationflags,
            )
            return {"ok": True, "started": True}
        strata_exe = shutil.which("strata") or str(Path(os.getenv("LOCALAPPDATA", "")) / "Strata" / "terminal" / "current" / "bin" / "strata.cmd")
        if Path(strata_exe).is_file() or shutil.which("strata"):
            subprocess.Popen([strata_exe, "serve"], cwd=str(root_dir), creationflags=creationflags)
            return {"ok": True, "started": True}
        return {"ok": False, "error": "Strata non trovato. Installa Strata prima di avviarlo."}

    @app.post("/api/setup/profile")
    async def setup_save_profile(body: SetupProfileRequest) -> dict[str, Any]:
        prof = save_user_profile(root_dir, user_name=body.user_name, onboarding_completed=body.onboarding_completed)
        if state["agent"] is not None:
            state["agent"].refresh_system_prompt()
        return {"ok": True, **prof}

    @app.get("/api/update/check")
    async def update_check(repo: str = "", branch: str = "") -> dict[str, Any]:
        return await asyncio.to_thread(
            check_for_updates,
            root_dir,
            repo or config.github_repo,
            branch or config.update_branch,
        )

    @app.post("/api/update/apply")
    async def update_apply(body: UpdateRequest) -> dict[str, Any]:
        return await asyncio.to_thread(
            apply_update,
            root_dir,
            (body.repo or config.github_repo),
            (body.branch or config.update_branch),
        )

    @app.post("/api/update/restart")
    async def update_restart() -> dict[str, Any]:
        def _delayed_restart() -> None:
            import time
            time.sleep(0.5)
            restart_current_process(root_dir)
        threading.Thread(target=_delayed_restart, daemon=True).start()
        return {"ok": True, "restarting": True}

    @app.on_event("startup")
    async def _start_update_watcher() -> None:
        async def _watch_updates() -> None:
            await asyncio.sleep(10)
            while True:
                try:
                    if active_websockets:
                        upd = await asyncio.to_thread(
                            check_for_updates,
                            root_dir,
                            config.github_repo,
                            config.update_branch,
                        )
                        if upd.get("ok") and upd.get("update_available"):
                            for sock in list(active_websockets):
                                try:
                                    await sock.send_json({"type": "update_available", "data": upd})
                                except Exception:
                                    active_websockets.discard(sock)
                except Exception:
                    pass
                await asyncio.sleep(120)
        asyncio.create_task(_watch_updates())

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        active_websockets.add(ws)
        loop = asyncio.get_running_loop()
        agent = get_agent(ws=ws, loop=loop)
        active_task: asyncio.Task[None] | None = None
        pending_queue: list[tuple[str, str]] = []

        async def _run_chat_task(user_text: str, display_text: str) -> None:
            nonlocal active_task
            next_item: tuple[str, str] | None = (user_text, display_text)
            while next_item is not None:
                cur_text, cur_display = next_item
                state["ui_messages"].append({"role": "user", "text": cur_display})
                await ws.send_json({"type": "run_start"})
                try:
                    reply = await asyncio.to_thread(agent.run, cur_text)
                    state["ui_messages"].append({"role": "assistant", "text": reply})
                    _persist_session()
                    await ws.send_json({"type": "sessions_updated", "data": sessions.list_sessions()})
                except Exception as exc:
                    await ws.send_json({"type": "error", "data": str(exc)})
                finally:
                    await ws.send_json({"type": "run_end"})
                next_item = pending_queue.pop(0) if pending_queue else None

        try:
            while True:
                payload = await ws.receive_json()
                msg_type = payload.get("type")
                if msg_type == "approval_response":
                    approval_waiter.resolve(
                        str(payload.get("id", "")),
                        bool(payload.get("approved", False)),
                        str(payload.get("feedback", "")),
                    )
                elif msg_type == "stop":
                    pending_queue.clear()
                    approval_waiter.cancel_all()
                    agent.request_stop()
                elif msg_type == "chat":
                    user_text = str(payload.get("message", "")).strip()
                    display_text = str(payload.get("display", user_text)).strip()
                    if not user_text:
                        continue
                    if active_task is None or active_task.done():
                        active_task = asyncio.create_task(_run_chat_task(user_text, display_text))
                    else:
                        # User wants to counter/steer immediately: interrupt current run and run this next
                        pending_queue.clear()
                        pending_queue.append((user_text, display_text))
                        approval_waiter.cancel_all()
                        agent.request_stop()
        except WebSocketDisconnect:
            active_websockets.discard(ws)
            approval_waiter.cancel_all()
            agent.request_stop()
        finally:
            active_websockets.discard(ws)

    from agent.live_cohost import LiveCoHostManager

    live_ws_clients: set[WebSocket] = set()

    async def _broadcast_live(payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for client_ws in list(live_ws_clients):
            try:
                await client_ws.send_json(payload)
            except Exception:
                dead.append(client_ws)
        for d in dead:
            live_ws_clients.discard(d)

    live_cohost = LiveCoHostManager(config=config, broadcast_fn=_broadcast_live)

    @app.get("/obs-avatar")
    async def obs_avatar_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "obs_avatar.html")

    @app.get("/api/live/status")
    async def live_status() -> dict[str, Any]:
        return live_cohost.status()

    @app.post("/api/live/start")
    async def live_start(body: LiveStartRequest) -> dict[str, Any]:
        return await live_cohost.start(
            tiktok_username=body.tiktok_username,
            telegram_bot_token=body.telegram_bot_token,
            cooldown_seconds=body.cooldown_seconds,
            persona_prompt=body.persona_prompt,
            telegram_reply_back=body.telegram_reply_back,
            euler_api_key=body.euler_api_key,
        )

    @app.post("/api/live/stop")
    async def live_stop() -> dict[str, Any]:
        return await live_cohost.stop()

    @app.post("/api/live/test_message")
    async def live_test_message(body: LiveTestMessageRequest) -> dict[str, Any]:
        item = live_cohost.enqueue_message(
            platform=body.platform,
            user=body.user,
            text=body.text,
            event_type=body.event_type,
        )
        return {"ok": item is not None, "item": item, **live_cohost.status()}

    @app.websocket("/ws/live")
    async def live_ws(ws: WebSocket) -> None:
        await ws.accept()
        live_ws_clients.add(ws)
        try:
            await ws.send_json({"type": "live_status", "data": live_cohost.status()})
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            live_ws_clients.discard(ws)
        finally:
            live_ws_clients.discard(ws)

    return app


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Qwen4-Agent Web App")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--ask", action="store_true", help="Ask confirmation before edits, commands, emails, and GUI actions")
    args = parser.parse_args()

    cfg = AgentConfig(workspace=args.workspace.resolve(), auto_approve=not args.ask)
    app = create_app(cfg)

    # Wait briefly if previous instance is still releasing the port during self-restart
    import socket
    import time

    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex((args.host, args.port)) != 0:
                break
        time.sleep(0.25)

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
