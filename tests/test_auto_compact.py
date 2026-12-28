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

    def test_compact_writes_and_updates_cumulative_context_markdown(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            cfg = AgentConfig(
                workspace=ws,
                context_limit=1000,
                compact_threshold=0.5,
                keep_recent_messages=2,
                auto_approve=True,
            )
            agent = CodingAgent(cfg)
            agent.plan_state.steps = [
                {"title": "Crea DSP", "status": "done"},
                {"title": "Aggiorna UI", "status": "in_progress"},
            ]
            agent._touched_files.append("src/PluginProcessor.cpp")

            resp1 = MagicMock()
            resp1.choices = [MagicMock(message=MagicMock(content="Checkpoint 1: DSP completato."))]
            agent.client.chat.completions.create = MagicMock(return_value=resp1)

            for i in range(4):
                agent.messages.append({"role": "user", "content": f"U1-{i}: " + ("work " * 90)})
                agent.messages.append({"role": "assistant", "content": f"A1-{i}: " + ("done " * 90)})

            agent.compact(force=True, tools=[])
            ctx_md = ws / "NEXXXT_CONTEXT.md"
            self.assertTrue(ctx_md.is_file())
            txt1 = ctx_md.read_text(encoding="utf-8")
            self.assertIn("Checkpoint 1: DSP completato.", txt1)
            self.assertIn("src/PluginProcessor.cpp", txt1)
            self.assertIn("Aggiorna UI (in_progress)", txt1)

            # Second compaction must preserve Checkpoint 1 and append Checkpoint 2
            resp2 = MagicMock()
            resp2.choices = [MagicMock(message=MagicMock(content="Checkpoint 2: UI aggiornata."))]
            agent.client.chat.completions.create = MagicMock(return_value=resp2)
            for i in range(4):
                agent.messages.append({"role": "user", "content": f"U2-{i}: " + ("more " * 90)})
                agent.messages.append({"role": "assistant", "content": f"A2-{i}: " + ("ok " * 90)})

            agent.compact(force=True, tools=[])
            txt2 = ctx_md.read_text(encoding="utf-8")
            self.assertIn("Checkpoint 1: DSP completato.", txt2)
            self.assertIn("Checkpoint 2: UI aggiornata.", txt2)

            # Fresh agent in same workspace loads NEXXXT_CONTEXT.md automatically
            fresh = CodingAgent(cfg)
            self.assertIn("Checkpoint 2: UI aggiornata.", fresh.messages[0]["content"])


if __name__ == "__main__":
    unittest.main()
