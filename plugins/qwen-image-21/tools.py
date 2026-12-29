from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from agent.config import AgentConfig

PLUGIN_DIR = Path(__file__).resolve().parent
ROOT_DIR = PLUGIN_DIR.parent.parent
COMFYUI_DIR = ROOT_DIR / "ComfyUI"
COMFYUI_PORT = int(os.getenv("COMFYUI_PORT", "8188"))
COMFYUI_URL = f"http://127.0.0.1:{COMFYUI_PORT}"
DEFAULT_PROFILE = Path(
    os.getenv(
        "STRATA_PROFILE",
        r"C:\Users\Utente\AppData\Local\Strata\install\strata-qwen4-35b-a3b-gsq-rco-iq3_xxs-abliterated.json",
    )
)


def _strata_port(config: AgentConfig) -> int:
    parsed = urlparse(config.base_url)
    return parsed.port or 8080


def _is_strata_online(config: AgentConfig) -> bool:
    try:
        r = httpx.get(f"{config.base_url.rstrip('/')}/models", timeout=2.0)
        return r.status_code == 200
    except Exception:
        return False


def _stop_port(port: int, wait_s: float = 2.0) -> bool:
    """Stop any process listening on `port` to free GPU VRAM. Returns True if one was stopped."""
    if os.name == "nt":
        ps = (
            f"$c = Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue; "
            "if ($c) { $c | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }; 'STOPPED' }"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        was_running = "STOPPED" in (proc.stdout or "")
    else:
        proc = subprocess.run(
            ["bash", "-lc", f"pids=$(lsof -ti :{port} 2>/dev/null); if [ -n \"$pids\" ]; then kill -9 $pids && echo STOPPED; fi"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        was_running = "STOPPED" in (proc.stdout or "")
    if was_running and wait_s > 0:
        time.sleep(wait_s)
    return was_running


def _stop_strata(port: int) -> bool:
    return _stop_port(port, wait_s=2.5)


def _start_strata(config: AgentConfig, profile_path: Path = DEFAULT_PROFILE) -> bool:
    """Restart Strata server in background and wait until `/v1/models` responds HTTP 200."""
    start_script = ROOT_DIR / "start-strata.ps1"
    if start_script.is_file():
        cmd = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(start_script),
        ]
    elif profile_path.is_file():
        strata_cmd = Path(os.getenv("LOCALAPPDATA", "")) / "Strata" / "terminal" / "current" / "bin" / "strata.cmd"
        exe = str(strata_cmd) if strata_cmd.is_file() else "strata"
        cmd = [exe, "serve", "--profile", str(profile_path)]
    else:
        return False

    log_dir = ROOT_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_fh = (log_dir / "strata_restart.log").open("wb")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(
        cmd,
        cwd=str(ROOT_DIR),
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
    )
    deadline = time.monotonic() + 120.0
    try:
        while time.monotonic() < deadline:
            if _is_strata_online(config):
                return True
            if proc.poll() is not None:
                return False
            time.sleep(1.5)
        return False
    finally:
        try:
            log_fh.close()
        except Exception:
            pass


def _find_image_python() -> Path | None:
    for rel in ((".venv-image", "Scripts", "python.exe"), (".venv-image", "bin", "python")):
        cand = ROOT_DIR.joinpath(*rel)
        if cand.is_file():
            return cand
    return None


def _is_comfyui_online() -> bool:
    try:
        r = httpx.get(f"{COMFYUI_URL}/system_stats", timeout=2.0)
        return r.status_code == 200
    except Exception:
        return False


def _start_comfyui(py: Path) -> bool:
    """Start local ComfyUI server headless and wait until `/system_stats` responds HTTP 200."""
    if _is_comfyui_online():
        return True
    main_py = COMFYUI_DIR / "main.py"
    if not main_py.is_file():
        return False
    log_dir = ROOT_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_fh = (log_dir / "comfyui.log").open("wb")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(
        [str(py), str(main_py), "--listen", "127.0.0.1", "--port", str(COMFYUI_PORT), "--lowvram"],
        cwd=str(COMFYUI_DIR),
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
    )
    deadline = time.monotonic() + 90.0
    try:
        while time.monotonic() < deadline:
            if _is_comfyui_online():
                return True
            if proc.poll() is not None:
                return False
            time.sleep(1.0)
        return False
    finally:
        try:
            log_fh.close()
        except Exception:
            pass


def _stop_comfyui() -> None:
    _stop_port(COMFYUI_PORT, wait_s=1.5)


_IMG_GEN_LOCK = threading.Lock()
_IMG_GEN_STATUS_FILE = ROOT_DIR / "logs" / "image_gen_status.json"
_IMG_GEN_STATE: dict[str, Any] = {
    "online": False,
    "running": False,
    "phase": "idle",
    "percent": 0,
    "step": 0,
    "total_steps": 0,
    "message": "Pronto",
}


def _update_img_gen(**kwargs: Any) -> None:
    with _IMG_GEN_LOCK:
        _IMG_GEN_STATE.update(kwargs)
        snapshot = dict(_IMG_GEN_STATE)
    try:
        _IMG_GEN_STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        _IMG_GEN_STATUS_FILE.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def get_image_gen_status() -> dict[str, Any]:
    with _IMG_GEN_LOCK:
        return dict(_IMG_GEN_STATE)


def _listen_comfy_progress(
    client_id: str,
    prompt_id: str,
    workflow: dict[str, Any],
    stop_event: threading.Event,
) -> None:
    """Listen to ComfyUI WebSocket progress events and update `_IMG_GEN_STATE`."""
    try:
        from websockets.sync.client import connect as ws_connect
    except Exception:
        return

    ws_url = f"ws://127.0.0.1:{COMFYUI_PORT}/ws?clientId={client_id}"
    try:
        with ws_connect(ws_url, open_timeout=5.0, close_timeout=1.0) as ws:
            while not stop_event.is_set():
                try:
                    raw = ws.recv(timeout=0.5)
                except TimeoutError:
                    continue
                except Exception:
                    break
                if not isinstance(raw, str):
                    continue
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                mtype = msg.get("type")
                data = msg.get("data") or {}
                if data.get("prompt_id") and data.get("prompt_id") != prompt_id:
                    continue
                if mtype == "progress":
                    val = int(data.get("value") or 0)
                    mx = int(data.get("max") or 0)
                    pct = int(round((val / mx) * 100)) if mx > 0 else 0
                    pct = max(0, min(100, pct))
                    _update_img_gen(
                        online=True,
                        running=True,
                        phase="generating",
                        step=val,
                        total_steps=mx,
                        percent=pct,
                        message=f"Generazione {pct}% ({val}/{mx})",
                    )
                elif mtype == "executing":
                    node_id = str(data.get("node") or "")
                    if node_id and node_id in workflow:
                        ctype = str((workflow[node_id] or {}).get("class_type") or "")
                        if ctype in {"VAEDecode", "SaveImage", "VHS_VideoCombine", "SaveVideo"}:
                            _update_img_gen(
                                online=True,
                                running=True,
                                phase="saving",
                                percent=99,
                                message="Decodifica e salvataggio...",
                            )
    except Exception:
        pass


def _submit_comfyui_workflow(
    workflow: dict[str, Any],
    out_path: Path,
    timeout_s: float = 300.0,
    expect_video: bool = False,
) -> str:
    """Submit an API-format workflow dict to ComfyUI, wait for completion, and save output PNG or MP4."""
    client_id = uuid.uuid4().hex
    stop_event = threading.Event()
    ws_thread: threading.Thread | None = None
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(f"{COMFYUI_URL}/prompt", json={"prompt": workflow, "client_id": client_id})
            if resp.status_code != 200:
                return f"Error: ComfyUI rejected workflow ({resp.status_code}): {resp.text[:800]}"
            prompt_id = resp.json().get("prompt_id")
            if not prompt_id:
                return f"Error: ComfyUI returned no prompt_id: {resp.text[:400]}"

            ws_thread = threading.Thread(
                target=_listen_comfy_progress,
                args=(client_id, str(prompt_id), workflow, stop_event),
                daemon=True,
            )
            ws_thread.start()

            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                hist_resp = client.get(f"{COMFYUI_URL}/history/{prompt_id}")
                if hist_resp.status_code == 200:
                    hist = hist_resp.json()
                    if prompt_id in hist:
                        outputs = hist[prompt_id].get("outputs", {})
                        for node_out in outputs.values():
                            media_items = (
                                (node_out.get("gifs") or []) + (node_out.get("videos") or [])
                                if expect_video
                                else (node_out.get("images") or [])
                            )
                            if media_items:
                                item = media_items[0]
                                view_resp = client.get(
                                    f"{COMFYUI_URL}/view",
                                    params={
                                        "filename": item["filename"],
                                        "subfolder": item.get("subfolder", ""),
                                        "type": item.get("type", "output"),
                                    },
                                )
                                view_resp.raise_for_status()
                                out_path.parent.mkdir(parents=True, exist_ok=True)
                                out_path.write_bytes(view_resp.content)
                                kind_lbl = "video" if expect_video else "image"
                                return f"Generated {kind_lbl} via ComfyUI saved to: {out_path}"
                        status = hist[prompt_id].get("status", {})
                        if status.get("status_str") == "error":
                            return f"Error: ComfyUI execution failed: {json.dumps(status)[:800]}"
                time.sleep(1.0)
        return f"Error: ComfyUI workflow timed out after {timeout_s}s."
    finally:
        stop_event.set()
        if ws_thread is not None:
            ws_thread.join(timeout=1.0)


def _list_comfy_checkpoints() -> list[str]:
    ckpt_dir = COMFYUI_DIR / "models" / "checkpoints"
    if not ckpt_dir.is_dir():
        return []
    return sorted(p.name for p in ckpt_dir.iterdir() if p.is_file() and p.suffix.lower() in {".safetensors", ".ckpt"})


def _list_comfy_unets() -> list[str]:
    unet_dir = COMFYUI_DIR / "models" / "unet"
    if not unet_dir.is_dir():
        return []
    return sorted(p.name for p in unet_dir.iterdir() if p.is_file() and p.suffix.lower() in {".gguf", ".safetensors"})


def _list_comfy_files(subdir: str) -> list[str]:
    d = COMFYUI_DIR / "models" / subdir
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir() if p.is_file() and p.suffix.lower() in {".safetensors", ".gguf", ".pt"})


_DL_LOCK = threading.Lock()
_DL_STATE: dict[str, Any] = {
    "running": False,
    "done": False,
    "ok": False,
    "repo": "",
    "kind": "",
    "phase": "idle",
    "current_file": "",
    "file_index": 0,
    "total_files": 0,
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "percent": 0,
    "speed_mb_s": 0.0,
    "downloaded": [],
    "message": "",
    "error": "",
}


def _update_dl(**kwargs: Any) -> None:
    with _DL_LOCK:
        _DL_STATE.update(kwargs)


def get_hf_image_download_status() -> dict[str, Any]:
    with _DL_LOCK:
        return dict(_DL_STATE)


def _normalize_hf_repo(repo_id: str) -> str:
    cleaned = repo_id.strip().removeprefix("https://huggingface.co/").removeprefix("http://huggingface.co/").strip("/")
    parts = cleaned.split("/")
    if len(parts) >= 2:
        cleaned = f"{parts[0]}/{parts[1]}"
    return cleaned


def _download_worker(repo_id: str) -> None:
    try:
        _update_dl(
            running=True,
            done=False,
            ok=False,
            repo=repo_id,
            kind="",
            phase="inspecting",
            current_file="",
            file_index=0,
            total_files=0,
            downloaded_bytes=0,
            total_bytes=0,
            percent=0,
            speed_mb_s=0.0,
            downloaded=[],
            message=f"Analisi repository Hugging Face: {repo_id}...",
            error="",
        )
        with httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": "nexxxt/0.1"}) as client:
            info_resp = client.get(f"https://huggingface.co/api/models/{repo_id}", params={"blobs": "true"})
            info_resp.raise_for_status()
            siblings = info_resp.json().get("siblings") or []

        files_meta: list[tuple[str, int]] = [
            (str(it.get("rfilename", "")), int(it.get("size") or 0))
            for it in siblings
            if it.get("rfilename")
        ]
        names = [f for f, _ in files_meta]

        # Decide Diffusers vs ComfyUI files
        targets: list[tuple[str, str, int, Path]] = []
        if "model_index.json" in names:
            kind = "diffusers"
            cache_dir = ROOT_DIR / "models_cache" / repo_id.replace("/", "--")
            for fname, fsize in files_meta:
                if fname.startswith(".") or fname.lower().endswith((".md", ".png", ".jpg")):
                    continue
                targets.append((repo_id, fname, fsize, cache_dir / fname))
        else:
            kind = "comfyui"
            ckpts = [(f, s) for f, s in files_meta if f.lower().endswith((".safetensors", ".ckpt"))]
            ggufs = [(f, s) for f, s in files_meta if f.lower().endswith(".gguf") and "mmproj" not in f.lower()]
            wfs = [(f, s) for f, s in files_meta if f.lower().endswith(".json") and ("workflow" in f.lower() or "comfyui" in f.lower())]

            if ckpts:
                # Prefer NoctQ_V4_int8_convrot.safetensors (exact Siky setup) or newest int8/fp8/q4/turbo
                preferred = (
                    [x for x in ckpts if x[0] == "NoctQ_V4_int8_convrot.safetensors"]
                    or [x for x in ckpts if any(k in x[0].lower() for k in ("int8", "fp8", "q4", "turbo"))]
                    or ckpts
                )
                preferred_sorted = sorted(preferred, key=lambda x: x[0], reverse=True)
                chosen_f, chosen_s = preferred_sorted[0]
                is_qwen_unet = "noct" in chosen_f.lower() or "qwen" in repo_id.lower()
                dest_dir = COMFYUI_DIR / "models" / ("unet" if is_qwen_unet else "checkpoints")
                targets.append((repo_id, chosen_f, chosen_s, dest_dir / Path(chosen_f).name))

                # Also ensure exact companion Text Encoder & VAE for Qwen-Image-2.1
                if is_qwen_unet:
                    comp_repo = "Comfy-Org/Qwen-Image-2.1"
                    try:
                        with httpx.Client(timeout=20.0, follow_redirects=True, headers={"User-Agent": "nexxxt/0.1"}) as c_client:
                            c_resp = c_client.get(f"https://huggingface.co/api/models/{comp_repo}", params={"blobs": "true"})
                            c_resp.raise_for_status()
                            c_sizes = {str(it.get("rfilename", "")): int(it.get("size") or 0) for it in (c_resp.json().get("siblings") or [])}
                    except Exception:
                        c_sizes = {}
                    te_name = "text_encoders/qwen3vl_8b_w4a8.safetensors"
                    vae_name = "vae/qwen_image_2.1_vae_bf16.safetensors"
                    targets.append((comp_repo, te_name, c_sizes.get(te_name, 0), COMFYUI_DIR / "models" / "text_encoders" / "qwen3vl_8b_w4a8.safetensors"))
                    targets.append((comp_repo, vae_name, c_sizes.get(vae_name, 0), COMFYUI_DIR / "models" / "vae" / "qwen_image_2.1_vae_bf16.safetensors"))
            elif ggufs:
                preferred = [x for x in ggufs if any(k in x[0].lower() for k in ("q4_k_m", "q4_0", "q5_k_m", "q8_0"))] or ggufs
                chosen_f, chosen_s = preferred[0]
                unet_dir = COMFYUI_DIR / "models" / "unet"
                targets.append((repo_id, chosen_f, chosen_s, unet_dir / Path(chosen_f).name))

            wf_dir = COMFYUI_DIR / "user" / "default" / "workflows"
            for wf_f, wf_s in wfs[:4]:
                targets.append((repo_id, wf_f, wf_s, wf_dir / Path(wf_f).name))

        if not targets:
            _update_dl(
                running=False,
                done=True,
                ok=False,
                phase="error",
                error="Nessun file Diffusers, .safetensors o .gguf trovato nel repository.",
                message="Download fallito: nessun file compatibile trovato.",
            )
            return

        total_bytes = sum(max(0, s) for _, _, s, _ in targets)
        _update_dl(kind=kind, total_files=len(targets), total_bytes=total_bytes, phase="downloading")

        completed_bytes_base = 0
        saved_paths: list[str] = []
        hf_token = os.getenv("HF_TOKEN", "").strip()
        base_headers = {"User-Agent": "nexxxt/0.1"}
        if hf_token:
            base_headers["Authorization"] = f"Bearer {hf_token}"

        for idx, (src_repo, fname, fsize, dst_path) in enumerate(targets, start=1):
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            if dst_path.is_file() and (fsize == 0 or dst_path.stat().st_size == fsize):
                completed_bytes_base += dst_path.stat().st_size
                saved_paths.append(str(dst_path))
                pct = int(completed_bytes_base * 100 / max(1, total_bytes)) if total_bytes else int(idx * 100 / len(targets))
                _update_dl(
                    file_index=idx,
                    current_file=Path(fname).name,
                    downloaded_bytes=completed_bytes_base,
                    percent=min(99, pct),
                    message=f"Già presente ({idx}/{len(targets)}): {Path(fname).name}",
                )
                continue

            part_path = dst_path.with_suffix(dst_path.suffix + ".part")
            existing = part_path.stat().st_size if part_path.is_file() else 0
            req_headers = dict(base_headers)
            if existing > 0:
                req_headers["Range"] = f"bytes={existing}-"

            url = f"https://huggingface.co/{src_repo}/resolve/main/{fname}"
            t_start = time.monotonic()
            file_done = existing

            with httpx.Client(timeout=httpx.Timeout(30.0, read=120.0), follow_redirects=True) as dl_client:
                with dl_client.stream("GET", url, headers=req_headers) as resp:
                    if resp.status_code == 416 and existing > 0:
                        existing = 0
                        file_done = 0
                        part_path.unlink(missing_ok=True)
                    else:
                        resp.raise_for_status()
                        if resp.status_code == 200 and existing > 0:
                            # Server ignored Range: start clean
                            existing = 0
                            file_done = 0

                        if fsize == 0:
                            cl = int(resp.headers.get("content-length", "0") or "0")
                            if cl > 0:
                                total_bytes += cl
                                _update_dl(total_bytes=total_bytes)

                        mode = "ab" if (existing > 0 and resp.status_code == 206) else "wb"
                        with open(part_path, mode) as fh:
                            last_ui = 0.0
                            for chunk in resp.iter_bytes(chunk_size=1024 * 512):
                                if not chunk:
                                    continue
                                fh.write(chunk)
                                file_done += len(chunk)
                                now = time.monotonic()
                                if now - last_ui >= 0.25:
                                    elapsed = max(0.1, now - t_start)
                                    speed = ((file_done - existing) / (1024.0 * 1024.0)) / elapsed
                                    cur_total_done = completed_bytes_base + file_done
                                    pct = int(cur_total_done * 100 / max(1, total_bytes)) if total_bytes else int((idx - 1) * 100 / len(targets))
                                    _update_dl(
                                        file_index=idx,
                                        current_file=Path(fname).name,
                                        downloaded_bytes=cur_total_done,
                                        percent=min(99, pct),
                                        speed_mb_s=round(speed, 1),
                                        message=f"Scaricamento {idx}/{len(targets)}: {Path(fname).name}",
                                    )
                                    last_ui = now

            part_path.replace(dst_path)
            completed_bytes_base += dst_path.stat().st_size
            saved_paths.append(str(dst_path))

        _update_dl(
            phase="configuring",
            percent=99,
            downloaded_bytes=completed_bytes_base,
            message=f"Configurazione automatica di {repo_id} su nexxxt...",
        )
        time.sleep(0.3)
        _update_dl(
            running=False,
            done=True,
            ok=True,
            phase="completed",
            percent=100,
            speed_mb_s=0.0,
            downloaded=saved_paths,
            message=f"Modello scaricato e configurato ({kind}): {repo_id}",
            error="",
        )
    except Exception as exc:
        _update_dl(
            running=False,
            done=True,
            ok=False,
            phase="error",
            error=str(exc),
            message=f"Errore download: {exc}",
        )


def start_hf_image_download(repo_id: str) -> dict[str, Any]:
    """Start non-blocking background download of a Hugging Face image model."""
    cleaned = _normalize_hf_repo(repo_id)
    if "/" not in cleaned:
        return {"ok": False, "error": f"ID Hugging Face non valido: {repo_id}"}
    with _DL_LOCK:
        if _DL_STATE.get("running"):
            return {"ok": True, "already_running": True, **dict(_DL_STATE)}
        _DL_STATE["running"] = True
        _DL_STATE["done"] = False
        _DL_STATE["ok"] = False
        _DL_STATE["repo"] = cleaned
        _DL_STATE["phase"] = "starting"
        _DL_STATE["percent"] = 0
        _DL_STATE["error"] = ""
        _DL_STATE["message"] = f"Avvio download {cleaned}..."
    th = threading.Thread(target=_download_worker, args=(cleaned,), daemon=True)
    th.start()
    return {"ok": True, "started": True, "repo": cleaned}


def download_hf_image_model(repo_id: str) -> dict[str, Any]:
    """Synchronous wrapper for tool execution: downloads and waits until complete."""
    res = start_hf_image_download(repo_id)
    if not res.get("ok"):
        return res
    while True:
        st = get_hf_image_download_status()
        if st.get("done") and not st.get("running"):
            return st
        time.sleep(0.5)


def _build_default_comfy_workflow(
    ckpt_name: str,
    prompt: str,
    negative_prompt: str,
    width: int,
    height: int,
    steps: int,
    seed: int,
) -> dict[str, Any]:
    return {
        "3": {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed,
                "steps": steps,
                "cfg": 4.0,
                "sampler_name": "euler",
                "scheduler": "simple",
                "denoise": 1.0,
                "model": ["4", 0],
                "positive": ["6", 0],
                "negative": ["7", 0],
                "latent_image": ["5", 0],
            },
        },
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt_name}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": negative_prompt, "clip": ["4", 1]}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "nexxxt", "images": ["8", 0]}},
    }


