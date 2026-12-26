from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent.config import AgentConfig
from agent.prompts import load_project_instructions
from agent.tools.repomap import repo_map


class TestContextAndPageRank(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = AgentConfig(workspace=self.root, auto_approve=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_auto_loads_agents_and_claude_md(self) -> None:
        (self.root / "AGENTS.md").write_text("Use strict typing and small functions.", encoding="utf-8")
        (self.root / "CLAUDE.md").write_text("Run cmake Release builds.", encoding="utf-8")
        out = load_project_instructions(self.root)
        self.assertIn("AGENTS.md", out)
        self.assertIn("strict typing", out)
        self.assertIn("CLAUDE.md", out)
        self.assertIn("cmake Release", out)

    def test_pagerank_ranks_referenced_core_first(self) -> None:
        (self.root / "core_dsp.py").write_text(
            "class CoreEngine:\n    def tick(self):\n        return 0\n",
            encoding="utf-8",
        )
        (self.root / "ui.py").write_text("def draw():\n    return CoreEngine()\n", encoding="utf-8")
        (self.root / "app.py").write_text("def run():\n    return CoreEngine()\n", encoding="utf-8")
        out = repo_map(self.config)
        # core_dsp.py is referenced by both ui.py and app.py so it should rank first
        first_line = out.splitlines()[0]
        self.assertTrue(first_line.startswith("core_dsp.py"), f"Expected core_dsp.py first, got: {first_line}")


if __name__ == "__main__":
    unittest.main()
