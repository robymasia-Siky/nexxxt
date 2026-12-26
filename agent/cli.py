from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from prompt_toolkit import PromptSession
from prompt_toolkit.history import InMemoryHistory
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel

from agent.config import AgentConfig
from agent.core import CodingAgent

console = Console()


def _confirm_action(name: str, args: dict[str, Any]) -> bool:
    if name == "run_command":
        preview = args.get("command", "")
    elif name in {"write_file", "edit_file"}:
        preview = args.get("path", "")
    else:
        preview = str(args)
    console.print(f"[yellow]Approve {name}?[/yellow] [dim]{preview}[/dim]")
    answer = input("Proceed? [y/N]: ").strip().lower()
    return answer in {"y", "yes", "s", "si"}


def _handle_event(kind: str, data: Any) -> None:
    if kind == "tool_call":
        name = data["name"]
        args = data["arguments"]
        summary = args.get("path") or args.get("command") or args.get("query") or args.get("role") or ""
        console.print(f"[cyan]-> {name}[/cyan] [dim]{str(summary)[:100]}[/dim]")
    elif kind == "subagent_start":
        console.print(f"[magenta][subagent] {data['role']} started[/magenta]")
    elif kind == "subagent_done":
        console.print(f"[magenta][subagent] {data['role']} finished[/magenta]")


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Qwen4 + Strata local coding agent")
    parser.add_argument("--workspace", type=Path, default=Path.cwd(), help="Workspace directory")
    parser.add_argument("--url", type=str, default=None, help="Strata OpenAI-compatible base URL")
    parser.add_argument("--model", type=str, default=None, help="Model name")
    parser.add_argument("--auto", action="store_true", help="Auto-approve file edits and shell commands")
    args = parser.parse_args()

    config = AgentConfig(workspace=args.workspace.resolve(), auto_approve=args.auto)
    if args.url:
        config.base_url = args.url
    if args.model:
        config.model = args.model

    agent = CodingAgent(
        config=config,
        on_event=_handle_event,
        confirm_callback=_confirm_action,
    )

    console.print(
        Panel.fit(
            f"[bold green]Qwen4-Agent[/bold green] | endpoint: [cyan]{config.base_url}[/cyan] | "
            f"model: [cyan]{config.model}[/cyan]\n"
            f"workspace: [dim]{config.workspace}[/dim]\n"
            "Commands: /auto, /clear, /plan, /model <name>, /exit",
            title="Strata Local Coding Agent",
        )
    )

    session: PromptSession[str] = PromptSession(history=InMemoryHistory())
    while True:
        try:
            user_input = session.prompt("\nYou> ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\nBye!")
            break

        if not user_input:
            continue

        if user_input in {"/exit", "/quit"}:
            break
        if user_input == "/clear":
            agent.reset()
            console.print("[dim]Conversation reset.[/dim]")
            continue
        if user_input == "/auto":
            config.auto_approve = not config.auto_approve
            console.print(f"[yellow]auto_approve = {config.auto_approve}[/yellow]")
            continue
        if user_input == "/plan":
            if not agent.plan_state.steps:
                console.print("[dim]No active plan.[/dim]")
            else:
                console.print(agent.plan_state.update(agent.plan_state.steps))
            continue
        if user_input.startswith("/model "):
            config.model = user_input.split(" ", 1)[1].strip()
            console.print(f"[cyan]Model set to {config.model}[/cyan]")
            continue

        try:
            reply = agent.run(user_input)
            console.print(Panel(Markdown(reply), title="Qwen4-Agent", border_style="green"))
        except Exception as exc:
            console.print(f"[red]Error:[/red] {exc}")


if __name__ == "__main__":
    main()
