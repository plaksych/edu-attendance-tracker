from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from email.message import Message
from io import BytesIO
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "ops"))

import lgtu_deploy as deploy
from check_compose import fixture
from common import read_env, validate_env


class CampusDeploymentTests(unittest.TestCase):
    def test_camera_inventory_is_private_and_rejects_duplicates(self):
        import json
        rows = [dict(room="R1", name="cam-R1", rtsp_url="rtsp://10.1.2.3/stream")]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pilot.json"
            path.write_text(json.dumps(rows))
            path.chmod(0o644)
            with self.assertRaises(SystemExit):
                deploy.camera_inventory(path)
            path.chmod(0o600)
            self.assertEqual(deploy.camera_inventory(path), rows)
            path.write_text(json.dumps(rows * 2))
            with self.assertRaisesRegex(SystemExit, "повторяется"):
                deploy.camera_inventory(path)

    def test_camera_import_adds_only_missing_hosts_with_consent(self):
        env = {"CAMERA_ALLOWED_CIDRS": "10.1.2.0/24"}
        rows = [dict(rtsp_url="rtsp://10.1.2.3/a"), dict(rtsp_url="rtsp://10.2.2.4/a")]
        dc = Mock()
        with patch.object(deploy, "camera_network") as update, patch.object(deploy, "setup_ops", return_value=(env, dc)), patch.object(deploy, "inspect_release"):
            with self.assertRaisesRegex(SystemExit, "--allow-hosts"):
                deploy.enable_camera_hosts(env, dc, rows, False)
            update.assert_not_called()
            deploy.enable_camera_hosts(env, dc, rows, True)
            update.assert_called_once_with(env, dc, "10.1.2.0/24,10.2.2.4/32")

    def test_failed_snapshot_never_registers_camera(self):
        dc, call = Mock(), Mock()
        from contextlib import nullcontext
        rows = [dict(room="R1", name="cam-R1", rtsp_url="rtsp://10.1.2.3/stream")]
        with patch.object(deploy, "enable_camera_hosts", return_value=({}, dc)), patch.object(deploy, "login", return_value=nullcontext(call)), patch.object(deploy, "camera_snapshot", side_effect=SystemExit("no frame")), patch("builtins.print"):
            with self.assertRaisesRegex(SystemExit, "no frame"):
                deploy.commission_cameras({}, dc, rows, False)
            call.assert_not_called()

    def test_verify_recognition_checks_both_signed_ranges_and_model(self):
        env = fixture()
        env["TLS_CERT_FILE"] = None
        prefix = f"/_media/{env['MINIO_BUCKET']}/"
        links = {"source_url": prefix + "original/a?sig=x", "annotated_url": prefix + "annotated/b?sig=y"}
        meta = {"model_sha256": env["MODEL_SHA256"], "provenance": "server_inference"}
        item = {"size_bytes": 120, "job": {"status": "completed", "result": {
            "sampled_frames": 3, "people_count": 0, "inference_metadata": meta}}}
        def call(path):
            return links if path.endswith("/media") else item
        def response(data, size, mime):
            r = BytesIO(data)
            r.status, r.headers = 206, Message()
            r.headers["Content-Type"] = mime
            r.headers["Content-Range"] = f"bytes 0-1/{size}"
            return r
        reader = Mock()
        with patch.object(deploy.urllib.request, "build_opener", return_value=reader), patch("builtins.print"):
            reader.open.side_effect = [response(b"\x00\x00", 120, "video/mp4"), response(b"\xff\xd8", 320, "image/jpeg")]
            deploy.check_upload_media(env, 1, call)
            self.assertEqual(reader.open.call_count, 2)
            for req in reader.open.call_args_list:
                self.assertEqual(req.args[0].get_header("Range"), "bytes=0-1")
                self.assertIsNone(req.args[0].get_header("Cookie"))
            reader.open.side_effect = [response(b"\x00\x00", 90, "video/mp4")]
            with self.assertRaisesRegex(SystemExit, "Размер исходного"):
                deploy.check_upload_media(env, 1, call)
            links["source_url"] = "https://other.invalid/source"
            with self.assertRaisesRegex(SystemExit, "через шлюз"):
                deploy.check_upload_media(env, 1, call)
            meta["model_sha256"] = "wrong"
            with self.assertRaisesRegex(SystemExit, "серверной модели"):
                deploy.check_upload_media(env, 1, call)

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