def _resolve_workspace_media_path(workspace: Path, output_path: str, default_ext: str) -> Path:
    """Always save generated media inside the active project workspace."""
    ws = workspace.resolve()
    raw = Path(output_path)
    candidate = raw.resolve() if raw.is_absolute() else (ws / raw).resolve()
    try:
        candidate.relative_to(ws)
        out = candidate
    except ValueError:
        out = (ws / raw.name).resolve()
    if not out.suffix:
        out = out.with_suffix(default_ext)
    return out


def _run_comfyui_workflow(
    config: AgentConfig,
    workflow_json: str,
    output_path: str,
) -> str:
    py = _find_image_python()
    if py is None or not (COMFYUI_DIR / "main.py").is_file():
        return "Error: ComfyUI or `.venv-image` is not installed."

    wf_path = Path(workflow_json)
    if not wf_path.is_absolute():
        wf_path = (config.workspace / wf_path).resolve()
    if wf_path.is_file():
        workflow = json.loads(wf_path.read_text(encoding="utf-8"))
    else:
        workflow = json.loads(workflow_json)

    out = _resolve_workspace_media_path(config.workspace, output_path, ".png")

    port = _strata_port(config)
    _update_img_gen(online=False, running=True, phase="starting", percent=0, step=0, total_steps=0, message="Pausa Strata & avvio ComfyUI...")
    strata_was_running = _stop_strata(port)
    result_msg = ""
    try:
        if not _start_comfyui(py):
            result_msg = f"Error: ComfyUI failed to start on {COMFYUI_URL}."
        else:
            _update_img_gen(online=True, running=True, phase="loading", percent=0, message="Caricamento modello...")
            result_msg = _submit_comfyui_workflow(workflow, out)
    finally:
        _stop_comfyui()
        has_err = result_msg.startswith("Error")
        if strata_was_running:
            _update_img_gen(
                online=False,
                running=True,
                phase="restarting_strata",
                percent=(0 if has_err else 100),
                message="Riavvio Strata...",
            )
            if not _start_strata(config):
                result_msg += f"\nWarning: Strata failed to come back online on port {port}."
        _update_img_gen(
            online=False,
            running=False,
            phase=("error" if result_msg.startswith("Error") else "done"),
            percent=(0 if result_msg.startswith("Error") else 100),
            step=0,
            total_steps=0,
            message=("Errore" if result_msg.startswith("Error") else "Completato"),
        )
    return result_msg


