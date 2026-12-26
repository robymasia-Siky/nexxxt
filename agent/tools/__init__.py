from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from agent.config import AgentConfig
from agent.tools.browser import BrowserSession, get_browser_schemas, needs_browser_account_approval
from agent.tools.desktop import (
    desktop_screenshot,
    focus_window,
    get_desktop_schemas,
    gui_click,
    gui_hotkey,
    gui_type,
    list_running_apps,
    open_app,
    shutdown_nexxxt,
)
from agent.tools.email_tool import get_email_schemas, list_emails, read_email, send_email
from agent.tools.extensions_tools import (
    enable_local_extension,
    get_extension_schemas,
    install_github_extension,
    list_available_extensions,
    search_github_extensions,
)
from agent.tools.memory_tools import get_memory_schemas
from agent.tools.repomap import get_repomap_schemas, repo_map
from agent.tools.self_repair import get_self_repair_schemas, inspect_self_logs, self_repair_patch
from agent.tools.verify import auto_verify, get_verify_schemas
from agent.tools.filesystem import (
    edit_file,
    get_filesystem_schemas,
    grep_search,
    is_system_path,
    list_dir,
    read_file,
    search_files,
    write_file,
)
from agent.tools.planning import PlanState, get_planning_schemas
from agent.tools.shell import get_shell_schemas, needs_system_approval, run_command
from agent.tools.subagent import BatchSubagentRunner, SubagentRunner, get_subagent_schemas
from agent.tools.web import fetch_url, get_web_schemas, web_search

APPROVAL_REQUIRED_TOOLS = {
    "write_file",
    "edit_file",
    "run_command",
    "send_email",
    "open_app",
    "gui_click",
    "gui_type",
    "gui_hotkey",
    "browser_upload_file",
}


