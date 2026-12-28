from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent.config import AgentConfig
from agent.core import _parse_fallback_tool_calls
from agent.tools import ToolRegistry
from agent.tools.planning import PlanState


class TestAgentTools(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name)
        self.config = AgentConfig(workspace=self.workspace, auto_approve=True)
        self.registry = ToolRegistry(config=self.config, plan_state=PlanState())

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_write_read_edit_grep(self) -> None:
        res_write = self.registry.execute(
            "write_file",
            {"path": "hello.py", "content": "def greet():\n    return 'hi'\n"},
        )
        self.assertIn("Wrote", res_write)

        res_read = self.registry.execute("read_file", {"path": "hello.py"})
        self.assertIn("1: def greet():", res_read)

        res_edit = self.registry.execute(
            "edit_file",
            {"path": "hello.py", "target_text": "'hi'", "replacement": "'hello world'"},
        )
        self.assertIn("Replaced 1 occurrence", res_edit)

        res_grep = self.registry.execute("grep_search", {"pattern": "hello world"})
        self.assertIn("hello.py:2:", res_grep)

    def test_shell_command(self) -> None:
        res = self.registry.execute("run_command", {"command": "Write-Output 'ok_42'"})
        self.assertIn("Exit code: 0", res)
        self.assertIn("ok_42", res)

    def test_fallback_tool_call_parser(self) -> None:
        raw = 'Thinking...\n<tool_call>{"name": "list_dir", "arguments": {"path": "."}}</tool_call>'
        calls = _parse_fallback_tool_calls(raw)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "list_dir")
        self.assertEqual(calls[0]["arguments"], {"path": "."})

    def test_autonomous_tool_schemas_registered(self) -> None:
        names = {s["function"]["name"] for s in self.registry.schemas()}
        for expected in (
            "browser_open",
            "browser_snapshot",
            "browser_click",
            "browser_type",
            "browser_upload_file",
            "open_app",
            "list_running_apps",
            "focus_window",
            "desktop_screenshot",
            "gui_click",
            "gui_type",
            "gui_hotkey",
            "send_email",
            "list_emails",
            "read_email",
        ):
            self.assertIn(expected, names)

    def test_email_unconfigured_message(self) -> None:
        res = self.registry.execute("list_emails", {})
        self.assertIn("EMAIL_ADDRESS", res)

    def test_pluginval_timeout_returns_actionable_hint(self) -> None:
        res = self.registry.execute(
            "run_command",
            {"command": "Write-Output 'pluginval: validating...'; Start-Sleep -Seconds 5", "timeout": 1},
        )
        self.assertIn("timed out", res.lower())
        self.assertIn("--skip-gui-tests", res)

    def test_agent_recovers_from_empty_response(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        import agent.core as core_mod

        calls = {"n": 0}

        def fake_stream(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return iter([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="", tool_calls=None))])])
            return iter([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Recuperato e completato!", tool_calls=None))])])

        orig = core_mod.OpenAI
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = fake_stream
        core_mod.OpenAI = lambda *a, **k: mock_client
        try:
            ag = core_mod.CodingAgent(self.config)
            reply = ag.run("Test recovery")
            self.assertIn("Recuperato e completato!", reply)
            self.assertEqual(calls["n"], 2)
        finally:
            core_mod.OpenAI = orig

    def test_edit_file_handles_indentation_drift_and_reports_line_hint(self) -> None:
        self.registry.execute("write_file", {"path": "ind.py", "content": "def foo():\n    x = 1\n    return x\n"})
        # Indentation drift (0 spaces vs 4 spaces) should still match uniquely
        res_ok = self.registry.execute(
            "edit_file",
            {"path": "ind.py", "target_text": "x = 1\nreturn x", "replacement": "    x = 42\n    return x"},
        )
        self.assertIn("Replaced 1 occurrence", res_ok)
        # Missing text should report closest line hint
        res_miss = self.registry.execute(
            "edit_file",
            {"path": "ind.py", "target_text": "x = 42\nwrong_line", "replacement": "y = 2"},
        )
        self.assertIn("Closest match near line(s): [2]", res_miss)

    def test_agent_triggers_strategy_pivot_after_3_consecutive_errors(self) -> None:
        import json
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        import agent.core as core_mod

        step = {"n": 0}
        events: list[tuple[str, object]] = []

        def fake_create(*args, **kwargs):
            # Non-streaming diagnostic pivot call
            if not kwargs.get("stream"):
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="Use search_files once."))]
                )
            step["n"] += 1
            if step["n"] <= 3:
                missing = f"missing_{step['n']}.txt"
                return iter(
                    [
                        SimpleNamespace(
                            choices=[
                                SimpleNamespace(
                                    delta=SimpleNamespace(
                                        content=None,
                                        tool_calls=[
                                            SimpleNamespace(
                                                index=0,
                                                id=f"call_{step['n']}",
                                                function=SimpleNamespace(
                                                    name="read_file",
                                                    arguments=json.dumps({"path": missing}),
                                                ),
                                            )
                                        ],
                                    )
                                )
                            ]
                        )
                    ]
                )
            return iter(
                [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Strategia cambiata!", tool_calls=None))])]
            )

        orig = core_mod.OpenAI
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = fake_create
        core_mod.OpenAI = lambda *a, **k: mock_client
        try:
            ag = core_mod.CodingAgent(self.config, on_event=lambda k, d: events.append((k, d)))
            reply = ag.run("Trova il file")
            self.assertIn("Strategia cambiata!", reply)
            self.assertTrue(
                any(k == "tool_result" and isinstance(d, dict) and d.get("name") == "self_correction" for k, d in events),
                "Expected strategy pivot on 3 consecutive non-identical errors!",
            )
        finally:
            core_mod.OpenAI = orig

    def test_agent_continues_when_plan_has_unfinished_steps(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        import agent.core as core_mod

        step = {"n": 0}
        events: list[tuple[str, object]] = []

        def fake_create(*args, **kwargs):
            step["n"] += 1
            if step["n"] == 1:
                return iter([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Ho fatto solo il passo 1.", tool_calls=None))])])
            return iter([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Tutti gli step completati!", tool_calls=None))])])

        orig = core_mod.OpenAI
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = fake_create
        core_mod.OpenAI = lambda *a, **k: mock_client
        try:
            ag = core_mod.CodingAgent(self.config, on_event=lambda k, d: events.append((k, d)))
            ag.plan_state.steps = [
                {"title": "Step 1", "status": "done"},
                {"title": "Step 2", "status": "pending"},
            ]
            # Simulate second turn marking Step 2 done
            def side_effect(*a, **k):
                res = fake_create(*a, **k)
                if step["n"] >= 2:
                    ag.plan_state.steps[1]["status"] = "done"
                return res
            mock_client.chat.completions.create.side_effect = side_effect
            reply = ag.run("Completa il piano")
            self.assertIn("Tutti gli step completati!", reply)
            self.assertTrue(
                any(k == "error" and "Piano non ancora completato" in str(d) for k, d in events),
                "Expected agent to nudge when plan still has pending steps!",
            )
        finally:
            core_mod.OpenAI = orig

    def test_run_command_blocks_complex_inline_python(self) -> None:
        from agent.tools.shell import run_command

        res = run_command(
            self.config,
            'cd "C:\\test"; python -c "import wave, numpy as np; w=wave.open(\'a.wav\'); print(w.getnframes())"',
        )
        self.assertTrue(res.startswith("ERROR: Inline 'python -c'"))
        self.assertIn("write_file", res)

    def test_agent_never_stops_on_pivots_and_escalates_to_solve(self) -> None:
        import json
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        import agent.core as core_mod

        step = {"n": 0}
        events: list[tuple[str, object]] = []

        def fake_create(*args, **kwargs):
            if not kwargs.get("stream"):
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Change approach."))])
            step["n"] += 1
            if step["n"] <= 7:
                return iter(
                    [
                        SimpleNamespace(
                            choices=[
                                SimpleNamespace(
                                    delta=SimpleNamespace(
                                        content=None,
                                        tool_calls=[
                                            SimpleNamespace(
                                                index=0,
                                                id=f"call_{step['n']}",
                                                function=SimpleNamespace(
                                                    name="read_file",
                                                    arguments=json.dumps({"path": f"missing_{step['n']}.txt"}),
                                                ),
                                            )
                                        ],
                                    )
                                )
                            ]
                        )
                    ]
                )
            return iter(
                [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Risolto con successo!", tool_calls=None))])]
            )

        orig = core_mod.OpenAI
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = fake_create
        core_mod.OpenAI = lambda *a, **k: mock_client
        try:
            ag = core_mod.CodingAgent(self.config, on_event=lambda k, d: events.append((k, d)))
            reply = ag.run("Risolvi senza arrenderti")
            self.assertIn("Risolto con successo!", reply)
            self.assertTrue(
                any(k == "tool_result" and "RESET STRATEGIA" in str(d) for k, d in events),
                "Expected agent to escalate with HARD RESET instead of stopping!",
            )
        finally:
            core_mod.OpenAI = orig


if __name__ == "__main__":
    unittest.main()