def _run_image_generation(
    config: AgentConfig,
    prompt: str,
    output_path: str,
    width: int = 1024,
    height: int = 1024,
    steps: int = 30,
    seed: int = 42,
    input_images: list[str] | None = None,
    backend: str = "auto",
) -> str:
    py = _find_image_python()
    if py is None:
        setup_ps1 = PLUGIN_DIR / "setup_env.ps1"
        return (
            "Error: Qwen-Image-2.1 environment (`.venv-image`) is not installed yet.\n"
            f"Run `{setup_ps1}` in PowerShell once to install PyTorch CUDA + Diffusers + Qwen-Image-2.1."
        )

    out = _resolve_workspace_media_path(config.workspace, output_path, ".png")

    model_name = str(getattr(config, "image_model", "Qwen/Qwen-Image-2.1"))
    use_comfy = backend == "comfyui" or (
        backend == "auto" and any(tag in model_name.lower() for tag in (".safetensors", ".gguf", "comfy", "noct", "chatrlabs", "atomicchat"))
    )

    port = _strata_port(config)
    _update_img_gen(online=False, running=True, phase="starting", percent=0, step=0, total_steps=steps, message="Pausa Strata & avvio generatore...")
    strata_was_running = _stop_strata(port)
    result_msg = ""
    try:
        if use_comfy:
            if not (COMFYUI_DIR / "main.py").is_file():
                result_msg = f"Error: ComfyUI directory not found at {COMFYUI_DIR}."
            else:
                ckpts = _list_comfy_checkpoints()
                unets = _list_comfy_unets()
                if not ckpts and not unets and "/" in model_name:
                    dl = download_hf_image_model(model_name)
                    if not dl.get("ok"):
                        result_msg = f"Error downloading model '{model_name}': {dl.get('error')}"
                    ckpts = _list_comfy_checkpoints()
                    unets = _list_comfy_unets()
                if not result_msg:
                    if not _start_comfyui(py):
                        result_msg = f"Error: ComfyUI failed to start on {COMFYUI_URL}."
                    elif ckpts:
                        _update_img_gen(online=True, running=True, phase="loading", percent=0, step=0, total_steps=steps, message="Caricamento modello...")
                        chosen = next((c for c in ckpts if model_name.split("/")[-1].lower() in c.lower()), ckpts[0])
                        wf = _build_default_comfy_workflow(chosen, prompt, "", width, height, steps, seed)
                        result_msg = _submit_comfyui_workflow(wf, out)
                    elif unets:
                        clips = _list_comfy_files("text_encoders") + _list_comfy_files("clip")
                        vaes = _list_comfy_files("vae")
                        if not clips or not vaes:
                            result_msg = (
                                f"GGUF UNET trovato (`{unets[0]}`), ma per eseguire `Qwen-Image` in ComfyUI mancano: "
                                + ("`text_encoders` (es. `qwen_2.5_vl_7b_nvfp4.safetensors`) " if not clips else "")
                                + ("`vae` (`qwen_image_vae.safetensors`, 242 MB)." if not vaes else "")
                            )
                        else:
                            _update_img_gen(online=True, running=True, phase="loading", percent=0, step=0, total_steps=steps, message="Caricamento modello...")
                            chosen_u = next((u for u in unets if model_name.split("/")[-1].lower() in u.lower()), unets[0])
                            loader = "UnetLoaderGGUF" if chosen_u.lower().endswith(".gguf") else "UNETLoader"
                            wf = {
                                "3": {
                                    "class_type": "KSampler",
                                    "inputs": {
                                        "seed": seed,
                                        "steps": steps,
                                        "cfg": 1.0,
                                        "sampler_name": "euler",
                                        "scheduler": "simple",
                                        "denoise": 1.0,
                                        "model": ["4", 0],
                                        "positive": ["6", 0],
                                        "negative": ["7", 0],
                                        "latent_image": ["5", 0],
                                    },
                                },
                                "4": {
                                    "class_type": loader,
                                    "inputs": (
                                        {"unet_name": chosen_u}
                                        if chosen_u.lower().endswith(".gguf")
                                        else {"unet_name": chosen_u, "weight_dtype": "default"}
                                    ),
                                },
                                "5": {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
                                "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["10", 0]}},
                                "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["10", 0]}},
                                "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["11", 0]}},
                                "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "nexxxt", "images": ["8", 0]}},
                                "10": {"class_type": "CLIPLoader", "inputs": {"clip_name": clips[0], "type": "qwen_image"}},
                                "11": {"class_type": "VAELoader", "inputs": {"vae_name": vaes[0]}},
                            }
                            result_msg = _submit_comfyui_workflow(wf, out)
                    else:
                        result_msg = (
                            f"ComfyUI is running on {COMFYUI_URL}, but no `.safetensors` checkpoints or `.gguf` UNETs exist yet."
                        )
        else:
            cmd = [
                str(py),
                str(PLUGIN_DIR / "runner.py"),
                "--prompt",
                prompt,
                "--output",
                str(out),
                "--width",
                str(max(256, min(width, 2048))),
                "--height",
                str(max(256, min(height, 2048))),
                "--steps",
                str(max(4, min(steps, 60))),
                "--seed",
                str(seed),
                "--model",
                model_name,
            ]
            for img_path in input_images or []:
                ip = Path(img_path)
                if not ip.is_absolute():
                    ip = (config.workspace / ip).resolve()
                cmd.extend(["--image", str(ip)])

            proc = subprocess.run(
                cmd,
                cwd=str(config.workspace),
                capture_output=True,
                text=True,
                timeout=600,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
            if proc.returncode != 0 or not out.is_file():
                err = (proc.stderr or proc.stdout or "unknown error").strip()[-1500:]
                result_msg = f"Error generating image with Qwen-Image-2.1 (exit={proc.returncode}):\n{err}"
            else:
                result_msg = f"Generated image with Qwen-Image-2.1 saved to: {out}"
    finally:
        if use_comfy:
            _stop_comfyui()
        has_err = result_msg.startswith("Error")
        if strata_was_running:
            _update_img_gen(
                online=False,
                running=True,
                phase="restarting_strata",
                percent=(0 if has_err else 100),
                message="Riavvio Strata...",
            )
            restarted = _start_strata(config)
            if not restarted:
                result_msg += f"\nWarning: Strata failed to come back online on port {port}."
        _update_img_gen(
            online=False,
            running=False,
            phase=("error" if result_msg.startswith("Error") else "done"),
            percent=(0 if result_msg.startswith("Error") else 100),
            step=0,
            total_steps=0,
            message=("Errore" if result_msg.startswith("Error") else "Completato"),
        )
    return result_msg


def _download_targets_list(targets: list[tuple[str, str, int, Path]], kind: str) -> None:
    """Download a list of `(hf_repo, rfilename, size, dst_path)` updating `_DL_STATE`."""
    total_bytes = sum(max(0, s) for _, _, s, _ in targets)
    _update_dl(kind=kind, total_files=len(targets), total_bytes=total_bytes, phase="downloading")

    completed_bytes_base = 0
    saved_paths: list[str] = []
    hf_token = os.getenv("HF_TOKEN", "").strip()
    base_headers = {"User-Agent": "nexxxt/0.1"}
    if hf_token:
        base_headers["Authorization"] = f"Bearer {hf_token}"

    for idx, (src_repo, fname, fsize, dst_path) in enumerate(targets, start=1):
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        if dst_path.is_file() and (fsize == 0 or dst_path.stat().st_size == fsize):
            completed_bytes_base += dst_path.stat().st_size
            saved_paths.append(str(dst_path))
            pct = int(completed_bytes_base * 100 / max(1, total_bytes)) if total_bytes else int(idx * 100 / len(targets))
            _update_dl(
                file_index=idx,
                current_file=Path(fname).name,
                downloaded_bytes=completed_bytes_base,
                percent=min(99, pct),
                message=f"Già presente ({idx}/{len(targets)}): {Path(fname).name}",
            )
            continue

        part_path = dst_path.with_suffix(dst_path.suffix + ".part")
        existing = part_path.stat().st_size if part_path.is_file() else 0
        req_headers = dict(base_headers)
        if existing > 0:
            req_headers["Range"] = f"bytes={existing}-"

        url = f"https://huggingface.co/{src_repo}/resolve/main/{fname}"
        t_start = time.monotonic()
        file_done = existing

        with httpx.Client(timeout=httpx.Timeout(30.0, read=120.0), follow_redirects=True) as dl_client:
            with dl_client.stream("GET", url, headers=req_headers) as resp:
                if resp.status_code == 416 and existing > 0:
                    existing = 0
                    file_done = 0
                    part_path.unlink(missing_ok=True)
                else:
                    resp.raise_for_status()
                    if resp.status_code == 200 and existing > 0:
                        existing = 0
                        file_done = 0

                    if fsize == 0:
                        cl = int(resp.headers.get("content-length", "0") or "0")
                        if cl > 0:
                            total_bytes += cl
                            _update_dl(total_bytes=total_bytes)

                    mode = "ab" if (existing > 0 and resp.status_code == 206) else "wb"
                    with open(part_path, mode) as fh:
                        last_ui = 0.0
                        for chunk in resp.iter_bytes(chunk_size=1024 * 512):
                            if not chunk:
                                continue
                            fh.write(chunk)
                            file_done += len(chunk)
                            now = time.monotonic()
                            if now - last_ui >= 0.35:
                                last_ui = now
                                total_done = completed_bytes_base + file_done
                                elapsed = max(0.1, now - t_start)
                                speed = ((file_done - existing) / (1024 * 1024)) / elapsed
                                pct = int(total_done * 100 / max(1, total_bytes)) if total_bytes else 0
                                _update_dl(
                                    file_index=idx,
                                    current_file=Path(fname).name,
                                    downloaded_bytes=total_done,
                                    percent=min(99, pct),
                                    speed_mb_s=round(max(0.0, speed), 2),
                                    message=f"Download {idx}/{len(targets)}: {Path(fname).name} ({pct}% · {speed:.1f} MB/s)",
                                )
        if part_path.is_file():
            part_path.replace(dst_path)
        completed_bytes_base += dst_path.stat().st_size
        saved_paths.append(str(dst_path))

    _update_dl(
        running=False,
        done=True,
        ok=True,
        phase="done",
        percent=100,
        downloaded=saved_paths,
        message=f"Download completato ({len(saved_paths)} file).",
        error="",
    )


def _wan_video_worker() -> None:
    try:
        _update_dl(
            running=True,
            done=False,
            ok=False,
            repo="Wan2.1-14B-GGUF",
            kind="comfyui-video",
            phase="inspecting",
            current_file="",
            file_index=0,
            total_files=6,
            downloaded_bytes=0,
            total_bytes=0,
            percent=0,
            speed_mb_s=0.0,
            downloaded=[],
            message="Preparazione modelli Wan 2.1 (T2V + I2V + CausVid Speedup)...",
            error="",
        )
        specs = [
            ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/vae/wan_2.1_vae.safetensors", COMFYUI_DIR / "models" / "vae" / "wan_2.1_vae.safetensors"),
            ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/clip_vision/clip_vision_h.safetensors", COMFYUI_DIR / "models" / "clip_vision" / "clip_vision_h.safetensors"),
            ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors", COMFYUI_DIR / "models" / "text_encoders" / "umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
            ("Kijai/WanVideo_comfy", "Wan21_CausVid_14B_T2V_lora_rank32_v2.safetensors", COMFYUI_DIR / "models" / "loras" / "Wan21_CausVid_14B_T2V_lora_rank32_v2.safetensors"),
            ("city96/Wan2.1-T2V-14B-gguf", "wan2.1-t2v-14b-Q4_K_M.gguf", COMFYUI_DIR / "models" / "unet" / "wan2.1-t2v-14b-Q4_K_M.gguf"),
            ("city96/Wan2.1-I2V-14B-480P-gguf", "wan2.1-i2v-14b-480p-Q4_K_M.gguf", COMFYUI_DIR / "models" / "unet" / "wan2.1-i2v-14b-480p-Q4_K_M.gguf"),
        ]
        targets: list[tuple[str, str, int, Path]] = []
        for repo, fname, dst in specs:
            targets.append((repo, fname, 0, dst))
        _download_targets_list(targets, kind="comfyui-video")
    except Exception as exc:
        _update_dl(
            running=False,
            done=True,
            ok=False,
            phase="error",
            error=str(exc),
            message=f"Errore download modelli video: {exc}",
        )


def start_wan_video_download() -> dict[str, Any]:
    with _DL_LOCK:
        if _DL_STATE.get("running"):
            return {"ok": True, "already_running": True, "status": dict(_DL_STATE)}
    t = threading.Thread(target=_wan_video_worker, daemon=True)
    t.start()
    return {"ok": True, "started": True}


def _upload_image_to_comfy(image_path: Path) -> str:
    """Upload a local image to ComfyUI `/upload/image` and return its ComfyUI filename."""
    with httpx.Client(timeout=30.0) as client:
        with image_path.open("rb") as fh:
            resp = client.post(
                f"{COMFYUI_URL}/upload/image",
                files={"image": (image_path.name, fh, "image/png")},
                data={"overwrite": "true"},
            )
            resp.raise_for_status()
            return str(resp.json().get("name") or image_path.name)


def _run_video_generation(
    config: AgentConfig,
    prompt: str,
    output_path: str,
    input_image: str = "",
    width: int = 640,
    height: int = 368,
    frames: int = 121,
    fps: int = 12,
    steps: int | None = None,
    seed: int = 42,
) -> str:
    py = _find_image_python()
    if py is None or not (COMFYUI_DIR / "main.py").is_file():
        return "Error: ComfyUI or `.venv-image` is not installed yet."

    out = _resolve_workspace_media_path(config.workspace, output_path, ".mp4")
    if out.suffix.lower() not in {".mp4", ".webm"}:
        out = out.with_suffix(".mp4")

    is_i2v = bool(input_image and input_image.strip())
    src_img_path: Path | None = None
    if is_i2v:
        src_img_path = Path(input_image.strip())
        if not src_img_path.is_absolute():
            src_img_path = (config.workspace / src_img_path).resolve()
        if not src_img_path.is_file():
            return f"Error: input_image not found: {src_img_path}"

    unet_name = "wan2.1-i2v-14b-480p-Q4_K_M.gguf" if is_i2v else "wan2.1-t2v-14b-Q4_K_M.gguf"
    unet_file = COMFYUI_DIR / "models" / "unet" / unet_name
    te_name = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
    vae_name = "wan_2.1_vae.safetensors"
    clip_vis_name = "clip_vision_h.safetensors"
    lora_name = "Wan21_CausVid_14B_T2V_lora_rank32_v2.safetensors"

    missing = []
    if not unet_file.is_file():
        missing.append(f"unet/{unet_name}")
    if not (COMFYUI_DIR / "models" / "text_encoders" / te_name).is_file():
        missing.append(f"text_encoders/{te_name}")
    if not (COMFYUI_DIR / "models" / "vae" / vae_name).is_file():
        missing.append(f"vae/{vae_name}")
    if is_i2v and not (COMFYUI_DIR / "models" / "clip_vision" / clip_vis_name).is_file():
        missing.append(f"clip_vision/{clip_vis_name}")
    if missing:
        return (
            "Error: Missing Wan 2.1 video model files in ComfyUI/models/: "
            + ", ".join(missing)
            + ". Download them via `/api/hf/video-models/download` or Setup Wizard."
        )

    has_causvid = (COMFYUI_DIR / "models" / "loras" / lora_name).is_file()
    if has_causvid:
        eff_steps = steps if steps is not None else 4
        eff_steps = max(4, min(eff_steps, 6))
    else:
        eff_steps = steps if steps is not None else 16
        eff_steps = max(4, min(eff_steps, 30))
    eff_cfg = 1.0 if has_causvid else 6.0
    w = max(256, min(width - (width % 16), 1280))
    h = max(256, min(height - (height % 16), 1280))
    length = max(17, min(frames, 321))
    fps = max(8, min(fps, 30))

    port = _strata_port(config)
    _update_img_gen(
        online=False,
        running=True,
        media_type="video",
        phase="starting",
        percent=0,
        step=0,
        total_steps=eff_steps,
        message="Pausa Strata & avvio Wan 2.1 Video...",
    )
    strata_was_running = _stop_strata(port)
    result_msg = ""
    try:
        if not _start_comfyui(py):
            result_msg = f"Error: ComfyUI failed to start on {COMFYUI_URL}."
        else:
            _update_img_gen(
                online=True,
                running=True,
                media_type="video",
                phase="loading",
                percent=0,
                step=0,
                total_steps=eff_steps,
                message="Caricamento modello Wan 2.1 14B...",
            )
            neg_prompt = (
                "worst quality, low quality, blurry, watermark, text, static, frozen, "
                "deformed anatomy, bad hands, artifacts, jitter"
            )
            wf: dict[str, Any] = {
                "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": unet_name}},
                "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": te_name, "type": "wan"}},
                "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
                "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
                "5": {"class_type": "CLIPTextEncode", "inputs": {"text": neg_prompt, "clip": ["2", 0]}},
                "6": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 8.0}},
            }
            model_ref: list[Any] = ["6", 0]
            if has_causvid:
                wf["7"] = {
                    "class_type": "LoraLoaderModelOnly",
                    "inputs": {"model": ["6", 0], "lora_name": lora_name, "strength_model": 0.85},
                }
                model_ref = ["7", 0]

            if is_i2v and src_img_path is not None:
                uploaded_name = _upload_image_to_comfy(src_img_path)
                wf["8"] = {"class_type": "LoadImage", "inputs": {"image": uploaded_name}}
                wf["9"] = {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": clip_vis_name}}
                wf["10"] = {
                    "class_type": "CLIPVisionEncode",
                    "inputs": {"clip_vision": ["9", 0], "image": ["8", 0], "crop": "center"},
                }
                wf["11"] = {
                    "class_type": "WanImageToVideo",
                    "inputs": {
                        "positive": ["4", 0],
                        "negative": ["5", 0],
                        "vae": ["3", 0],
                        "clip_vision_output": ["10", 0],
                        "start_image": ["8", 0],
                        "width": w,
                        "height": h,
                        "length": length,
                        "batch_size": 1,
                    },
                }
                pos_ref, neg_ref, lat_ref = ["11", 0], ["11", 1], ["11", 2]
            else:
                wf["11"] = {
                    "class_type": "EmptyHunyuanLatentVideo",
                    "inputs": {"width": w, "height": h, "length": length, "batch_size": 1},
                }
                pos_ref, neg_ref, lat_ref = ["4", 0], ["5", 0], ["11", 0]

            wf["12"] = {
                "class_type": "KSampler",
                "inputs": {
                    "model": model_ref,
                    "positive": pos_ref,
                    "negative": neg_ref,
                    "latent_image": lat_ref,
                    "seed": seed,
                    "steps": eff_steps,
                    "cfg": eff_cfg,
                    "sampler_name": "uni_pc",
                    "scheduler": "simple",
                    "denoise": 1.0,
                },
            }
            wf["13"] = {"class_type": "VAEDecode", "inputs": {"samples": ["12", 0], "vae": ["3", 0]}}
            wf["14"] = {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["13", 0],
                    "frame_rate": fps,
                    "loop_count": 0,
                    "filename_prefix": "nexxxt_vid",
                    "format": "video/h264-mp4",
                    "pingpong": False,
                    "save_output": True,
                },
            }
            result_msg = _submit_comfyui_workflow(wf, out, timeout_s=1500.0, expect_video=True)
    finally:
        _stop_comfyui()
        has_err = result_msg.startswith("Error")
        if strata_was_running:
            _update_img_gen(
                online=False,
                running=True,
                media_type="video",
                phase="restarting_strata",
                percent=(0 if has_err else 100),
                message="Riavvio Strata...",
            )
            if not _start_strata(config):
                result_msg += f"\nWarning: Strata failed to come back online on port {port}."
        _update_img_gen(
            online=False,
            running=False,
            media_type="video",
            phase=("error" if result_msg.startswith("Error") else "done"),
            percent=(0 if result_msg.startswith("Error") else 100),
            step=0,
            total_steps=0,
            message=("Errore" if result_msg.startswith("Error") else "Completato"),
        )
    return result_msg


