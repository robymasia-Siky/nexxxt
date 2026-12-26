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
                        if ctype in {"VAEDecode", "SaveImage"}:
                            _update_img_gen(
                                online=True,
                                running=True,
                                phase="saving",
                                percent=99,
                                message="Decodifica e salvataggio...",
                            )
    except Exception:
        pass


def _submit_comfyui_workflow(workflow: dict[str, Any], out_path: Path, timeout_s: float = 300.0) -> str:
    """Submit an API-format workflow dict to ComfyUI, wait for completion, and save output PNG."""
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
                            images = node_out.get("images") or []
                            if images:
                                img_info = images[0]
                                view_resp = client.get(
                                    f"{COMFYUI_URL}/view",
                                    params={
                                        "filename": img_info["filename"],
                                        "subfolder": img_info.get("subfolder", ""),
                                        "type": img_info.get("type", "output"),
                                    },
                                )
                                view_resp.raise_for_status()
                                out_path.parent.mkdir(parents=True, exist_ok=True)
                                out_path.write_bytes(view_resp.content)
                                return f"Generated image via ComfyUI saved to: {out_path}"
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

    out = Path(output_path)
    if not out.is_absolute():
        out = (config.workspace / out).resolve()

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

    out = Path(output_path)
    if not out.is_absolute():
        out = (config.workspace / out).resolve()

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
    if name == "run_comfyui_workflow":
        return _run_comfyui_workflow(
            config=config,
            workflow_json=str(args["workflow_json"]),
            output_path=str(args["output_path"]),
        )
    return f"Error: Unknown plugin tool '{name}'."
