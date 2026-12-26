from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from agent.config import AgentConfig

_PUBLISH_CLICK_RE = re.compile(
    r"\b(pubblica|publish|post|programma|schedule|invia|submit|condividi|share|delete|elimina)\b",
    re.IGNORECASE,
)


def needs_browser_account_approval(name: str, args: dict[str, Any]) -> str | None:
    """Return an approval reason when a browser action enters an account or publishes content."""
    if name == "browser_request_login":
        site = str(args.get("url", "") or args.get("site", "")).strip()
        reason = str(args.get("reason", "accesso all'account")).strip()
        return f"Permesso d'ingresso su {site or 'account web'}: {reason}"
    if name == "browser_click":
        target = str(args.get("selector_or_text", "")).strip()
        if _PUBLISH_CLICK_RE.search(target):
            return f"Conferma pubblicazione/invio definitivo sull'account ('{target}')"
    return None


class BrowserSession:
    """Persistent Playwright browser session (uses installed Edge or Chrome)."""

    def __init__(self, profile_dir: Path) -> None:
        self.profile_dir = profile_dir
        self._playwright: Any = None
        self._context: Any = None
        self._page: Any = None

    def _ensure_page(self) -> Any:
        if self._page is not None and not self._page.is_closed():
            return self._page

        from playwright.sync_api import sync_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        if self._playwright is None:
            self._playwright = sync_playwright().start()

        last_err: Exception | None = None
        for channel in ("msedge", "chrome", None):
            try:
                kwargs: dict[str, Any] = {
                    "user_data_dir": str(self.profile_dir),
                    "headless": False,
                    "viewport": {"width": 1280, "height": 800},
                }
                if channel is not None:
                    kwargs["channel"] = channel
                self._context = self._playwright.chromium.launch_persistent_context(**kwargs)
                self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
                return self._page
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"Could not launch browser: {last_err}")

    def open(self, url: str) -> str:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        try:
            page = self._ensure_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            return f"Opened: {page.url}\nTitle: {page.title()}"
        except Exception as exc:
            return f"Error opening URL: {exc}"

    def snapshot(self) -> str:
        try:
            page = self._ensure_page()
            title = page.title()
            url = page.url
            text = page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 4000)")
            elements = page.evaluate(
                """() => {
                    const els = Array.from(document.querySelectorAll('a, button, input, textarea, select, [contenteditable="true"], [role="button"], [role="textbox"]'));
                    return els.slice(0, 60).map((el, i) => {
                        const tag = el.tagName.toLowerCase();
                        const id = el.id ? '#' + el.id : '';
                        const name = el.getAttribute('name') ? `[name="${el.getAttribute('name')}"]` : '';
                        const type = el.getAttribute('type') ? `[type="${el.getAttribute('type')}"]` : '';
                        const ce = el.getAttribute('contenteditable') === 'true' ? '[contenteditable="true"]' : '';
                        const placeholder = el.getAttribute('placeholder') || el.getAttribute('aria-label') || '';
                        const label = (el.innerText || el.value || placeholder || '').trim().replace(/\\s+/g, ' ').slice(0, 60);
                        return `${i + 1}. <${tag}${id}${name}${type}${ce}> ${label}`;
                    });
                }"""
            )
            elem_block = "\n".join(elements) if elements else "(none)"
            return f"URL: {url}\nTitle: {title}\n\nInteractive elements:\n{elem_block}\n\nPage text:\n{text}"
        except Exception as exc:
            return f"Error taking browser snapshot: {exc}"

    def click(self, selector_or_text: str) -> str:
        try:
            page = self._ensure_page()
            target = selector_or_text.strip()
            try:
                page.locator(target).first.click(timeout=5000)
            except Exception:
                page.get_by_text(target, exact=False).first.click(timeout=5000)
            page.wait_for_timeout(800)
            return f"Clicked '{target}'. Current URL: {page.url}"
        except Exception as exc:
            return f"Error clicking '{selector_or_text}': {exc}"

    def type_text(self, selector: str, text: str, press_enter: bool = False) -> str:
        try:
            page = self._ensure_page()
            loc = page.locator(selector).first
            loc.click(timeout=5000)
            try:
                loc.fill(text, timeout=4000)
            except Exception:
                # Fallback for React/Draft.js contenteditable editors (e.g. TikTok Studio caption)
                page.keyboard.press("Control+A")
                page.keyboard.press("Backspace")
                page.keyboard.insert_text(text)
            if press_enter:
                page.keyboard.press("Enter")
                page.wait_for_timeout(1000)
            return f"Typed into '{selector}' (press_enter={press_enter}). URL: {page.url}"
        except Exception as exc:
            return f"Error typing into '{selector}': {exc}"

    def wait(self, seconds: float = 2.0) -> str:
        try:
            page = self._ensure_page()
            ms = max(200, min(int(float(seconds) * 1000), 30000))
            page.wait_for_timeout(ms)
            return f"Waited {ms / 1000:.1f}s. Current URL: {page.url}"
        except Exception as exc:
            return f"Error waiting: {exc}"

    def request_login(self, url: str, reason: str = "") -> str:
        """Open/focus the visible browser on `url` after user granted entry permission."""
        try:
            if url and not url.startswith(("http://", "https://")):
                url = "https://" + url
            page = self._ensure_page()
            if url:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                page.bring_to_front()
            except Exception:
                pass
            return (
                f"Entry permission granted and browser ready on: {page.url}\n"
                f"Title: {page.title()}\n"
                f"Reason: {reason or 'account access'}\n"
                "Call `browser_snapshot` next to inspect the logged-in state."
            )
        except Exception as exc:
            return f"Error opening account page '{url}': {exc}"

    def screenshot(self, config: AgentConfig, path: str = "browser_screenshot.png") -> str:
        try:
            page = self._ensure_page()
            out = Path(path)
            if not out.is_absolute():
                out = config.workspace / out
            out.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(out))
            return f"Saved browser screenshot to {out}"
        except Exception as exc:
            return f"Error taking browser screenshot: {exc}"

    def upload_file(self, config: AgentConfig, selector: str, file_path: str) -> str:
        try:
            target = Path(file_path).expanduser()
            if not target.is_absolute():
                target = config.workspace / target
            target = target.resolve()
            if not target.exists() or not target.is_file():
                return f"Error: File not found: {target}"
            page = self._ensure_page()
            page.locator(selector).first.set_input_files(str(target), timeout=10000)
            page.wait_for_timeout(1000)
            return f"Uploaded '{target.name}' via selector '{selector}'. URL: {page.url}"
        except Exception as exc:
            return f"Error uploading file '{file_path}': {exc}"

    def close(self) -> str:
        try:
            if self._context is not None:
                self._context.close()
                self._context = None
                self._page = None
            if self._playwright is not None:
                self._playwright.stop()
                self._playwright = None
            return "Browser closed."
        except Exception as exc:
            return f"Error closing browser: {exc}"


