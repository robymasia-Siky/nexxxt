from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from agent.config import AgentConfig
from agent.core import CodingAgent
from agent.memory import MemoryManager
from agent.tools import ToolRegistry
from agent.tools.planning import PlanState


class TestMemoryAndPlan(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.mem = MemoryManager(self.root)
        self.config = AgentConfig(workspace=self.root, auto_approve=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_persistent_memory_and_dedup(self) -> None:
        self.assertTrue(self.mem.add_lesson("Always use CMake FetchContent for JUCE plugins.", scope="global"))
        self.assertFalse(self.mem.add_lesson("Always use CMake FetchContent for JUCE plugins.", scope="global"))
        self.assertTrue(self.mem.add_lesson("Target sample rates 44.1kHz-192kHz.", scope="project", workspace=self.root))

        reloaded = MemoryManager(self.root)
        self.assertIn("JUCE", reloaded.recall("juce", workspace=self.root))
        prompt = reloaded.build_memory_prompt(self.root)
        self.assertIn("Always use CMake FetchContent", prompt)
        self.assertIn("Target sample rates", prompt)

    def test_propose_plan_always_waits_for_approval(self) -> None:
        asked: list[str] = []

        def confirm_reject(name: str, args: dict) -> tuple[bool, str]:
            asked.append(name)
            return False, "Aggiungi anche un filtro passa-alto"

        reg_reject = ToolRegistry(
            config=self.config,
            plan_state=PlanState(),
            confirm_callback=confirm_reject,
            memory=self.mem,
        )
        res_no = reg_reject.execute(
            "propose_plan",
            {"title": "SynthVST", "summary": "Poly synth", "steps": ["DSP", "UI"]},
        )
        self.assertEqual(asked, ["propose_plan"])
        self.assertIn("NOT approved", res_no)
        self.assertIn("filtro passa-alto", res_no)
        self.assertIsNone(self.mem.get_project(self.root)["approved_plan"])

        reg_ok = ToolRegistry(
            config=self.config,
            plan_state=PlanState(),
            confirm_callback=lambda _n, _a: True,
            memory=self.mem,
        )
        res_yes = reg_ok.execute(
            "propose_plan",
            {"title": "SynthVST", "summary": "Poly synth", "steps": ["DSP", "UI"]},
        )
        self.assertIn("APPROVED", res_yes)
        self.assertEqual(self.mem.get_project(self.root)["approved_plan"]["title"], "SynthVST")

    def test_auto_improve_reflection_saves_lesson(self) -> None:
        agent = CodingAgent(self.config, memory=self.mem)
        fake = MagicMock()
        fake.choices = [
            MagicMock(
                message=MagicMock(
                    content=json.dumps([{"scope": "global", "lesson": "Pre-allocate DSP buffers inside prepareToPlay."}])
                )
            )
        ]
        agent.client.chat.completions.create = MagicMock(return_value=fake)
        agent._reflect_and_learn("Build EQ plugin", "Done", ["write_file", "run_command"])
        self.assertIn("prepareToPlay", self.mem.recall("prepareToPlay", workspace=self.root))

    def test_explicit_global_memory_not_truncated_by_auto_improve(self) -> None:
        for i in range(25):
            self.mem.add_lesson(f"Auto-improve filler rule number {i} " + ("x" * 180), scope="global", source="auto-improve")
        self.mem.add_lesson("Regola esplicita utente da ricordare sempre dopo il riavvio", scope="global", source="user")
        prompt_text = self.mem.build_memory_prompt(self.root)
        self.assertIn("Regola esplicita utente da ricordare sempre dopo il riavvio", prompt_text)


if __name__ == "__main__":
    unittest.main()
