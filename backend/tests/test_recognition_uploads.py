from io import BytesIO
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from tempfile import TemporaryFile
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
import pytest
from PIL import Image

from starlette.datastructures import Headers, UploadFile

from app.models.enums import RecognitionMediaType
from app.services.recognition_uploads import RecognitionUploadError, describe_upload


def upload(filename: str, content_type: str, body: bytes = b"data") -> UploadFile:
    return UploadFile(
        file=BytesIO(body),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


class RecognitionUploadValidationTests(unittest.TestCase):
    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe") and Path("/dev/fd").exists(),
        "requires FFmpeg and file descriptors",
    )
    def test_probe_reuses_upload_spool_and_rewinds_for_storage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "lecture.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=s=32x32:r=2:d=1",
                    "-c:v",
                    "mpeg4",
                    str(path),
                ],
                check=True,
                timeout=10,
            )
            with (
                path.open("r+b") as stream,
                patch(
                    "app.services.file_validation.shutil.copyfileobj",
                    side_effect=AssertionError("extra copy"),
                ),
            ):
                stream.seek(0, 2)
                stream.write(struct.pack(">I4s", 65536, b"free") + bytes(65528))
                stream.flush()
                result = describe_upload(
                    UploadFile(file=stream, filename="lecture.mp4")
                )
                self.assertEqual(result.size_bytes, path.stat().st_size)
                self.assertEqual(stream.tell(), 0)
                self.assertEqual(stream.read(), path.read_bytes())

    def test_250_mib_boundary(self):
        limit = 250 * 1024**2
        with (
            TemporaryFile() as stream,
            patch("app.services.recognition_uploads.validate_video"),
        ):
            file = UploadFile(file=stream, filename="lecture.mp4")
            stream.truncate(limit)
            self.assertEqual(describe_upload(file).size_bytes, limit)
            stream.truncate(limit + 1)
            with self.assertRaisesRegex(RecognitionUploadError, "250"):
                describe_upload(file)

    def test_accepts_image_by_extension_and_content_type(self) -> None:
        stream = BytesIO()
        Image.new("RGB", (8, 8)).save(stream, "PNG")
        body = stream.getvalue()
        descriptor = describe_upload(upload("auditorium.png", "image/png", body))

        self.assertEqual(descriptor.media_type, RecognitionMediaType.image)
        self.assertEqual(descriptor.content_type, "image/png")
        self.assertEqual(descriptor.size_bytes, len(body))

    def test_accepts_video_when_browser_uses_generic_content_type(self) -> None:
        probe = SimpleNamespace(
            stdout=b'{"streams":[{"width":320,"height":240}],"format":{"duration":"1"}}'
        )
        with patch("app.services.file_validation.subprocess.run", return_value=probe):
            descriptor = describe_upload(
                upload("lesson.mp4", "application/octet-stream", b"0000ftypisom0000")
            )

        self.assertEqual(descriptor.media_type, RecognitionMediaType.video)
        self.assertEqual(descriptor.content_type, "video/mp4")

    def test_rejects_fake_image_and_video(self):
        for name, kind in (("fake.png", "image/png"), ("fake.mp4", "video/mp4")):
            with self.assertRaises(RecognitionUploadError):
                describe_upload(upload(name, kind, b"not real media"))

    def test_rejects_mismatched_file_type(self) -> None:
        with self.assertRaisesRegex(RecognitionUploadError, "не соответствует"):
            describe_upload(upload("lesson.mp4", "image/png"))

    def test_rejects_empty_file(self) -> None:
        with self.assertRaisesRegex(RecognitionUploadError, "пустой"):
            describe_upload(upload("frame.jpg", "image/jpeg", b""))


if __name__ == "__main__":
    unittest.main()


@pytest.mark.parametrize("lecture", [False, True])
def test_manual_recording_bound_to_lesson(world, lecture):
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    from test_access import login
    from app.models import Measurement
    from app.services.recognition_uploads import UploadDescriptor

    client, factory = world
    headers = login(client, "operator")
    with factory() as db:
        room_id = 1
        if lecture:
            from app.models import Session, Classroom

            room = Classroom(number="458")
            schedule = db.get(Session, 1).schedule
            schedule.extra_classrooms.append(room)
            db.flush()
            room_id = room.id
        db.add(
            Measurement(
                session_id=1,
                type="after_start",
                planned_at=datetime(2026, 9, 23, 6, 10, tzinfo=timezone.utc),
            )
        )
        db.commit()

    def send(key="demo", **changes):
        return client.post(
            "/api/v1/recognition/uploads",
            headers={**headers, "Idempotency-Key": key},
            files={"file": ("lesson.mp4", b"video", "video/mp4")},
            data=dict(
                {
                    "classroom_id": room_id,
                    "session_id": 1,
                    "measurement_id": 1,
                    "recording_time": "09:10",
                },
                **changes,
            ),
        )

    descriptor = UploadDescriptor(
        "lesson.mp4", ".mp4", RecognitionMediaType.video, "video/mp4", 5
    )
    with (
        patch(
            "app.services.recognition_uploads.describe_upload", return_value=descriptor
        ),
        patch(
            "app.services.recognition_uploads.store_upload",
            return_value=("private", "demo.mp4"),
        ) as store,
    ):
        assert send(confidence_threshold="0.5").status_code == 403
        assert send(classroom_id=2).status_code == 422
        assert send(recording_time="11:00").status_code == 422
        assert send(session_id=2, classroom_id=2).status_code == 422
        response = send()
        assert response.status_code == 202, response.text
        stamp = datetime.fromisoformat(response.json()["recorded_at"])
        if stamp.tzinfo:
            stamp = stamp.astimezone(ZoneInfo("Europe/Moscow"))
        assert stamp.replace(tzinfo=None) == datetime(2026, 9, 23, 9, 10)
        assert response.json()["measurement_id"] == 1
        assert response.json()["job"]["lecture_hall"] is lecture
        assert response.json()["job"]["confidence_threshold"] == (
            0.18 if lecture else 0.7
        )
        assert send().json()["id"] == response.json()["id"]
        assert send(key="duplicate").status_code == 409
        assert client.get("/api/v1/sessions/1").json()["measurements"][0]["has_upload"]
        store.assert_called_once()


def test_upload_threshold_config_and_admin_calibration(world, monkeypatch):
    from app.core.config import settings
    from test_access import login

    client, _ = world
    monkeypatch.setattr(settings, "recognition_confidence_threshold", 0.29)
    headers = login(client, "admin")
    image = BytesIO()
    Image.new("RGB", (32, 32)).save(image, format="PNG")
    for key, fields, expected in [
        ("configured", {}, 0.29),
        ("calibration", {"confidence_threshold": "0.5"}, 0.5),
    ]:
        with patch(
            "app.services.recognition_uploads.store_upload",
            return_value=("private", key),
        ):
            response = client.post(
                "/api/v1/recognition/uploads",
                headers={**headers, "Idempotency-Key": key},
                files={"file": ("sample.png", image.getvalue(), "image/png")},
                data=fields,
            )
        assert response.status_code == 202, response.text
        assert response.json()["job"]["confidence_threshold"] == expected
