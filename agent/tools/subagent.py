from __future__ import annotations

from typing import Any, Callable


def get_subagent_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "spawn_subagent",
                "description": (
                    "Delegate a single focused subtask (e.g., codebase research, writing tests, or reviewing code) "
                    "to a fresh subagent context and return its final report."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "role": {"type": "string", "description": "Short role name (e.g., 'Codebase Researcher')."},
                        "task": {"type": "string", "description": "Clear task description and expected output."},
                        "read_only": {
                            "type": "boolean",
                            "description": "If true, subagent only gets read/search/web tools (default false).",
                        },
                    },
                    "required": ["role", "task"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "spawn_subagents",
                "description": (
                    "Divide complex work across multiple focused subagents running in PARALLEL (2-5 specialists). "
                    "Each subagent gets a distinct role and task, executes independently, and returns its report."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "tasks": {
                            "type": "array",
                            "description": "List of independent subtasks to execute in parallel.",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "role": {"type": "string", "description": "Specialist role (e.g., 'DSP Architect', 'Test Writer')."},
                                    "task": {"type": "string", "description": "Exact task and expected output."},
                                    "read_only": {"type": "boolean", "description": "If true, only read/search/web tools."},
                                },
                                "required": ["role", "task"],
                            },
                        }
                    },
                    "required": ["tasks"],
                },
            },
        },
    ]


SubagentRunner = Callable[[str, str, bool], str]
BatchSubagentRunner = Callable[[list[dict[str, Any]]], str]
