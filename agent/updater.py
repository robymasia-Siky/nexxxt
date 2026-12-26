from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import httpx

from agent.config import AgentConfig
from agent.memory import MemoryManager

VERSION_FILE = ".nexxxt_version.json"
PROFILE_FILE = ".nexxxt_profile.json"

# Directories and files preserved when applying a ZIP update from GitHub
PRESERVED_PREFIXES = (
    ".git/",
    ".venv/",
    ".venv-image/",
    "ComfyUI/",
    "models_cache/",
    "sessions/",
    "memory/",
    "logs/",
    ".nexxxt_browser_profile/",
    ".nexxxt_uploads/",
)
PRESERVED_EXACT = {
    ".env",
    VERSION_FILE,
    PROFILE_FILE,
}


def _run_git(root_dir: Path, *args: str, timeout: int = 20) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except Exception as exc:
        return 1, "", str(exc)


def parse_github_repo(url_or_slug: str) -> str:
    """Extract `owner/repo` from a GitHub URL or slug."""
    raw = (url_or_slug or "").strip()
    if not raw:
        return ""
    m = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$", raw, re.IGNORECASE)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", raw):
        return raw
    return ""


def detect_github_repo(root_dir: Path, configured_repo: str = "") -> str:
    slug = parse_github_repo(configured_repo)
    if slug:
        return slug
    vfile = root_dir / VERSION_FILE
    if vfile.is_file():
        try:
            data = json.loads(vfile.read_text(encoding="utf-8"))
            slug = parse_github_repo(str(data.get("repo", "")))
            if slug:
                return slug
        except Exception:
            pass
    if (root_dir / ".git").exists():
        rc, out, _ = _run_git(root_dir, "remote", "get-url", "origin")
        if rc == 0 and out:
            slug = parse_github_repo(out)
            if slug:
                return slug
    return ""


def get_local_version_info(root_dir: Path) -> dict[str, Any]:
    sha = ""
    if (root_dir / ".git").exists():
        rc, out, _ = _run_git(root_dir, "rev-parse", "HEAD")
        if rc == 0:
            sha = out
    vfile = root_dir / VERSION_FILE
    file_meta: dict[str, Any] = {}
    if vfile.is_file():
        try:
            file_meta = json.loads(vfile.read_text(encoding="utf-8"))
        except Exception:
            file_meta = {}
    if not sha:
        sha = str(file_meta.get("sha", ""))

    version = "0.1.0"
    pyproject = root_dir / "pyproject.toml"
    if pyproject.is_file():
        m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject.read_text(encoding="utf-8", errors="replace"), re.MULTILINE)
        if m:
            version = m.group(1)

    return {
        "version": version,
        "sha": sha,
        "short_sha": sha[:7] if sha else "local",
        "is_git": (root_dir / ".git").exists(),
        "repo": detect_github_repo(root_dir),
    }


def check_for_updates(root_dir: Path, repo: str = "", branch: str = "main") -> dict[str, Any]:
    """Check GitHub for newer commits compared to local HEAD / recorded SHA."""
    local = get_local_version_info(root_dir)
    target_repo = parse_github_repo(repo) or local.get("repo", "")
    target_branch = (branch or "main").strip() or "main"

    if not target_repo:
        return {
            "ok": False,
            "configured": False,
            "update_available": False,
            "local_sha": local["sha"],
            "local_short": local["short_sha"],
            "remote_sha": "",
            "remote_short": "",
            "repo": "",
            "branch": target_branch,
            "message": "Repository GitHub non configurato (imposta `origin` o NEXXXT_GITHUB_REPO).",
        }

    # If git repo, try fast git ls-remote first or GitHub API for commit details
    api_url = f"https://api.github.com/repos/{target_repo}/commits/{target_branch}"
    try:
        with httpx.Client(timeout=8.0, headers={"User-Agent": "nexxxt-updater/1.0", "Accept": "application/vnd.github+json"}) as client:
            resp = client.get(api_url)
            if resp.status_code != 200:
                return {
                    "ok": False,
                    "configured": True,
                    "update_available": False,
                    "local_sha": local["sha"],
                    "local_short": local["short_sha"],
                    "remote_sha": "",
                    "remote_short": "",
                    "repo": target_repo,
                    "branch": target_branch,
                    "message": f"GitHub API HTTP {resp.status_code}",
                }
            payload = resp.json()
    except Exception as exc:
        return {
            "ok": False,
            "configured": True,
            "update_available": False,
            "local_sha": local["sha"],
            "local_short": local["short_sha"],
            "remote_sha": "",
            "remote_short": "",
            "repo": target_repo,
            "branch": target_branch,
            "message": f"Errore controllo aggiornamenti: {exc}",
        }

    remote_sha = str(payload.get("sha", ""))
    commit_info = payload.get("commit") or {}
    commit_msg = str(commit_info.get("message", "")).splitlines()[0] if commit_info.get("message") else ""
    commit_date = str((commit_info.get("committer") or {}).get("date", ""))

    local_sha = local["sha"]
    update_available = bool(remote_sha and remote_sha != local_sha)
    return {
        "ok": True,
        "configured": True,
        "update_available": update_available,
        "local_sha": local_sha,
        "local_short": local["short_sha"],
        "remote_sha": remote_sha,
        "remote_short": remote_sha[:7] if remote_sha else "",
        "commit_message": commit_msg,
        "commit_date": commit_date,
        "repo": target_repo,
        "branch": target_branch,
        "mode": "git" if local["is_git"] else "zip",
        "message": "Nuovo aggiornamento disponibile!" if update_available else "Sei già all'ultima versione.",
    }