VISION_PORT = int(os.getenv("NEXXXT_VISION_PORT", "8190"))
VISION_URL = f"http://127.0.0.1:{VISION_PORT}"


def _is_vision_worker_online() -> bool:
    try:
        r = httpx.get(f"{VISION_URL}/health", timeout=1.0)
        return r.status_code == 200
    except Exception:
        return False


def _stop_vision_worker() -> None:
    if _is_vision_worker_online():
        _stop_port(VISION_PORT, wait_s=0.5)


def _ensure_vision_worker(py: Path) -> bool:
    if _is_vision_worker_online():
        return True
    cache_dir = ROOT_DIR / "models_cache" / "huihui-ai--Huihui-Qwen3-VL-2B-Instruct-abliterated"
    log_dir = ROOT_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_fh = (log_dir / "vision_worker.log").open("wb")
    env = os.environ.copy()
    env["CUDA_VISIBLE_DEVICES"] = ""
    env["HF_HOME"] = str(ROOT_DIR / "models_cache" / "hf_home")
    creationflags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if os.name == "nt"
        else 0
    )
    proc = subprocess.Popen(
        [
            str(py),
            str(PLUGIN_DIR / "vision_runner.py"),
            "--serve",
            "--port",
            str(VISION_PORT),
            "--max-side",
            "560",
            "--idle-timeout",
            "600",
            "--cache-dir",
            str(cache_dir),
        ],
        cwd=str(ROOT_DIR),
        env=env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
    )
    deadline = time.monotonic() + 90.0
    try:
        while time.monotonic() < deadline:
            if _is_vision_worker_online():
                return True
            if proc.poll() is not None:
                return False
            time.sleep(0.5)
        return False
    finally:
        try:
            log_fh.close()
        except Exception:
            pass