class ToolRegistry:
    """Holds tool schemas and dispatches tool calls safely."""

    def __init__(
        self,
        config: AgentConfig,
        plan_state: PlanState,
        subagent_runner: SubagentRunner | None = None,
        batch_subagent_runner: BatchSubagentRunner | None = None,
        read_only: bool = False,
        confirm_callback: Callable[[str, dict[str, Any]], bool] | None = None,
        extensions: Any = None,
        mcp: Any = None,
        memory: Any = None,
        checkpoints: Any = None,
        on_event: Callable[[str, Any], None] | None = None,
    ) -> None:
        self.config = config
        self.plan_state = plan_state
        self.subagent_runner = subagent_runner
        self.batch_subagent_runner = batch_subagent_runner
        self.read_only = read_only
        self.confirm_callback = confirm_callback
        self.extensions = extensions
        self.mcp = mcp
        self.memory = memory
        self.checkpoints = checkpoints
        self.on_event = on_event or (lambda _k, _d: None)
        profile_root = Path(__file__).resolve().parent.parent.parent / ".nexxxt_browser_profile"
        self.browser = BrowserSession(profile_dir=profile_root)

    def schemas(self) -> list[dict[str, Any]]:
        fs = get_filesystem_schemas()
        if self.read_only:
            fs = [
                s
                for s in fs
                if s["function"]["name"] in {"read_file", "list_dir", "search_files", "grep_search"}
            ]
            return fs + get_web_schemas()

        tools = (
            fs
            + get_repomap_schemas()
            + get_verify_schemas()
            + get_shell_schemas()
            + get_web_schemas()
            + get_browser_schemas()
            + get_desktop_schemas()
            + get_email_schemas()
            + get_memory_schemas()
            + get_extension_schemas()
            + get_self_repair_schemas()
            + get_planning_schemas()
        )
        if self.subagent_runner is not None:
            tools += get_subagent_schemas()
        if self.extensions is not None:
            tools += self.extensions.get_plugin_tool_schemas()
        if self.mcp is not None:
            tools += self.mcp.get_tool_schemas()
        return tools

    def execute(self, name: str, args: dict[str, Any]) -> str:
        if self.read_only and name in APPROVAL_REQUIRED_TOOLS | {"spawn_subagent", "spawn_subagents"}:
            return f"Error: Tool '{name}' is disabled in read-only mode."

        # ALWAYS require explicit user approval for actions that can damage Windows OS, even when auto_approve is True
        if self.confirm_callback is not None:
            risk_reason: str | None = None
            if name in {"write_file", "edit_file"} and "path" in args:
                p = Path(args["path"])
                target = p.resolve() if p.is_absolute() else (self.config.workspace / p).resolve()
                if is_system_path(target):
                    risk_reason = f"Scrittura/modifica in cartella di sistema Windows: {target}"
            elif name == "run_command" and "command" in args:
                risk_reason = needs_system_approval(str(args["command"]))
            elif name == "install_github_extension":
                repo = str(args.get("repo", "")).strip()
                why = str(args.get("reason", "")).strip()
                risk_reason = f"Scarica e installa skill/plugin da GitHub: {repo}" + (f" ({why})" if why else "")
            else:
                browser_reason = needs_browser_account_approval(name, args)
                if browser_reason is not None:
                    risk_reason = browser_reason

            if risk_reason is not None:
                decision = self.confirm_callback(
                    f"OPERAZIONE DI SISTEMA ({risk_reason})",
                    args,
                )
                approved = bool(decision[0]) if isinstance(decision, tuple) else bool(decision)
                if not approved:
                    return f"Cancelled by user: system-risk action ({risk_reason}) was not approved."

        if (
            not self.config.auto_approve
            and self.confirm_callback is not None
            and name in APPROVAL_REQUIRED_TOOLS
        ):
            decision = self.confirm_callback(name, args)
            approved = bool(decision[0]) if isinstance(decision, tuple) else bool(decision)
            if not approved:
                return f"Cancelled by user: {name} was not approved."

        if name == "read_file":
            return read_file(
                self.config,
                path=args["path"],
                start_line=args.get("start_line"),
                end_line=args.get("end_line"),
            )
        if name == "write_file":
            p = Path(args["path"])
            target = p.resolve() if p.is_absolute() else (self.config.workspace / p).resolve()
            before = self.checkpoints.capture_before(target) if self.checkpoints is not None else None
            res = write_file(self.config, path=args["path"], content=args["content"])
            if self.checkpoints is not None and before is not None and not res.startswith("Error"):
                info = self.checkpoints.record_after(target, before[0], before[1], workspace=self.config.workspace)
                if info is not None:
                    self.on_event("file_diff", info)
            return res
        if name == "edit_file":
            p = Path(args["path"])
            target = p.resolve() if p.is_absolute() else (self.config.workspace / p).resolve()
            before = self.checkpoints.capture_before(target) if self.checkpoints is not None else None
            res = edit_file(
                self.config,
                path=args["path"],
                target_text=args["target_text"],
                replacement=args["replacement"],
            )
            if self.checkpoints is not None and before is not None and not res.startswith("Error"):
                info = self.checkpoints.record_after(target, before[0], before[1], workspace=self.config.workspace)
                if info is not None:
                    self.on_event("file_diff", info)
            return res
        if name == "list_dir":
            return list_dir(self.config, path=args.get("path", "."))
        if name == "search_files":
            return search_files(
                self.config,
                pattern=args.get("pattern", "*"),
                path=args.get("path", "."),
            )
        if name == "grep_search":
            return grep_search(
                self.config,
                pattern=args["pattern"],
                path=args.get("path", "."),
                is_regex=bool(args.get("is_regex", False)),
            )
        if name == "repo_map":
            return repo_map(
                self.config,
                path=args.get("path", "."),
                max_files=int(args.get("max_files", 60)),
            )
        if name == "auto_verify":
            return auto_verify(
                self.config,
                path=args.get("path", "."),
                custom_command=args.get("custom_command"),
            )
        if name == "run_command":
            return run_command(
                self.config,
                command=args["command"],
                timeout=args.get("timeout"),
            )
        if name == "web_search":
            return web_search(
                query=args["query"],
                max_results=int(args.get("max_results", 5)),
            )
        if name == "fetch_url":
            return fetch_url(url=args["url"])
        if name == "browser_open":
            return self.browser.open(url=args["url"])
        if name == "browser_snapshot":
            return self.browser.snapshot()
        if name == "browser_click":
            return self.browser.click(selector_or_text=args["selector_or_text"])
        if name == "browser_type":
            return self.browser.type_text(
                selector=args["selector"],
                text=args["text"],
                press_enter=bool(args.get("press_enter", False)),
            )
        if name == "browser_screenshot":
            return self.browser.screenshot(self.config, path=args.get("path", "browser_screenshot.png"))
        if name == "browser_upload_file":
            return self.browser.upload_file(
                self.config,
                selector=args["selector"],
                file_path=args["file_path"],
            )
        if name == "browser_wait":
            return self.browser.wait(seconds=float(args.get("seconds", 3.0)))
        if name == "browser_request_login":
            return self.browser.request_login(
                url=str(args.get("url", "")),
                reason=str(args.get("reason", "")),
            )
        if name == "browser_close":
            return self.browser.close()
        if name == "open_app":
            return open_app(target=args["target"])
        if name == "list_running_apps":
            return list_running_apps()
        if name == "focus_window":
            return focus_window(title_substring=args["title_substring"])
        if name == "desktop_screenshot":
            return desktop_screenshot(self.config, path=args.get("path", "desktop_screenshot.png"))
        if name == "gui_click":
            return gui_click(
                x=int(args["x"]),
                y=int(args["y"]),
                button=str(args.get("button", "left")),
                double=bool(args.get("double", False)),
            )
        if name == "gui_type":
            return gui_type(text=args["text"], press_enter=bool(args.get("press_enter", False)))
        if name == "gui_hotkey":
            return gui_hotkey(keys=list(args["keys"]))
        if name == "shutdown_nexxxt":
            close_strata = bool(args.get("close_strata", True))
            self.on_event("shutdown", {"close_strata": close_strata})
            return shutdown_nexxxt(close_strata=close_strata)
        if name == "send_email":
            return send_email(
                to=args["to"],
                subject=args["subject"],
                body=args["body"],
                cc=args.get("cc"),
            )
        if name == "list_emails":
            return list_emails(
                limit=int(args.get("limit", 5)),
                unread_only=bool(args.get("unread_only", False)),
            )
        if name == "read_email":
            return read_email(email_id=str(args["email_id"]))
        if name == "propose_plan":
            title = str(args.get("title", "Project Plan"))
            summary = str(args.get("summary", ""))
            steps = [str(s) for s in args.get("steps", [])]
            # Plan approval ALWAYS requires user confirmation even if auto_approve is True
            if self.confirm_callback is not None:
                decision = self.confirm_callback(
                    "propose_plan",
                    {"title": title, "summary": summary, "steps": steps},
                )
                feedback = ""
                if isinstance(decision, tuple):
                    approved, feedback = bool(decision[0]), str(decision[1] or "").strip()
                else:
                    approved = bool(decision)
                if not approved:
                    if feedback:
                        return (
                            f"Plan NOT approved. User feedback: {feedback}\n"
                            "Revise the plan based on the user's feedback and call propose_plan again "
                            "before writing files or running commands."
                        )
                    return (
                        "Plan NOT approved yet. Ask the user what changes they want or propose a revised plan "
                        "with propose_plan before writing files or running commands."
                    )
            checklist = [{"title": s, "status": "pending"} for s in steps]
            self.plan_state.update(checklist)
            if self.memory is not None:
                self.memory.save_approved_plan(self.config.workspace, title, summary, steps)
            return f"Plan APPROVED by user: '{title}' ({len(steps)} steps). You may now execute the plan step by step."
        if name == "remember":
            if self.memory is None:
                return "Persistent memory is not enabled."
            scope = str(args.get("scope", "global"))
            added = self.memory.add_lesson(
                text=str(args.get("lesson", "")),
                scope=scope,
                workspace=self.config.workspace,
                source="agent",
            )
            return f"Saved to {scope} memory." if added else "Already in memory (skipped duplicate)."
        if name == "recall":
            if self.memory is None:
                return "Persistent memory is not enabled."
            return self.memory.recall(query=str(args.get("query", "")), workspace=self.config.workspace)
        if name == "list_available_extensions":
            return list_available_extensions(self.extensions)
        if name == "enable_local_extension":
            return enable_local_extension(
                self.extensions,
                item_type=str(args["item_type"]),
                item_id=str(args["item_id"]),
            )
        if name == "search_github_extensions":
            return search_github_extensions(
                query=str(args["query"]),
                category=str(args.get("category", "all")),
                limit=int(args.get("limit", 8)),
            )
        if name == "install_github_extension":
            return install_github_extension(
                extensions=self.extensions,
                mcp=self.mcp,
                repo=str(args["repo"]),
                reason=str(args.get("reason", "")),
            )
        if name == "inspect_self_logs":
            return inspect_self_logs(lines=int(args.get("lines", 60)))
        if name == "self_repair_patch":
            return self_repair_patch(
                file_path=args["file_path"],
                target_text=args["target_text"],
                replacement=args["replacement"],
                reason=str(args.get("reason", "autonomous fix")),
                memory=self.memory,
            )
        if name == "update_plan":
            return self.plan_state.update(steps=args["steps"])
        if name == "spawn_subagent":
            if self.subagent_runner is None:
                return "Error: Subagents are not enabled in this context."
            return self.subagent_runner(
                args["role"],
                args["task"],
                bool(args.get("read_only", False)),
            )
        if name == "spawn_subagents":
            if self.batch_subagent_runner is None:
                return "Error: Parallel subagents are not enabled in this context."
            return self.batch_subagent_runner(list(args.get("tasks", [])))
        if self.extensions is not None:
            plugin_result = self.extensions.execute_plugin_tool(name, args, self.config)
            if plugin_result is not None:
                return plugin_result
        if self.mcp is not None:
            mcp_result = self.mcp.execute_tool(name, args)
            if mcp_result is not None:
                return mcp_result
        return f"Error: Unknown tool '{name}'."
