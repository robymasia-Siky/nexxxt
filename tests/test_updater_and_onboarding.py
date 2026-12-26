import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from agent.config import AgentConfig
from agent.updater import (
    apply_update,
    check_for_updates,
    get_setup_diagnostics,
    get_user_profile,
    parse_github_repo,
    save_user_profile,
)
from agent.web_app import create_app


class TestUpdaterAndOnboarding(unittest.TestCase):
    def test_parse_github_repo(self) -> None:
        self.assertEqual(parse_github_repo("https://github.com/Siky/nexxxt.git"), "Siky/nexxxt")
        self.assertEqual(parse_github_repo("git@github.com:Siky/nexxxt.git"), "Siky/nexxxt")
        self.assertEqual(parse_github_repo("Siky/nexxxt"), "Siky/nexxxt")
        self.assertEqual(parse_github_repo(""), "")

    def test_setup_diagnostics_and_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = AgentConfig(workspace=root)
            diag = get_setup_diagnostics(root, cfg, strata_online=False)
            self.assertTrue(diag["needs_onboarding"])
            self.assertFalse(diag["image_venv_ready"])
            self.assertFalse(diag["comfyui_ready"])
            self.assertFalse(diag["image_models_ready"])

            save_user_profile(root, user_name="Marco", onboarding_completed=True)
            prof = get_user_profile(root)
            self.assertEqual(prof["user_name"], "Marco")
            self.assertTrue(prof["onboarding_completed"])

            diag2 = get_setup_diagnostics(root, cfg, strata_online=True)
            self.assertFalse(diag2["needs_onboarding"])
            self.assertEqual(diag2["user_name"], "Marco")

    def test_check_and_apply_zip_update_preserves_user_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "agent").mkdir()
            (root / "agent" / "core.py").write_text("# old\n", encoding="utf-8")
            (root / "sessions").mkdir()
            (root / "sessions" / "s1.json").write_text('{"keep": true}', encoding="utf-8")
            (root / ".env").write_text("SECRET=1\n", encoding="utf-8")

            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("nexxxt-main/agent/core.py", "# new\n")
                zf.writestr("nexxxt-main/sessions/s1.json", '{"overwrite": true}')
                zf.writestr("nexxxt-main/.env", "SECRET=overwritten\n")
            zip_bytes = buf.getvalue()

            class FakeResp:
                def __init__(self, status_code: int, json_data=None, content: bytes = b""):
                    self.status_code = status_code
                    self._json = json_data
                    self.content = content

                def json(self):
                    return self._json

                def raise_for_status(self):
                    if self.status_code >= 400:
                        raise RuntimeError(f"HTTP {self.status_code}")

            class FakeClient:
                def __init__(self, *args, **kwargs):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    pass

                def get(self, url: str):
                    if "api.github.com" in url:
                        return FakeResp(
                            200,
                            {
                                "sha": "abc1234567890",
                                "commit": {"message": "feat: live update", "committer": {"date": "2026-12-26T18:00:00Z"}},
                            },
                        )
                    return FakeResp(200, content=zip_bytes)

            with patch("agent.updater.httpx.Client", FakeClient), patch("agent.updater.shutil.which", return_value=None):
                chk = check_for_updates(root, repo="Siky/nexxxt", branch="main")
                self.assertTrue(chk["ok"])
                self.assertTrue(chk["update_available"])
                self.assertEqual(chk["remote_short"], "abc1234")

                res = apply_update(root, repo="Siky/nexxxt", branch="main")
                self.assertTrue(res["ok"])
                self.assertTrue(res["updated"])
                self.assertEqual((root / "agent" / "core.py").read_text(encoding="utf-8"), "# new\n")
                self.assertEqual((root / "sessions" / "s1.json").read_text(encoding="utf-8"), '{"keep": true}')
                self.assertEqual((root / ".env").read_text(encoding="utf-8"), "SECRET=1\n")

    def test_web_setup_and_update_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(AgentConfig(workspace=root))
            client = TestClient(app)
            st = client.get("/api/setup/status")
            self.assertEqual(st.status_code, 200)
            data = st.json()
            self.assertIn("needs_onboarding", data)
            self.assertIn("env_install", data)

            upd = client.get("/api/update/check")
            self.assertEqual(upd.status_code, 200)
            self.assertIn("update_available", upd.json())


if __name__ == "__main__":
    unittest.main()