def _run_inspect_image(
    config: AgentConfig,
    image_path: str,
    question: str = "",
) -> str:
    py = _find_image_python()
    if py is None:
        return "Error: `.venv-image` environment is not installed yet."

    raw = Path(image_path.strip())
    candidates = [raw] if raw.is_absolute() else [config.workspace / raw, ROOT_DIR / ".nexxxt_uploads" / raw, ROOT_DIR / raw]
    img_file = next((c.resolve() for c in candidates if c.is_file()), None)
    if img_file is None:
        return f"Error: Image file not found: {image_path}"

    cache_dir = ROOT_DIR / "models_cache" / "huihui-ai--Huihui-Qwen3-VL-2B-Instruct-abliterated"
    q = (question or "").strip() or (
        "Descrivi questa immagine nel dettaglio in italiano, includendo ogni elemento visibile, "
        "colori, espressioni, pose, testi, layout UI o eventuali errori."
    )
    cmd = [
        str(py),
        str(PLUGIN_DIR / "vision_runner.py"),
        "--image",
        str(img_file),
        "--question",
        q,
        "--device",
        "cuda",
        "--max-side",
        "1024",
        "--max-tokens",
        "1280",
        "--cache-dir",
        str(cache_dir),
    ]
    env = os.environ.copy()
    env["HF_HOME"] = str(ROOT_DIR / "models_cache" / "hf_home")

    port = _strata_port(config)
    strata_was_running = _stop_strata(port)
    result_msg = ""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(config.workspace),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "unknown error").strip()[-1200:]
            result_msg = f"Error inspecting image (exit={proc.returncode}):\n{err}"
        else:
            result_msg = (proc.stdout or "").strip() or "No description returned by vision model."
    except subprocess.TimeoutExpired:
        result_msg = "Error: `inspect_image` timed out on GPU."
    finally:
        if strata_was_running:
            if not _start_strata(config):
                result_msg += f"\nWarning: Strata failed to come back online on port {port}."
    return result_msg


