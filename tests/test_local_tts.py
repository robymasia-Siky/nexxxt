from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from agent.config import AgentConfig
from agent.tts_local import _resolve_voice, _split_sentences_for_prosody, is_local_voice, normalize_speech_text
from agent.web_app import create_app


class TestLocalTTS(unittest.TestCase):
    def test_italian_speech_normalization_and_sentence_splitting(self) -> None:
        norm = normalize_speech_text("nexxxt usa Qwen4 su CPU (veloce) in test_local_tts.py!", lang="it")
        self.assertIn("next", norm)
        self.assertIn("Quen 4", norm)
        self.assertIn("processore", norm)
        self.assertIn(", veloce,", norm)
        self.assertIn("test local tts", norm)
        segs = _split_sentences_for_prosody("Prima frase. Seconda frase?")
        self.assertEqual(len(segs), 2)
        self.assertGreater(segs[1][1], segs[0][1])

    def test_voice_resolution_and_detection(self) -> None:
        self.assertTrue(is_local_voice("kokoro:if_sara"))
        self.assertTrue(is_local_voice("kokoro:im_nicola"))
        self.assertFalse(is_local_voice("it-IT-ElsaNeural"))
        self.assertEqual(_resolve_voice("kokoro:if_sara"), ("if_sara", "it"))
        self.assertEqual(_resolve_voice("kokoro:im_nicola"), ("im_nicola", "it"))
        self.assertEqual(_resolve_voice("kokoro:bm_george"), ("bm_george", "en-gb"))

    def test_api_tts_uses_local_kokoro_by_default(self) -> None:
        app = create_app(AgentConfig())
        client = TestClient(app)
        fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
        with patch("agent.tts_local.synthesize_local_wav", return_value=fake_wav) as mock_synth:
            res = client.post("/api/tts", json={"text": "Ciao Siky, sono pronto!"})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.headers["content-type"], "audio/wav")
            self.assertEqual(res.content, fake_wav)
            mock_synth.assert_called_once_with("Ciao Siky, sono pronto!", "kokoro:if_sara", speed=0.78)


if __name__ == "__main__":
    unittest.main()
