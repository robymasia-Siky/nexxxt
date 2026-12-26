from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from agent.config import AgentConfig


def open_app(target: str) -> str:
    """Launch a Windows application, file, or URL."""
    escaped = target.replace("'", "''")
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", f"Start-Process '{escaped}'"],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        return f"Launched: {target}"
    except Exception as exc:
        return f"Error launching '{target}': {exc}"


def list_running_apps() -> str:
    """List running desktop apps with visible window titles."""
    cmd = (
        "Get-Process | Where-Object { $_.MainWindowTitle } | "
        "Select-Object ProcessName, Id, MainWindowTitle | Format-Table -AutoSize | Out-String -Width 160"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="utf-8",
            errors="replace",
        )
        return proc.stdout.strip() or "(no visible windows)"
    except Exception as exc:
        return f"Error listing apps: {exc}"


def focus_window(title_substring: str) -> str:
    """Bring a window whose title matches title_substring to the foreground."""
    escaped = title_substring.replace("'", "''")
    cmd = (
        f"$p = Get-Process | Where-Object {{ $_.MainWindowTitle -like '*{escaped}*' }} | Select-Object -First 1; "
        "if (-not $p) { 'NOT_FOUND' } else { "
        "$ws = New-Object -ComObject WScript.Shell; "
        "$null = $ws.AppActivate($p.Id); "
        "\"FOCUSED: $($p.ProcessName) - $($p.MainWindowTitle)\" }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True,
            text=True,
            timeout=10,
            encoding="utf-8",
            errors="replace",
        )
        return proc.stdout.strip() or "No matching window."
    except Exception as exc:
        return f"Error focusing window: {exc}"


def desktop_screenshot(config: AgentConfig, path: str = "desktop_screenshot.png") -> str:
    """Take a screenshot of the primary Windows desktop."""
    try:
        from PIL import ImageGrab

        out = Path(path)
        if not out.is_absolute():
            out = config.workspace / out
        out.parent.mkdir(parents=True, exist_ok=True)
        img = ImageGrab.grab()
        img.save(out)
        return f"Saved desktop screenshot ({img.size[0]}x{img.size[1]}) to {out}"
    except Exception as exc:
        return f"Error taking desktop screenshot: {exc}"


def gui_click(x: int, y: int, button: str = "left", double: bool = False) -> str:
    """Click the mouse at screen coordinates (x, y)."""
    try:
        import pyautogui

        pyautogui.FAILSAFE = True
        if double:
            pyautogui.doubleClick(x=x, y=y, button=button)
        else:
            pyautogui.click(x=x, y=y, button=button)
        return f"Clicked ({x}, {y}) button={button} double={double}"
    except Exception as exc:
        return f"Error clicking screen: {exc}"


def gui_type(text: str, press_enter: bool = False) -> str:
    """Type text into the currently focused window."""
    try:
        import pyautogui

        pyautogui.FAILSAFE = True
        pyautogui.write(text, interval=0.02)
        if press_enter:
            pyautogui.press("enter")
        return f"Typed {len(text)} chars (press_enter={press_enter})"
    except Exception as exc:
        return f"Error typing text: {exc}"


def gui_hotkey(keys: list[str]) -> str:
    """Press a keyboard shortcut (e.g. ['ctrl', 's'] or ['alt', 'tab'])."""
    try:
        import pyautogui

        pyautogui.FAILSAFE = True
        pyautogui.hotkey(*keys)
        return f"Pressed hotkey: {'+'.join(keys)}"
    except Exception as exc:
        return f"Error pressing hotkey: {exc}"


def shutdown_nexxxt(close_strata: bool = True, delay_seconds: float = 1.5) -> str:
    """Gracefully shut down Strata (port 8080), ComfyUI (8188), and nexxxt itself."""
    def _do_shutdown() -> None:
        time.sleep(max(0.5, delay_seconds))
        ports = [8188]
        if close_strata:
            ports.append(8080)
        for port in ports:
            try:
                subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-Command",
                        f"Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | ForEach-Object {{ Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }}",
                    ],
                    capture_output=True,
                    timeout=10,
                )
            except Exception:
                pass
        os._exit(0)

    threading.Thread(target=_do_shutdown, daemon=True).start()
    return (
        "Shutdown scheduled: nexxxt"
        + (" and Strata (8080)" if close_strata else "")
        + " will close in 1.5 seconds."
    )


def get_desktop_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "open_app",
                "description": "Open a Windows application by name or path (e.g. 'notepad', 'calc', 'code', 'explorer').",
                "parameters": {
                    "type": "object",
                    "properties": {"target": {"type": "string", "description": "App name, executable path, or file."}},
                    "required": ["target"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_running_apps",
                "description": "List running Windows desktop apps that have visible windows.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "focus_window",
                "description": "Bring a running window to the foreground by partial title.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title_substring": {"type": "string", "description": "Part of the window title."}
                    },
                    "required": ["title_substring"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "desktop_screenshot",
                "description": "Capture a screenshot of the Windows desktop.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "description": "Output PNG path."}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "gui_click",
                "description": "Click the mouse at screen coordinates (x, y).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                        "button": {"type": "string", "enum": ["left", "right", "middle"]},
                        "double": {"type": "boolean"},
                    },
                    "required": ["x", "y"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "gui_type",
                "description": "Type text into the currently focused desktop window.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "press_enter": {"type": "boolean"},
                    },
                    "required": ["text"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "gui_hotkey",
                "description": "Press a keyboard shortcut such as ['ctrl', 'c'] or ['alt', 'tab'].",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "keys": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["keys"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "shutdown_nexxxt",
                "description": (
                    "Close and shut down nexxxt itself (and optionally Strata on port 8080). "
                    "ALWAYS call this when the user asks you to close/shut down ('chiuditi', 'spegniti', 'spegni tutto')."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "close_strata": {
                            "type": "boolean",
                            "description": "Also stop Strata server on port 8080 (default true).",
                        },
                    },
                },
            },
        },
    ]
