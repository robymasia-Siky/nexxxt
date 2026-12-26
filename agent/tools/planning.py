from __future__ import annotations

from typing import Any


class PlanState:
    """Tracks the agent's live step-by-step checklist."""

    def __init__(self) -> None:
        self.steps: list[dict[str, str]] = []

    def update(self, steps: list[dict[str, str]]) -> str:
        self.steps = steps
        lines = []
        icons = {
            "pending": "[ ]",
            "in_progress": "[~]",
            "done": "[x]",
            "skipped": "[-]",
            "failed": "[!]",
        }
        for step in steps:
            icon = icons.get(step.get("status", "pending"), "[ ]")
            lines.append(f"{icon} {step.get('title', '')}")
        return "Plan updated:\n" + "\n".join(lines)


def get_planning_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "propose_plan",
                "description": (
                    "ALWAYS call this FIRST at the start of a new project or major multi-step task. "
                    "Shows the project plan to the user and waits for explicit approval before coding."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "Short project or feature title."},
                        "summary": {"type": "string", "description": "Concise architecture & goal summary."},
                        "steps": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Ordered list of implementation steps.",
                        },
                    },
                    "required": ["title", "summary", "steps"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "update_plan",
                "description": "Update the ordered checklist of steps for multi-step tasks.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "steps": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "title": {"type": "string"},
                                    "status": {
                                        "type": "string",
                                        "enum": ["pending", "in_progress", "done", "skipped", "failed"],
                                    },
                                },
                                "required": ["title", "status"],
                            },
                        }
                    },
                    "required": ["steps"],
                },
            },
        },
    ]