def get_browser_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "browser_open",
                "description": "Open a URL in a visible persistent Edge/Chrome browser window (logins are preserved).",
                "parameters": {
                    "type": "object",
                    "properties": {"url": {"type": "string", "description": "URL to open."}},
                    "required": ["url"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "browser_snapshot",
                "description": "Inspect the current browser page: URL, title, interactive elements, and visible text.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "browser_click",
                "description": "Click an element on the current browser page by CSS selector or visible text.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "selector_or_text": {"type": "string", "description": "CSS selector or visible text."}
                    },
                    "required": ["selector_or_text"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "browser_type",
                "description": "Fill text into an input/textarea on the current browser page.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "selector": {"type": "string", "description": "CSS selector for the input element."},
                        "text": {"type": "string", "description": "Text to enter."},
                        "press_enter": {"type": "boolean", "description": "Press Enter after typing."},
                    },
                    "required": ["selector", "text"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "browser_screenshot",
                "description": "Save a screenshot of the current browser page.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Output PNG path (default 'browser_screenshot.png')."}
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "browser_upload_file",
                "description": "Upload a local file (e.g., .mp4 video, image, document) to an <input type='file'> element on the current browser page.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "selector": {
                            "type": "string",
                            "description": "CSS selector for the file input (e.g. \"input[type='file']\").",
                        },
                        "file_path": {
                            "type": "string",
                            "description": "Local file path to upload (absolute or relative to workspace).",
                        },
                    },
                    "required": ["selector", "file_path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "browser_wait",
                "description": "Wait for a number of seconds (0.2-30) on the current browser page (e.g. while a video uploads).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "seconds": {"type": "number", "description": "Seconds to wait (default 3)."}
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "browser_request_login",
                "description": (
                    "Ask the user for explicit entry permission (and let them log in / solve 2FA or CAPTCHA in the visible browser window) "
                    "before accessing or publishing on their personal account (TikTok, YouTube, Instagram, X, etc.)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Account or upload URL to open (e.g. https://www.tiktok.com/tiktokstudio/upload)."},
                        "reason": {"type": "string", "description": "Clear explanation of what you are about to do on the user's account."},
                    },
                    "required": ["url", "reason"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "browser_close",
                "description": "Close the persistent browser session.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    ]
