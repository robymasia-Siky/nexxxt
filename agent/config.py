from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class AgentConfig:
    """Configuration for the local Qwen4 + Strata coding agent."""

    base_url: str = field(
        default_factory=lambda: os.getenv("STRATA_BASE_URL", "http://127.0.0.1:8080/v1")
    )
    api_key: str = field(
        default_factory=lambda: os.getenv("STRATA_API_KEY", "strata-local")
    )
    model: str = field(
        default_factory=lambda: os.getenv("STRATA_MODEL", "qwen4-35b-a3b-gsq-rco-iq3_xxs-abliterated")
    )
    image_model: str = field(
        default_factory=lambda: os.getenv("QWEN_IMAGE_MODEL", "Noctaluna/Noct-Q-Uncensored-Qwen-Image-2.1")
    )
    github_repo: str = field(
        default_factory=lambda: os.getenv("NEXXXT_GITHUB_REPO", "robymasia-Siky/nexxxt")
    )
    update_branch: str = field(
        default_factory=lambda: os.getenv("NEXXXT_UPDATE_BRANCH", "main")
    )
    workspace: Path = field(
        default_factory=lambda: Path(os.getenv("AGENT_WORKSPACE", os.getcwd())).resolve()
    )
    temperature: float = 0.2
    max_tokens: int = 8192
    context_limit: int = 131072
    compact_threshold: float = 0.60
    keep_recent_messages: int = 6
    max_iterations: int = 300
    max_history_messages: int = 60
    auto_approve: bool = True
    command_timeout: int = 180
