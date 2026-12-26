from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Any


class StdioMCPServer:
    """Minimal thread-safe stdio JSON-RPC 2.0 client for MCP servers."""

    def __init__(self, name: str, command: str, args: list[str] | None = None, env: dict[str, str] | None = None) -> None:
        self.name = name
        self.command = command
        self.args = args or []
        self.env = env
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._next_id = 1
        self.tools: list[dict[str, Any]] = []
        self.tool_names: set[str] = set()
        self.error: str | None = None

    def start(self) -> bool:
        try:
            self._proc = subprocess.Popen(
                [self.command, *self.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            self._request(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "nexxxt", "version": "0.1.0"},
                },
            )
            self._notify("notifications/initialized", {})
            listed = self._request("tools/list", {})
            raw_tools = listed.get("tools", []) if isinstance(listed, dict) else []
            self.tools = []
            self.tool_names = set()
            for t in raw_tools:
                tname = str(t.get("name", ""))
                if not tname:
                    continue
                desc = str(t.get("description", "") or "")[:220]
                schema = t.get("inputSchema") or {"type": "object", "properties": {}}
                self.tools.append(
                    {
                        "type": "function",
                        "function": {
                            "name": tname,
                            "description": desc,
                            "parameters": schema,
                        },
                    }
                )
                self.tool_names.add(tname)
            self.error = None
            return True
        except Exception as exc:
            self.error = str(exc)
            self.close()
            return False

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            return
        msg = json.dumps({"jsonrpc": "2.0", "method": method, "params": params})
        self._proc.stdin.write(msg + "\n")
        self._proc.stdin.flush()

    def _request(self, method: str, params: dict[str, Any]) -> Any:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError(f"MCP server '{self.name}' is not running.")
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            msg = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
            self._proc.stdin.write(msg + "\n")
            self._proc.stdin.flush()

            while True:
                line = self._proc.stdout.readline()
                if not line:
                    raise RuntimeError(f"MCP server '{self.name}' closed stdout unexpectedly.")
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if data.get("id") == req_id:
                    if "error" in data:
                        raise RuntimeError(f"MCP error: {data['error']}")
                    return data.get("result")

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        try:
            result = self._request("tools/call", {"name": tool_name, "arguments": arguments})
            if not isinstance(result, dict):
                return str(result)
            parts: list[str] = []
            for item in result.get("content", []):
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(str(item.get("text", "")))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False))
            text = "\n".join(parts) or "(empty MCP result)"
            if len(text) > 10000:
                text = text[:10000] + "\n... (truncated)"
            return text
        except Exception as exc:
            return f"Error calling MCP tool '{tool_name}' on '{self.name}': {exc}"

    def close(self) -> None:
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:
                pass
            self._proc = None


class MCPManager:
    """Manages all configured stdio MCP servers for nexxxt."""

    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path
        self.servers: dict[str, StdioMCPServer] = {}
        self.reload()

    def reload(self) -> None:
        self.close_all()
        if not self.config_path.exists():
            return
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            return
        entries = raw.get("mcpServers", {})
        if not isinstance(entries, dict):
            return
        for name, cfg in entries.items():
            if not isinstance(cfg, dict) or not cfg.get("enabled", True):
                continue
            cmd = str(cfg.get("command", "")).strip()
            if not cmd:
                continue
            args = [str(a) for a in cfg.get("args", [])]
            srv = StdioMCPServer(name=name, command=cmd, args=args)
            srv.start()
            self.servers[name] = srv

    def get_tool_schemas(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for srv in self.servers.values():
            if srv.error is None:
                out.extend(srv.tools)
        return out

    def execute_tool(self, name: str, args: dict[str, Any]) -> str | None:
        for srv in self.servers.values():
            if srv.error is None and name in srv.tool_names:
                return srv.call_tool(name, args)
        return None

    def summary(self) -> dict[str, Any]:
        return {
            "servers": [
                {
                    "name": srv.name,
                    "connected": srv.error is None and srv._proc is not None,
                    "tools_count": len(srv.tools),
                    "error": srv.error,
                }
                for srv in self.servers.values()
            ]
        }

    def close_all(self) -> None:
        for srv in self.servers.values():
            srv.close()
        self.servers.clear()
