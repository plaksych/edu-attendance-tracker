import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lgtu_update as update


class CampusUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.home = root / "home"
        self.state = root / "state"
        self.origin = root / "origin"
        for path in (self.home, self.state, self.origin):
            path.mkdir()
        update.git(self.origin, "init", "--quiet", "-b", "production", "--object-format=sha1")
        update.git(self.origin, "config", "user.name", "Test")
        update.git(self.origin, "config", "user.email", "test@example.invalid")
        update.git(self.origin, "config", "commit.gpgsign", "false")
        self.installed = self.commit("installed")
        (self.home / "installed").write_text(self.installed)
        self.candidate = self.commit("candidate")
        origin = patch.object(update, "ORIGIN", str(self.origin))
        origin.start()
        self.addCleanup(origin.stop)

    def commit(self, title):
        update.git(self.origin, "commit", "--quiet", "--allow-empty", "-m", title)
        return update.git(self.origin, "rev-parse", "HEAD", output=True)

    def test_preview_prefers_interrupted_revision_and_records_result(self):
        (self.home / "updating").write_text(self.candidate)
        self.commit("new branch head")
        with patch.object(update, "deploy_revision") as deploy:
            update.poll("preview", self.home, self.state)
        self.assertEqual(deploy.call_args.args[-2:], (self.candidate, None))
        result = json.loads((self.state / "result.json").read_text())
        self.assertEqual((result["sha"], result["state"]), (self.candidate, "success"))

    def test_production_waits_for_approval(self):
        with patch.object(update, "deploy_revision") as deploy:
            update.poll("production", self.home, self.state)
            deploy.assert_not_called()
            manifest = self.home / "approved-release.json"
            manifest.write_text(json.dumps({"revision": self.candidate}))
            update.poll("production", self.home, self.state)
        self.assertEqual(deploy.call_args.args[-2:], (self.candidate, manifest))

    def test_preview_reports_build_failure(self):
        error = subprocess.CalledProcessError(1, ["./deploy", "--preview", "build"])
        with patch.object(update, "deploy_revision", side_effect=error), self.assertRaises(
            subprocess.CalledProcessError
        ):
            update.poll("preview", self.home, self.state)
        result = json.loads((self.state / "result.json").read_text())
        self.assertEqual(result["state"], "failure")
        self.assertIn("Docker build failed", result["description"])
        self.assertEqual((self.home / "installed").read_text(), self.installed)

    def test_does_not_deploy_revision_off_tracked_branch(self):
        update.poll("production", self.home, self.state)
        update.git(self.origin, "reset", "--hard", self.installed)
        self.commit("different branch head")
        (self.home / "approved-release.json").write_text(json.dumps({"revision": self.candidate}))
        with patch.object(update, "deploy_revision") as deploy, self.assertRaises(
            subprocess.CalledProcessError
        ):
            update.poll("production", self.home, self.state)
        deploy.assert_not_called()
