from __future__ import annotations

from typing import Any


def get_memory_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "remember",
                "description": "Save a useful lesson, bug fix, coding preference, or project decision into persistent memory.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "lesson": {"type": "string", "description": "Concise, reusable takeaway to remember."},
                        "scope": {
                            "type": "string",
                            "enum": ["global", "project"],
                            "description": "'global' for all projects or 'project' for current workspace only.",
                        },
                    },
                    "required": ["lesson"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "recall",
                "description": "Search persistent memory for past lessons, preferences, or approved project plans.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Keyword to search (empty for recent memories)."},
                    },
                },
            },
        },
    ]
