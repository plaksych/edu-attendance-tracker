from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "ops"))

import lgtu_deploy as deploy
from check_compose import fixture
from common import read_env, validate_env


class CampusDeploymentTests(unittest.TestCase):
    def test_prepare_new_revision_preserves_secrets_and_legacy_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            legacy = home / "release"
            legacy.mkdir()
            (legacy / "revision").write_text("a" * 40)
            (legacy / "model.pt").write_bytes(b"old")
            env = home / "production.env"
            env.write_text("KEEP=existing\n")
            kit = home / "new.pyz"
            revision = "b" * 40
            with ZipFile(kit, "w") as archive:
                for name in deploy.FILES:
                    archive.writestr(name, "payload")
                archive.writestr("revision", revision)
                archive.writestr("model.pt", b"new")

            with (
                patch.multiple(deploy, HOME=home, ENV=env, ROOT=legacy),
                patch.object(sys, "argv", [str(kit), "prepare"]),
                patch("builtins.print"),
            ):
                deploy.select_release()
                deploy.prepare()
                deploy.prepare()
                self.assertEqual(deploy.ROOT, home / "releases" / revision)
                self.assertEqual((deploy.ROOT / "model.pt").read_bytes(), b"new")
                (home / "installed").write_text("a" * 40)
                deploy.select_release(updating=True)
                with self.assertRaisesRegex(SystemExit, "установлена другая ревизия"):
                    deploy.select_release()

            self.assertEqual(env.read_text(), "KEEP=existing\n")
            self.assertEqual((legacy / "model.pt").read_bytes(), b"old")

    def test_preview_configures_without_approval_or_interactive_addresses(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = home / "production.env"
            env.touch(mode=0o600)
            env.write_text((SCRIPTS.parent / ".env.example").read_text())
            (home / "revision").write_text("a" * 40)
            with (
                patch.multiple(deploy, HOME=home, ENV=env, ROOT=home),
                patch("builtins.input", side_effect=AssertionError("unexpected address prompt")),
            ):
                deploy.configure()
                config = read_env(env)
                self.assertEqual(config["HTTPS_BIND"], "127.0.0.1")
                self.assertEqual(config["HTTPS_PORT"], "18443")
                self.assertEqual(config["CAMERA_ALLOWED_CIDRS"], "")
                self.assertEqual(config["TLS_CERT_FILE"], str(home / "fullchain.pem"))
                deploy.update_env({"CAMERA_ALLOWED_CIDRS": "10.1.2.3/32"})
                deploy.configure()
                self.assertEqual(read_env(env)["CAMERA_ALLOWED_CIDRS"], "10.1.2.3/32")
                test_images = deploy.preview_images()
                with self.assertRaisesRegex(ValueError, "must be an immutable digest"):
                    validate_env({**fixture(), **test_images})
                validate_env({**fixture(), **test_images}, local_images=test_images.values())

    def test_camera_network_rejects_bad_addresses(self):
        for value in ("invalid", "8.8.8.8/32", "10.1.2.3/24", "fd00::/64"):
            with self.subTest(value=value), self.assertRaises(SystemExit):
                deploy.networks({"CAMERA_ALLOWED_CIDRS": value})
        config = {"CAMERA_ALLOWED_CIDRS": "10.1.2.3/32, 192.168.3.0/24"}
        self.assertEqual([str(net) for net in deploy.networks(config)], [
            "10.1.2.3/32", "192.168.3.0/24"
        ])

    def test_update_stages_secrets_and_commits_only_after_health(self):
        from unittest.mock import Mock
        import json

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = home / "production.env"
            env.write_text("KEEP=original\n")
            marker = home / "installed"
            marker.write_text("a" * 40)
            (home / "instance").write_text("test-instance")
            (home / "revision").write_text("b" * 40)
            cfg = {"volumes": {k: {"name": k} for k in ("pgdata", "miniodata")}, "services": {}}
            volume = [{"Labels": {"attendance.instance": "test-instance"}, "Driver": "local", "Options": {}}]
            dc = Mock()
            config = {"CAMERA_ALLOWED_CIDRS": "", "DB_ADMIN_USER": "owner", "DB_NAME": "test"}
            with (
                patch.multiple(deploy, HOME=home, ENV=env, ROOT=home),
                patch.object(deploy, "prepare"),
                patch.object(deploy, "configure", side_effect=lambda: deploy.update_env({"KEEP": "new"})),
                patch.object(deploy, "setup_ops", return_value=(config, dc)),
                patch.object(deploy, "inspect_release", return_value=cfg),
                patch.object(deploy, "run", return_value=Mock(stdout=json.dumps(volume))),
                patch.object(deploy, "in_namespace"),
                patch.object(deploy, "health", side_effect=[OSError, None]),
                patch("builtins.print"),
            ):
                with self.assertRaises(OSError):
                    deploy.update()
                self.assertEqual(env.read_text(), "KEEP=original\n")
                self.assertEqual(marker.read_text(), "a" * 40)
                deploy.update()
                self.assertEqual(env.read_text(), "KEEP=new\n")
                self.assertEqual(marker.read_text(), "b" * 40)
                self.assertEqual(len(list(home.glob("backup-*/database.dump"))), 2)
