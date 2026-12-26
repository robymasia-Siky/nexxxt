from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from agent.config import AgentConfig
from agent.web_app import create_app


class TestWebApp(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(create_app(AgentConfig(workspace=Path.cwd())))

    def test_index_and_status(self) -> None:
        res_idx = self.client.get("/")
        self.assertEqual(res_idx.status_code, 200)
        self.assertIn("nexxxt", res_idx.text)

        res_status = self.client.get("/api/status")
        self.assertEqual(res_status.status_code, 200)
        data = res_status.json()
        self.assertIn("strata_online", data)
        self.assertIn("workspace", data)

    def test_config_update(self) -> None:
        res = self.client.post("/api/config", json={"auto_approve": True})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["ok"])
        self.assertTrue(res.json()["auto_approve"])

    def test_upload_text_file(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(AgentConfig(workspace=Path(tmp)))
            client = TestClient(app)
            res = client.post(
                "/api/upload",
                files={"file": ("sample.py", b"def ping():\n    return 'pong'\n", "text/x-python")},
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data["ok"])
            self.assertEqual(data["kind"], "text")
            self.assertIn("def ping()", data["preview"])

    def test_websocket_approval_does_not_deadlock(self) -> None:
        import json
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        import agent.core as core_mod

        call_count = {"n": 0}

        def fake_stream(*args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] == 1:
                yield SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(
                                content=None,
                                tool_calls=[
                                    SimpleNamespace(
                                        index=0,
                                        id="call_plan_1",
                                        function=SimpleNamespace(
                                            name="propose_plan",
                                            arguments=json.dumps(
                                                {"title": "Demo", "summary": "Test", "steps": ["S1"]}
                                            ),
                                        ),
                                    )
                                ],
                            )
                        )
                    ]
                )
            else:
                yield SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(content="Piano approvato e avviato!", tool_calls=None)
                        )
                    ]
                )

        orig = core_mod.OpenAI
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = fake_stream
        core_mod.OpenAI = lambda *a, **k: mock_client
        try:
            with tempfile.TemporaryDirectory() as tmp:
                app = create_app(AgentConfig(workspace=Path(tmp), auto_approve=True))
                with TestClient(app) as c:
                    with c.websocket_connect("/ws") as ws:
                        ws.send_json({"type": "chat", "message": "Crea demo"})
                        got_final = False
                        for _ in range(30):
                            msg = ws.receive_json()
                            if msg.get("type") == "approval_request":
                                ws.send_json(
                                    {"type": "approval_response", "id": msg["id"], "approved": True, "feedback": ""}
                                )
                            elif msg.get("type") == "assistant_message":
                                self.assertIn("Piano approvato", msg["data"])
                                got_final = True
                            elif msg.get("type") == "run_end":
                                break
                        self.assertTrue(got_final, "WebSocket approval deadlocked or never resolved!")
        finally:
            core_mod.OpenAI = orig

    def test_websocket_immediate_counter_preempts_running_task(self) -> None:
        import tempfile
        import threading
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        import agent.core as core_mod

        call_count = {"n": 0}

        class BlockingFirstStream:
            def __init__(self) -> None:
                self._closed = threading.Event()
                self._yielded = False

            def __iter__(self):
                return self

            def __next__(self):
                if not self._yielded:
                    self._yielded = True
                    return SimpleNamespace(
                        choices=[SimpleNamespace(delta=SimpleNamespace(content="Inizio A...", tool_calls=None))]
                    )
                self._closed.wait(timeout=5.0)
                raise StopIteration

            def close(self) -> None:
                self._closed.set()

        def fake_stream(*args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return BlockingFirstStream()
            return iter(
                [
                    SimpleNamespace(
                        choices=[SimpleNamespace(delta=SimpleNamespace(content="Ricevuto B!", tool_calls=None))]
                    )
                ]
            )

        orig = core_mod.OpenAI
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = fake_stream
        core_mod.OpenAI = lambda *a, **k: mock_client
        try:
            with tempfile.TemporaryDirectory() as tmp:
                app = create_app(AgentConfig(workspace=Path(tmp), auto_approve=True))
                with TestClient(app) as c:
                    with c.websocket_connect("/ws") as ws:
                        ws.send_json({"type": "chat", "message": "Fai A"})
                        sent_counter = False
                        got_b = False
                        run_ends = 0
                        for _ in range(40):
                            msg = ws.receive_json()
                            if msg.get("type") == "assistant_delta" and not sent_counter:
                                sent_counter = True
                                ws.send_json({"type": "chat", "message": "No, fai invece B"})
                            elif msg.get("type") == "assistant_message" and "Ricevuto B!" in msg.get("data", ""):
                                got_b = True
                            elif msg.get("type") == "run_end":
                                run_ends += 1
                                if got_b and run_ends >= 2:
                                    break
                        self.assertTrue(sent_counter)
                        self.assertTrue(got_b, "Immediate counter message did not preempt and run!")
        finally:
            core_mod.OpenAI = orig


if __name__ == "__main__":
    unittest.main()