def get_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "generate_image",
                "description": (
                    "Generate or edit an image locally using Qwen-Image-2.1 (Diffusers) or ComfyUI. "
                    "Automatically pauses Strata to free GPU VRAM, runs generation, and restarts Strata when done."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string", "description": "Detailed visual prompt or edit instruction."},
                        "output_path": {"type": "string", "description": "Output PNG path inside the workspace (e.g. 'assets/logo.png')."},
                        "width": {"type": "integer", "description": "Image width (default 1024)."},
                        "height": {"type": "integer", "description": "Image height (default 1024)."},
                        "steps": {"type": "integer", "description": "Inference steps (default 30)."},
                        "seed": {"type": "integer", "description": "Random seed (default 42)."},
                        "backend": {"type": "string", "enum": ["auto", "diffusers", "comfyui"], "description": "Engine backend (default 'auto')."},
                        "input_images": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional reference/source image paths for editing.",
                        },
                    },
                    "required": ["prompt", "output_path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "generate_video",
                "description": (
                    "Generate an uncensored MP4 video locally using Wan 2.1 14B GGUF via ComfyUI "
                    "(supports both Text-to-Video and Image-to-Video when `input_image` is provided). "
                    "Automatically pauses Strata to free GPU VRAM, renders the MP4, and restarts Strata."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string", "description": "Detailed motion/scene prompt."},
                        "output_path": {"type": "string", "description": "Output MP4 path inside workspace (e.g. 'assets/clip.mp4')."},
                        "input_image": {"type": "string", "description": "Optional source image path for Image-to-Video."},
                        "width": {"type": "integer", "description": "Video width (default 640, or 368 for portrait; optimized for RTX 4060 8GB)."},
                        "height": {"type": "integer", "description": "Video height (default 368, or 640 for portrait)."},
                        "frames": {"type": "integer", "description": "Frame count (default 121 = ~10s at 12fps, max 321)."},
                        "fps": {"type": "integer", "description": "Frame rate (default 12)."},
                        "steps": {"type": "integer", "description": "Inference steps (default 4 with CausVid LoRA, max 6; 16 otherwise)."},
                        "seed": {"type": "integer", "description": "Random seed (default 42)."},
                    },
                    "required": ["prompt", "output_path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "inspect_image",
                "description": (
                    "Inspect and understand an image, screenshot, or photo locally on RTX 4060 GPU using Huihui-Qwen3-VL-2B-Instruct-abliterated "
                    "(uncensored, full untruncated description; automatically pauses and restarts Strata). Use this whenever the user attaches or asks about an image."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "image_path": {"type": "string", "description": "Path to the image file (workspace-relative or absolute)."},
                        "question": {"type": "string", "description": "Specific question or what to look for in the image."},
                    },
                    "required": ["image_path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_comfyui_workflow",
                "description": (
                    "Run a ComfyUI API workflow JSON locally via http://127.0.0.1:8188. "
                    "Automatically pauses Strata, starts ComfyUI headless, executes the workflow, saves the PNG, stops ComfyUI, and restarts Strata."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "workflow_json": {"type": "string", "description": "Path to a ComfyUI API workflow JSON file or raw JSON string."},
                        "output_path": {"type": "string", "description": "Output PNG path inside the workspace."},
                    },
                    "required": ["workflow_json", "output_path"],
                },
            },
        },
    ]


