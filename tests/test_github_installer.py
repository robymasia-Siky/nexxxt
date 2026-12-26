from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent.github_installer import install_from_github_dir, normalize_repo


class TestGitHubInstaller(unittest.TestCase):
    def test_normalize_repo(self) -> None:
        self.assertEqual(normalize_repo("anthropics/skills"), "anthropics/skills")
        self.assertEqual(normalize_repo("https://github.com/obra/superpowers"), "obra/superpowers")
        self.assertEqual(normalize_repo("https://github.com/foo/bar.git"), "foo/bar")
        self.assertIsNone(normalize_repo(""))

    def test_install_claude_marketplace_and_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            plugin = repo / "plugins" / "demo-plugin"
            (plugin / ".claude-plugin").mkdir(parents=True)
            (plugin / ".claude-plugin" / "plugin.json").write_text(
                json.dumps({"name": "demo-plugin", "description": "Test"}), encoding="utf-8"
            )
            (plugin / ".mcp.json").write_text(
                json.dumps({"mcpServers": {"demo-mcp": {"command": "echo", "args": ["hi"]}}}),
                encoding="utf-8",
            )
            skills_dir = root / "skills"
            plugins_dir = root / "plugins"
            skills_dir.mkdir()
            plugins_dir.mkdir()
            mcp_cfg = root / "mcp_servers.json"

            res = install_from_github_dir(repo, "repo", skills_dir, plugins_dir, mcp_cfg)
            self.assertTrue(res["ok"])
            self.assertEqual(res["installed_plugins"], ["demo-plugin"])
            self.assertEqual(res["installed_mcps"], ["demo-mcp"])
            self.assertTrue((plugins_dir / "demo-plugin" / ".claude-plugin" / "plugin.json").exists())
            saved_mcp = json.loads(mcp_cfg.read_text(encoding="utf-8"))
            self.assertIn("demo-mcp", saved_mcp["mcpServers"])


if __name__ == "__main__":
    unittest.main()