def _should_preserve(rel_posix: str) -> bool:
    if rel_posix in PRESERVED_EXACT:
        return True
    return any(rel_posix.startswith(prefix) for prefix in PRESERVED_PREFIXES)


def apply_update(root_dir: Path, repo: str = "", branch: str = "main") -> dict[str, Any]:
    """Apply the latest update from GitHub via `git pull` or archive ZIP overlay."""
    status = check_for_updates(root_dir, repo=repo, branch=branch)
    if not status.get("ok"):
        return {"ok": False, "updated": False, "restart_required": False, "message": status.get("message", "Controllo fallito.")}

    target_repo = status["repo"]
    target_branch = status["branch"]
    remote_sha = status["remote_sha"]

    if (root_dir / ".git").exists():
        rc, out, err = _run_git(root_dir, "pull", "--ff-only", "origin", target_branch, timeout=60)
        if rc != 0:
            return {
                "ok": False,
                "updated": False,
                "restart_required": False,
                "message": f"git pull fallito: {err or out}",
            }
    else:
        zip_url = f"https://github.com/{target_repo}/archive/refs/heads/{target_branch}.zip"
        try:
            with httpx.Client(timeout=60.0, follow_redirects=True, headers={"User-Agent": "nexxxt-updater/1.0"}) as client:
                zresp = client.get(zip_url)
                zresp.raise_for_status()
                zbytes = zresp.content
            with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
                names = [n for n in zf.namelist() if not n.endswith("/")]
                if not names:
                    return {"ok": False, "updated": False, "restart_required": False, "message": "Archivio GitHub vuoto."}
                top_prefix = names[0].split("/", 1)[0] + "/"
                for member in names:
                    if not member.startswith(top_prefix):
                        continue
                    rel_posix = member[len(top_prefix):]
                    if not rel_posix or _should_preserve(rel_posix):
                        continue
                    dest = (root_dir / rel_posix).resolve()
                    if not str(dest).startswith(str(root_dir.resolve())):
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src, dest.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
        except Exception as exc:
            return {"ok": False, "updated": False, "restart_required": False, "message": f"Errore download/estrazione ZIP: {exc}"}

    # Record installed SHA & repo
    try:
        (root_dir / VERSION_FILE).write_text(
            json.dumps({"repo": target_repo, "branch": target_branch, "sha": remote_sha}, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass

    # Refresh dependencies if uv is available
    uv_exe = shutil.which("uv")
    if uv_exe:
        try:
            subprocess.run(
                [uv_exe, "sync"],
                cwd=str(root_dir),
                capture_output=True,
                timeout=90,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
        except Exception:
            pass

    return {
        "ok": True,
        "updated": True,
        "restart_required": True,
        "remote_sha": remote_sha,
        "message": f"Aggiornato a {remote_sha[:7]}! Riavvio in corso...",
    }


def get_user_profile(root_dir: Path) -> dict[str, Any]:
    pfile = root_dir / PROFILE_FILE
    data: dict[str, Any] = {"user_name": "", "onboarding_completed": False}
    if pfile.is_file():
        try:
            loaded = json.loads(pfile.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        except Exception:
            pass
    # Fallback: check global memory if user_name wasn't explicitly set in profile yet
    if not data.get("user_name"):
        mem_file = root_dir / "memory" / "global_memory.json"
        if mem_file.is_file():
            try:
                raw = mem_file.read_text(encoding="utf-8", errors="replace")
                m = re.search(r"si chiama\s+([A-Za-z0-9_À-ÿ-]+)", raw)
                if m:
                    data["user_name"] = m.group(1)
            except Exception:
                pass
    return data


def save_user_profile(root_dir: Path, user_name: str | None = None, onboarding_completed: bool | None = None) -> dict[str, Any]:
    current = get_user_profile(root_dir)
    if user_name is not None:
        clean_name = user_name.strip()
        current["user_name"] = clean_name
        if clean_name:
            MemoryManager(root_dir).add_lesson(
                f"L utente e creatore di nexxxt si chiama {clean_name} — chiamalo sempre per nome ({clean_name}).",
                scope="global",
                source="mentor",
            )
    if onboarding_completed is not None:
        current["onboarding_completed"] = bool(onboarding_completed)
    (root_dir / PROFILE_FILE).write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
    return current


def _find_strata_exe() -> str:
    found = shutil.which("strata")
    if found:
        return found
    local_cmd = Path(os.getenv("LOCALAPPDATA", "")) / "Strata" / "terminal" / "current" / "bin" / "strata.cmd"
    if local_cmd.is_file():
        return str(local_cmd)
    return ""


REQUIRED_LLM_MODEL = "qwen4-35b-a3b-gsq-rco-iq3_xxs-abliterated"
REQUIRED_IMAGE_REPO = "Noctaluna/Noct-Q-Uncensored-Qwen-Image-2.1"
REQUIRED_IMAGE_FILES = (
    ("unet", "NoctQ_V4_int8_convrot.safetensors"),
    ("text_encoders", "qwen3vl_8b_w4a8.safetensors"),
    ("vae", "qwen_image_2.1_vae_bf16.safetensors"),
)


def get_setup_diagnostics(root_dir: Path, config: AgentConfig, strata_online: bool = False) -> dict[str, Any]:
    """Inspect local readiness for exact Strata LLM, ComfyUI/.venv-image, exact image models, and user profile."""
    strata_exe = _find_strata_exe()
    strata_profile_local = Path(os.getenv("LOCALAPPDATA", "")) / "Strata" / "install" / f"strata-{REQUIRED_LLM_MODEL}.json"
    strata_installed = bool(strata_exe) and (strata_profile_local.is_file() or (root_dir / "start-strata.ps1").is_file())

    venv_py = root_dir / ".venv-image" / "Scripts" / "python.exe"
    image_venv_ready = venv_py.is_file()

    comfy_main = root_dir / "ComfyUI" / "main.py"
    comfyui_ready = comfy_main.is_file()

    image_files_status: dict[str, bool] = {}
    for subdir, fname in REQUIRED_IMAGE_FILES:
        p = root_dir / "ComfyUI" / "models" / subdir / fname
        image_files_status[fname] = p.is_file() and p.stat().st_size > 0
    image_models_ready = all(image_files_status.values())

    profile = get_user_profile(root_dir)
    all_ready = (strata_online or strata_installed) and image_venv_ready and comfyui_ready and image_models_ready
    needs_onboarding = not bool(profile.get("onboarding_completed")) and not all_ready

    return {
        "strata_installed": strata_installed,
        "strata_online": strata_online,
        "required_llm_model": REQUIRED_LLM_MODEL,
        "required_image_repo": REQUIRED_IMAGE_REPO,
        "image_files_status": image_files_status,
        "image_venv_ready": image_venv_ready,
        "comfyui_ready": comfyui_ready,
        "image_models_ready": image_models_ready,
        "all_ready": all_ready,
        "needs_onboarding": needs_onboarding,
        "user_name": profile.get("user_name", ""),
        "onboarding_completed": bool(profile.get("onboarding_completed")),
        "image_model": REQUIRED_IMAGE_REPO,
        "version": get_local_version_info(root_dir),
    }


def restart_current_process(root_dir: Path | None = None) -> None:
    """Spawn a delayed fresh `qwen4-app` process (after port 8765 is freed) and exit current one."""
    base_dir = root_dir or Path(__file__).resolve().parent.parent
    log_dir = base_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "web_restart.log"
    py = sys.executable

    if os.name == "nt":
        ps_cmd = (
            f"Start-Sleep -Milliseconds 1500; "
            f"& '{py}' -m agent.web_app *>> '{log_file}'"
        )
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            cwd=str(base_dir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=creationflags,
        )
    else:
        sh_cmd = f"sleep 1.5 && '{py}' -m agent.web_app >> '{log_file}' 2>&1"
        subprocess.Popen(
            ["bash", "-lc", sh_cmd],
            cwd=str(base_dir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
    os._exit(0)
