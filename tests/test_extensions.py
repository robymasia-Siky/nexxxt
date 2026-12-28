from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent.config import AgentConfig
from agent.extensions import ExtensionManager
from agent.tools import ToolRegistry
from agent.tools.planning import PlanState


class TestExtensions(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ext = ExtensionManager(root_dir=self.root)
        self.config = AgentConfig(workspace=self.root, auto_approve=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_import_and_toggle_skill(self) -> None:
        src_skill = self.root / "src_skill"
        src_skill.mkdir()
        (src_skill / "SKILL.md").write_text(
            "---\nname: my-coder\ndescription: Custom coding style\n---\nAlways use type hints.\n",
            encoding="utf-8",
        )
        res = self.ext.import_path(src_skill, kind="skill")
        self.assertTrue(res["ok"])
        self.assertIn("my-coder", self.ext.skills)
        self.assertFalse(self.ext.skills["my-coder"].enabled)

        self.assertTrue(self.ext.set_skill_enabled("my-coder", True))
        self.assertIn("Always use type hints.", self.ext.build_skills_prompt())

    def test_native_python_plugin_tool(self) -> None:
        pdir = self.root / "src_native_plugin"
        pdir.mkdir()
        (pdir / "plugin.json").write_text(
            json.dumps({"name": "math-helper", "description": "Adds numbers", "entry": "tools.py"}),
            encoding="utf-8",
        )
        (pdir / "tools.py").write_text(
            """
def get_schemas():
    return [{
        "type": "function",
        "function": {
            "name": "add_nums",
            "description": "Add two numbers",
            "parameters": {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}, "required": ["a", "b"]},
        },
    }]

def execute(name, args, config):
    if name == "add_nums":
        return str(int(args["a"]) + int(args["b"]))
    return "unknown"
""",
            encoding="utf-8",
        )
        res = self.ext.import_path(pdir, kind="plugin")
        self.assertTrue(res["ok"])

        registry = ToolRegistry(config=self.config, plan_state=PlanState(), extensions=self.ext)
        tool_names = {s["function"]["name"] for s in registry.schemas()}
        self.assertIn("add_nums", tool_names)
        self.assertEqual(registry.execute("add_nums", {"a": 17, "b": 25}), "42")

    def test_claude_format_plugin(self) -> None:
        pdir = self.root / "src_claude_plugin"
        (pdir / ".claude-plugin").mkdir(parents=True)
        (pdir / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"name": "claude-demo", "description": "Demo Claude plugin"}),
            encoding="utf-8",
        )
        sk_dir = pdir / "skills" / "review"
        sk_dir.mkdir(parents=True)
        (sk_dir / "SKILL.md").write_text(
            "---\nname: review\ndescription: Code review checklist\n---\nCheck edge cases.\n",
            encoding="utf-8",
        )
        (pdir / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"github": {"command": "npx"}}}),
            encoding="utf-8",
        )
        res = self.ext.import_path(pdir, kind="plugin")
        self.assertTrue(res["ok"])
        summary = self.ext.summary()
        plugin = next(p for p in summary["plugins"] if p["name"] == "claude-demo")
        self.assertEqual(plugin["kind"], "claude")
        self.assertIn("github", plugin["mcp_servers"])
        self.assertIn("src_claude_plugin/review", plugin["bundled_skills"])

    def test_agent_extension_tools_and_github_permission_gate(self) -> None:
        from unittest.mock import patch
        from agent.tools import ToolRegistry
        from agent.tools.planning import PlanState

        skill_file = self.root / "skills" / "demo-local" / "SKILL.md"
        skill_file.parent.mkdir(parents=True)
        skill_file.write_text("---\nname: demo-local\ndescription: Local helper\n---\nHelp.\n", encoding="utf-8")
        self.ext.reload()

        prompts_seen: list[str] = []

        def deny_cb(title: str, args: dict) -> bool:
            prompts_seen.append(title)
            return False

        cfg = AgentConfig(workspace=self.root, auto_approve=True)
        reg = ToolRegistry(config=cfg, plan_state=PlanState(), extensions=self.ext, confirm_callback=deny_cb)

        listed = reg.execute("list_available_extensions", {})
        self.assertIn("demo-local (disabled)", listed)

        enabled = reg.execute("enable_local_extension", {"item_type": "skill", "item_id": "demo-local"})
        self.assertIn("Enabled skill 'demo-local'", enabled)
        self.assertTrue(self.ext.skills["demo-local"].enabled)

        # Even with auto_approve=True, install_github_extension MUST ask permission first!
        with patch("agent.tools.extensions_tools.install_github_repo") as mock_install:
            res = reg.execute("install_github_extension", {"repo": "owner/repo", "reason": "Need DSP skill"})
            self.assertIn("Cancelled by user", res)
            self.assertTrue(any("GitHub" in p for p in prompts_seen))
            mock_install.assert_not_called()

    def test_qwen_image_21_plugin_loads_and_handoffs_strata(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        real_ext = ExtensionManager(Path.cwd())
        self.assertIn("qwen-image-21", real_ext.plugins)
        self.assertTrue(real_ext.plugins["qwen-image-21"].enabled)
        names = {s["function"]["name"] for s in real_ext.get_plugin_tool_schemas()}
        self.assertIn("generate_image", names)

        mod = __import__("importlib.util").util
        spec = mod.spec_from_file_location("test_qi21", Path.cwd() / "plugins" / "qwen-image-21" / "tools.py")
        qi = mod.module_from_spec(spec)
        spec.loader.exec_module(qi)

        events: list[str] = []
        fake_py = self.root / "python.exe"
        fake_py.write_text("", encoding="utf-8")
        out_img = self.root / "out.png"

        def fake_run(cmd, **kwargs):
            events.append("run_image")
            out_img.write_bytes(b"PNG")
            return SimpleNamespace(returncode=0, stdout="SAVED", stderr="")

        with (
            patch.object(qi, "_find_image_python", return_value=fake_py),
            patch.object(qi, "_stop_strata", side_effect=lambda p: events.append("stop_strata") or True),
            patch.object(qi, "_start_strata", side_effect=lambda c: events.append("start_strata") or True),
            patch.object(qi.subprocess, "run", side_effect=fake_run),
        ):
            res = qi.execute("generate_image", {"prompt": "dark logo", "output_path": "out.png"}, AgentConfig(workspace=self.root, image_model="Qwen/Qwen-Image-2.1"))
            self.assertIn("Generated image with Qwen-Image-2.1", res)
            self.assertEqual(events, ["stop_strata", "run_image", "start_strata"])

        # Also test ComfyUI workflow handoff
        comfy_events: list[str] = []
        wf_file = self.root / "wf.json"
        wf_file.write_text(json.dumps({"3": {"class_type": "KSampler", "inputs": {}}}), encoding="utf-8")
        with (
            patch.object(qi, "_find_image_python", return_value=fake_py),
            patch.object(qi, "COMFYUI_DIR", self.root),
            patch.object(qi, "_stop_strata", side_effect=lambda p: comfy_events.append("stop_strata") or True),
            patch.object(qi, "_start_comfyui", side_effect=lambda py: comfy_events.append("start_comfyui") or True),
            patch.object(qi, "_submit_comfyui_workflow", side_effect=lambda wf, out: comfy_events.append("submit_wf") or "Generated image via ComfyUI"),
            patch.object(qi, "_stop_comfyui", side_effect=lambda: comfy_events.append("stop_comfyui")),
            patch.object(qi, "_start_strata", side_effect=lambda c: comfy_events.append("start_strata") or True),
        ):
            (self.root / "main.py").write_text("", encoding="utf-8")
            res2 = qi.execute("run_comfyui_workflow", {"workflow_json": "wf.json", "output_path": "out2.png"}, AgentConfig(workspace=self.root))
            self.assertIn("ComfyUI", res2)
            self.assertEqual(comfy_events, ["stop_strata", "start_comfyui", "submit_wf", "stop_comfyui", "start_strata"])

    def test_build_skills_prompt_prioritizes_superpowers_and_keeps_core_skills(self) -> None:
        repo_ext = ExtensionManager(root_dir=Path(__file__).resolve().parents[1])
        prompt = repo_ext.build_skills_prompt()
        for required in (
            "### Skill: claude-superpowers-engineering",
            "### Skill: systematic-debugging",
            "### Skill: test-driven-development",
            "### Skill: verification-before-completion",
            "### Skill: clean-code",
            "### Skill: software-architecture",
        ):
            self.assertIn(required, prompt)
        self.assertLess(
            prompt.index("### Skill: claude-superpowers-engineering"),
            prompt.index("### Skill: clean-code"),
        )


if __name__ == "__main__":
    unittest.main()
