from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from agent.checkpoints import CheckpointManager
from agent.config import AgentConfig
from agent.core import CodingAgent
from agent.sessions import SessionManager
from agent.tools import ToolRegistry
from agent.tools.planning import PlanState


class TestSessionsAndCheckpoints(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_session_persistence_and_title(self) -> None:
        mgr = SessionManager(self.root)
        s = mgr.create(self.root)
        mgr.save(
            session_id=s["id"],
            workspace=self.root,
            messages=[
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "Crea un plugin VST3"},
                {"role": "assistant", "content": "Ecco il piano."},
            ],
            ui_messages=[
                {"role": "user", "text": "Crea un plugin VST3"},
                {"role": "assistant", "text": "Ecco il piano."},
            ],
            plan=[{"title": "DSP", "status": "pending"}],
        )
        reloaded = SessionManager(self.root).load(s["id"])
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded["title"], "Crea un plugin VST3")
        self.assertEqual(len(reloaded["messages"]), 2)  # system excluded
        self.assertEqual(len(reloaded["ui_messages"]), 2)

        self.assertTrue(mgr.delete(s["id"]))
        self.assertIsNone(mgr.load(s["id"]))

    def test_checkpoint_diff_and_undo_edit_and_create(self) -> None:
        cp = CheckpointManager()
        events: list[tuple[str, dict]] = []
        cfg = AgentConfig(workspace=self.root, auto_approve=True)
        reg = ToolRegistry(
            config=cfg,
            plan_state=PlanState(),
            checkpoints=cp,
            on_event=lambda k, d: events.append((k, d)),
        )

        # Create new file
        reg.execute("write_file", {"path": "app.py", "content": "x = 1\n"})
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][0], "file_diff")
        create_id = events[0][1]["id"]
        self.assertTrue(events[0][1]["created"])
        self.assertIn("+x = 1", events[0][1]["diff"])

        # Edit existing file
        reg.execute("edit_file", {"path": "app.py", "target_text": "x = 1", "replacement": "x = 42"})
        self.assertEqual(len(events), 2)
        edit_id = events[1][1]["id"]
        self.assertIn("-x = 1", events[1][1]["diff"])
        self.assertIn("+x = 42", events[1][1]["diff"])

        # Undo edit -> restores x = 1
        res_edit_undo = cp.undo(edit_id)
        self.assertTrue(res_edit_undo["ok"])
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"), "x = 1\n")

        # Undo create -> deletes file
        res_create_undo = cp.undo(create_id)
        self.assertTrue(res_create_undo["ok"])
        self.assertFalse((self.root / "app.py").exists())

    def test_streaming_deltas_and_stop(self) -> None:
        cfg = AgentConfig(workspace=self.root, auto_approve=True)
        deltas: list[str] = []
        agent = CodingAgent(
            cfg,
            on_event=lambda k, d: deltas.append(d) if k == "assistant_delta" else None,
        )

        def fake_stream(*args, **kwargs):
            for word in ("Ciao ", "da ", "nexxxt"):
                yield SimpleNamespace(
                    choices=[SimpleNamespace(delta=SimpleNamespace(content=word, tool_calls=None))]
                )

        agent.client.chat.completions.create = MagicMock(side_effect=fake_stream)
        reply = agent.run("Salutami")
        self.assertEqual(reply, "Ciao da nexxxt")
        self.assertEqual(deltas, ["Ciao ", "da ", "nexxxt"])

        # Verify cooperative stop
        def long_stream(*args, **kwargs):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Start ", tool_calls=None))])
            agent.request_stop()
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Never", tool_calls=None))])

        agent.client.chat.completions.create = MagicMock(side_effect=long_stream)
        stopped_reply = agent.run("Stop test")
        self.assertIn("interrotta", stopped_reply)


if __name__ == "__main__":
    unittest.main()
