from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.memory import MemoryManager
from agent.tools.self_repair import self_repair_patch


class TestSelfRepair(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "agent").mkdir()
        (self.root / "logs").mkdir()
        self.target = self.root / "agent" / "sample.py"
        self.target.write_text("VALUE = 1\n", encoding="utf-8")
        self.mem = MemoryManager(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_refuses_patch_outside_agent_dir(self) -> None:
        outside = self.root / "outside.py"
        outside.write_text("X = 1\n", encoding="utf-8")
        res = self_repair_patch("outside.py", "X = 1", "X = 2", root_dir=self.root, run_tests=False)
        self.assertIn("REFUSED", res)
        self.assertEqual(outside.read_text(encoding="utf-8"), "X = 1\n")

    def test_keeps_verified_patch_and_logs_evolution(self) -> None:
        with patch("agent.tools.self_repair._run_self_tests", return_value=(True, "OK")):
            res = self_repair_patch(
                "agent/sample.py",
                "VALUE = 1",
                "VALUE = 2",
                reason="fix off-by-one",
                root_dir=self.root,
                run_tests=True,
                memory=self.mem,
            )
        self.assertIn("SELF-REPAIR VERIFIED", res)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "VALUE = 2\n")
        self.assertIn("fix off-by-one", (self.root / "logs" / "self_repair.log").read_text(encoding="utf-8"))
        self.assertIn("off-by-one", self.mem.recall("off-by-one"))

    def test_rolls_back_broken_patch_automatically(self) -> None:
        with patch("agent.tools.self_repair._run_self_tests", return_value=(False, "AssertionError")):
            res = self_repair_patch(
                "agent/sample.py",
                "VALUE = 1",
                "VALUE = BROKEN",
                reason="bad experiment",
                root_dir=self.root,
                run_tests=True,
            )
        self.assertIn("ROLLED BACK", res)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "VALUE = 1\n")


if __name__ == "__main__":
    unittest.main()
