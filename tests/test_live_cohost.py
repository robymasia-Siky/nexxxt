from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from agent.config import AgentConfig
from agent.live_cohost import LiveCoHostManager
from agent.web_app import create_app


class TestLiveCoHost(unittest.TestCase):
    def test_enqueue_and_generate_reply(self) -> None:
        events: list[dict] = []
        mgr = LiveCoHostManager(AgentConfig(), broadcast_fn=lambda e: events.append(e))
        item = mgr.enqueue_message("tiktok", "Luca", "Ciao Sara, grande live!")
        self.assertIsNotNone(item)
        self.assertEqual(len(mgr.history), 1)
        self.assertEqual(events[0]["type"], "live_chat_message")

        # Spam & duplicate filtering
        self.assertIsNone(mgr.enqueue_message("tiktok", "Bot", "🔥🔥🔥"))
        self.assertIsNone(mgr.enqueue_message("tiktok", "Spammer", "Check my bio for free coins!"))
        self.assertIsNone(mgr.enqueue_message("tiktok", "Luca", "Ciao Sara, grande live!"))

        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Ciao Luca! Grazie mille di essere qui in diretta!"))]
        )
        with patch("agent.live_cohost.OpenAI", return_value=mock_client):
            reply = mgr.generate_reply("Luca", "Ciao Sara, grande live!", "tiktok", "chat")
        self.assertIn("Luca", reply)

    def test_live_endpoints_and_obs_avatar_page(self) -> None:
        app = create_app(AgentConfig())
        client = TestClient(app)

        obs = client.get("/obs-avatar")
        self.assertEqual(obs.status_code, 200)
        self.assertIn("NexxxtHumanoidAvatar", obs.text)

        st = client.get("/api/live/status")
        self.assertEqual(st.status_code, 200)
        self.assertFalse(st.json()["running"])

        tm = client.post(
            "/api/live/test_message",
            json={"platform": "telegram", "user": "Giulia", "text": "Saluti da Telegram!"},
        )
        self.assertEqual(tm.status_code, 200)
        self.assertTrue(tm.json()["ok"])
        self.assertEqual(tm.json()["item"]["user"], "Giulia")


if __name__ == "__main__":
    unittest.main()
