import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "ops"))

import lgtu_deploy as deploy
from check_compose import fixture
from common import read_env, validate_env
from manage import SERVICES


class CampusDeploymentTests(unittest.TestCase):
    def test_failed_health_check_does_not_activate_new_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            release = home / "releases" / ("b" * 40)
            release.mkdir(parents=True)
            (release / "revision").write_text(release.name)
            manifest = release / deploy.FILES[2]
            manifest.parent.mkdir()
            manifest.write_text(json.dumps({"sha256": "c" * 64}))
            installed = home / "installed"
            previous = "a" * 40
            installed.write_text(previous)
            env = home / "production.env"
            env.touch(mode=0o600)
            original = f"MODEL_FILE={home / 'release/model.pt'}\nMODEL_SHA256=old\nKEEP=secret\n"
            env.write_text(original)
            compose = Mock()
            config = {"services": {name: {"image": "image"} for name in ["db", "minio", *SERVICES]}}
            with (
                patch.multiple(deploy, HOME=home, ENV=env, ROOT=release, PREVIEW=True),
                patch.object(deploy, "setup_ops", return_value=({"CAMERA_ALLOWED_CIDRS": ""}, compose)),
                patch.object(deploy, "inspect_release", return_value=config),
                patch.object(deploy.sp, "run", return_value=Mock(returncode=0)),
                patch.object(deploy, "in_namespace"),
                patch.object(deploy, "health", side_effect=[OSError("health failed"), None]),
            ):
                with self.assertRaisesRegex(OSError, "health failed"):
                    deploy.upgrade(None)
                self.assertEqual(installed.read_text(), previous)
                self.assertEqual(env.read_text(), original)
                self.assertEqual((home / "updating").read_text(), release.name)
                deploy.upgrade(None)
            self.assertEqual(installed.read_text(), release.name)
            self.assertEqual(read_env(env)["KEEP"], "secret")
            self.assertFalse((home / "updating").exists())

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
                patch.multiple(deploy, HOME=home, ENV=env, ROOT=legacy, PREVIEW=False),
                patch.object(sys, "argv", [str(kit), "prepare"]),
                patch("builtins.print"),
            ):
                deploy.select_release(False)
                deploy.prepare()
                deploy.prepare()
                self.assertEqual(deploy.ROOT, home / "releases" / revision)
                self.assertEqual((deploy.ROOT / "model.pt").read_bytes(), b"new")
                (home / "installed").write_text("a" * 40)
                with self.assertRaisesRegex(SystemExit, "установлена другая ревизия"):
                    deploy.select_release(False)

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
                patch.multiple(deploy, HOME=home, ENV=env, ROOT=home, PREVIEW=True),
                patch("builtins.input", side_effect=AssertionError("unexpected address prompt")),
            ):
                deploy.configure()
                config = read_env(env)
                self.assertEqual(config["HTTPS_BIND"], "127.0.0.1")
                self.assertEqual(config["HTTPS_PORT"], "18443")
                self.assertEqual(config["CAMERA_ALLOWED_CIDRS"], "")
                self.assertEqual(config["TLS_CERT_FILE"], str(home / "fullchain.pem"))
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