def execute(name: str, args: dict[str, Any], config: AgentConfig) -> str:
    if name == "generate_image":
        return _run_image_generation(
            config=config,
            prompt=str(args["prompt"]),
            output_path=str(args["output_path"]),
            width=int(args.get("width", 1024)),
            height=int(args.get("height", 1024)),
            steps=int(args.get("steps", 30)),
            seed=int(args.get("seed", 42)),
            input_images=list(args.get("input_images") or []),
            backend=str(args.get("backend", "auto")),
        )
    if name == "generate_video":
        return _run_video_generation(
            config=config,
            prompt=str(args["prompt"]),
            output_path=str(args["output_path"]),
            input_image=str(args.get("input_image", "")),
            width=int(args.get("width", 832)),
            height=int(args.get("height", 480)),
            frames=int(args.get("frames", 161)),
            fps=int(args.get("fps", 16)),
            steps=int(args["steps"]) if args.get("steps") is not None else None,
            seed=int(args.get("seed", 42)),
        )
    if name == "inspect_image":
        return _run_inspect_image(
            config=config,
            image_path=str(args["image_path"]),
            question=str(args.get("question", "")),
        )
    if name == "run_comfyui_workflow":
        return _run_comfyui_workflow(
            config=config,
            workflow_json=str(args["workflow_json"]),
            output_path=str(args["output_path"]),
        )
    return f"Error: Unknown plugin tool '{name}'."
