from __future__ import annotations

from typing import Any

import httpx
from bs4 import BeautifulSoup
from ddgs import DDGS


def web_search(query: str, max_results: int = 5) -> str:
    """Search the web via DuckDuckGo and return concise results."""
    try:
        results = list(DDGS().text(query, max_results=min(max_results, 10)))
    except Exception as exc:
        return f"Error running web search: {exc}"

    if not results:
        return "No results found."

    formatted: list[str] = []
    for idx, item in enumerate(results, start=1):
        title = item.get("title", "No title")
        href = item.get("href", "")
        body = item.get("body", "")
        formatted.append(f"{idx}. {title}\n   URL: {href}\n   {body}")
    return "\n\n".join(formatted)


def fetch_url(url: str) -> str:
    """Fetch a web page and extract readable text."""
    try:
        resp = httpx.get(
            url,
            follow_redirects=True,
            timeout=20.0,
            headers={"User-Agent": "Mozilla/5.0 (compatible; Qwen4Agent/0.1)"},
        )
        resp.raise_for_status()
    except Exception as exc:
        return f"Error fetching URL: {exc}"

    content_type = resp.headers.get("content-type", "")
    if "html" not in content_type.lower():
        text = resp.text
    else:
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())

    if len(text) > 10000:
        text = text[:10000] + "\n... (truncated)"
    return text or "(empty page)"


def get_web_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "Search the web for documentation, errors, libraries, or facts.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query."},
                        "max_results": {"type": "integer", "description": "Max results (default 5)."},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "fetch_url",
                "description": "Fetch and extract readable text from a URL.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "HTTP/HTTPS URL to fetch."},
                    },
                    "required": ["url"],
                },
            },
        },
    ]
