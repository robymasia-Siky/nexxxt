from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent.config import AgentConfig
from agent.tools import ToolRegistry
from agent.tools.filesystem import is_system_path, write_file
from agent.tools.planning import PlanState
from agent.tools.shell import needs_system_approval


class TestSystemSafetyApproval(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "project"
        self.root.mkdir()
        self.config = AgentConfig(workspace=self.root, auto_approve=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_allows_free_user_folder_writes_and_flags_windows_system_dirs(self) -> None:
        res = write_file(self.config, "../sibling_note.txt", "ok")
        self.assertIn("Wrote", res)
        self.assertTrue((self.root.parent / "sibling_note.txt").exists())

        self.assertTrue(is_system_path(Path(r"C:\Windows\System32\drivers\etc\hosts")))
        self.assertTrue(is_system_path(Path(r"C:\Program Files\Test\a.dll")))
        self.assertFalse(is_system_path(self.root / "src" / "main.cpp"))

    def test_risky_os_commands_require_explicit_approval_even_in_auto_mode(self) -> None:
        for risky in (
            r"reg add HKCU\Software\Test /v Foo /d Bar",
            "winget install Some.Package",
            "Set-ExecutionPolicy Unrestricted",
            r"Remove-Item C:\Windows\Temp\foo.txt",
            "shutdown /r /t 0",
        ):
            self.assertIsNotNone(needs_system_approval(risky), f"Should require approval: {risky}")

        for safe in (
            "Get-Command cmake",
            "python --version",
            "Move-Item ../old/src ./src",
            "uv run python -m unittest discover -s tests -v",
        ):
            self.assertIsNone(needs_system_approval(safe), f"Should run freely: {safe}")

        asked: list[str] = []

        def deny(name: str, args: dict) -> tuple[bool, str]:
            asked.append(name)
            return False, "No"

        reg = ToolRegistry(config=self.config, plan_state=PlanState(), confirm_callback=deny)
        res = reg.execute("run_command", {"command": "winget install Foo.Bar"})
        self.assertIn("Cancelled by user", res)
        self.assertEqual(len(asked), 1)
        self.assertIn("OPERAZIONE DI SISTEMA", asked[0])

    def test_browser_account_entry_and_publish_require_explicit_approval(self) -> None:
        asked: list[str] = []

        def deny(name: str, args: dict) -> tuple[bool, str]:
            asked.append(name)
            return False, "No"

        reg = ToolRegistry(config=self.config, plan_state=PlanState(), confirm_callback=deny)
        res_login = reg.execute("browser_request_login", {"url": "https://www.tiktok.com/tiktokstudio/upload", "reason": "Pubblicare video"})
        self.assertIn("Cancelled by user", res_login)

        res_pub = reg.execute("browser_click", {"selector_or_text": "Pubblica"})
        self.assertIn("Cancelled by user", res_pub)
        self.assertEqual(len(asked), 2)


if __name__ == "__main__":
    unittest.main()
