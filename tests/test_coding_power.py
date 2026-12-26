from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent.config import AgentConfig
from agent.tools.repomap import repo_map
from agent.tools.verify import auto_verify


class TestCodingPower(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = AgentConfig(workspace=self.root, auto_approve=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_repo_map_python_and_cpp(self) -> None:
        (self.root / "engine.py").write_text(
            "class Synth:\n    def process(self, buf):\n        pass\n\ndef render(sr):\n    return sr\n",
            encoding="utf-8",
        )
        (self.root / "Filter.h").write_text(
            "struct BiquadFilter {\n    float process(float x);\n};\n",
            encoding="utf-8",
        )
        out = repo_map(self.config)
        self.assertIn("engine.py", out)
        self.assertIn("class Synth (process)", out)
        self.assertIn("def render(sr)", out)
        self.assertIn("Filter.h", out)
        self.assertIn("struct BiquadFilter", out)

    def test_auto_verify_pass_and_fail(self) -> None:
        ok = auto_verify(self.config, custom_command="Write-Output 'all_good'")
        self.assertIn("VERIFY: PASS", ok)

        fail = auto_verify(self.config, custom_command="exit 1")
        self.assertIn("VERIFY: FAIL", fail)


if __name__ == "__main__":
    unittest.main()
