from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from agent.config import AgentConfig
from agent.core import CodingAgent


class TestParallelSubagents(unittest.TestCase):
    def test_spawn_subagents_runs_and_aggregates_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AgentConfig(workspace=Path(tmp), auto_approve=True)
            events: list[tuple[str, object]] = []
            agent = CodingAgent(cfg, on_event=lambda k, d: events.append((k, d)))

            # Mock each subagent run deterministically
            def fake_sub(role: str, task: str, read_only: bool) -> str:
                events.append(("subagent_start", {"role": role, "read_only": read_only}))
                events.append(("subagent_done", {"role": role, "summary": f"done:{role}"}))
                return f"Report from {role} ({'ro' if read_only else 'rw'})"

            agent._run_subagent = MagicMock(side_effect=fake_sub)
            out = agent._run_subagents_parallel(
                [
                    {"role": "DSP Architect", "task": "Design biquad", "read_only": True},
                    {"role": "Test Writer", "task": "Write unit tests", "read_only": False},
                ]
            )
            self.assertIn("### Subagent: DSP Architect", out)
            self.assertIn("### Subagent: Test Writer", out)
            self.assertIn("Report from DSP Architect (ro)", out)
            self.assertIn("Report from Test Writer (rw)", out)
            starts = [e for e in events if e[0] == "subagent_start"]
            self.assertEqual(len(starts), 2)

    def test_spawn_subagents_schema_registered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AgentConfig(workspace=Path(tmp), auto_approve=True)
            agent = CodingAgent(cfg)
            names = {s["function"]["name"] for s in agent.registry.schemas()}
            self.assertIn("spawn_subagent", names)
            self.assertIn("spawn_subagents", names)


if __name__ == "__main__":
    unittest.main()
