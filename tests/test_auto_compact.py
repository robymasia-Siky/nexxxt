from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock

from agent.config import AgentConfig
from agent.core import CodingAgent


class TestAutoCompact(unittest.TestCase):
    def test_auto_compact_triggers_before_16k_limit(self) -> None:
        cfg = AgentConfig(
            workspace=Path.cwd(),
            context_limit=1000,
            compact_threshold=0.5,
            keep_recent_messages=2,
            auto_approve=True,
        )
        events: list[tuple[str, object]] = []
        agent = CodingAgent(cfg, on_event=lambda k, d: events.append((k, d)))

        # Mock LLM summary call so test runs offline and deterministically
        fake_resp = MagicMock()
        fake_resp.choices = [MagicMock(message=MagicMock(content="Built audio plugin scaffold and ran tests."))]
        agent.client.chat.completions.create = MagicMock(return_value=fake_resp)

        # Fill conversation with enough text to exceed trigger
        for i in range(6):
            agent.messages.append({"role": "user", "content": f"Step {i}: " + ("code " * 80)})
            agent.messages.append({"role": "assistant", "content": f"Done {i}: " + ("output " * 80)})

        res = agent.compact(force=False, tools=[])
        self.assertTrue(res["compacted"])
        self.assertLess(res["after"], res["before"])
        self.assertEqual(agent.messages[0]["role"], "system")
        self.assertIn("[Auto-Compact Memory Summary]", agent.messages[1]["content"])
        self.assertTrue(any(k == "context_compact" for k, _ in events))


if __name__ == "__main__":
    unittest.main()
