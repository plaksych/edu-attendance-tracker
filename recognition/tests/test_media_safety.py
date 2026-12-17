import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from app.config import settings
from app.media_safety import normalize_video, validate_image


class MediaSafetyTests(unittest.TestCase):
    def test_missing_stream_duration_and_unknown_average_rate(self):
        stream = dict(
            width=32,
            height=32,
            duration="N/A",
            avg_frame_rate="0/0",
            r_frame_rate="25/1",
        )
        probe = SimpleNamespace(
            stdout=json.dumps(
                dict(streams=[stream], format={"duration": "60"})
            ).encode()
        )
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("app.media_safety.subprocess.run", return_value=probe),
        ):
            source = Path(folder) / "input.webm"
            source.touch()
            result = normalize_video(str(source), folder)
            self.assertEqual((result.duration, result.source_frames), (60, 1500))
            stream["r_frame_rate"] = "0/0"
            probe.stdout = json.dumps(
                dict(streams=[stream], format={"duration": "60"})
            ).encode()
            with self.assertRaisesRegex(ValueError, "video_frame_rate_unknown"):
                normalize_video(str(source), folder)

    def test_tiled_video_samples_across_entire_recording(self):
        stream = dict(width=1920, height=1080, duration="120", avg_frame_rate="25/1")
        probe = SimpleNamespace(stdout=json.dumps(dict(streams=[stream])).encode())
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("app.media_safety.subprocess.run", return_value=probe) as run,
            patch.object(settings, "inference_tiling_enabled", True),
        ):
            path = Path(folder) / "input.mp4"
            path.touch()
            video = normalize_video(str(path), folder, 1)
            args = run.call_args.args[0]
            self.assertTrue(video.sampled)
            self.assertEqual(args[args.index("-frames:v") + 1], "8")
            self.assertEqual(args[args.index("-vf") + 1], "fps=0.0666666667:round=up")

    def test_pixel_limit_before_opencv_decode(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "image.png"
            Image.new("RGB", (20, 20)).save(path)
            with patch.object(settings, "max_image_pixels", 100):
                with self.assertRaises((ValueError, Image.DecompressionBombError)):
                    validate_image(str(path))

    def test_video_commands_forbid_file_and_network_input_protocols(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.mp4"
            source.write_bytes(b"test")
            probe = SimpleNamespace(
                stdout=json.dumps(
                    {
                        "streams": [
                            {"width": 16, "height": 16, "avg_frame_rate": "25/1"}
                        ],
                        "format": {"duration": "1"},
                    }
                ).encode()
            )
            with patch("app.media_safety.subprocess.run", return_value=probe) as run:
                normalize_video(str(source), directory)
            for call in run.call_args_list:
                args = call.args[0]
                self.assertEqual(
                    args[args.index("-protocol_whitelist") + 1], "cache,pipe"
                )
                self.assertEqual(args[args.index("-i") + 1], "cache:pipe:0")
                self.assertIn("timeout", call.kwargs)
                self.assertNotIn("shell", call.kwargs)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg unavailable"
    )
    def test_real_tiny_mp4_with_tail_moov_can_be_safely_decoded(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=32x32:d=0.2:r=10",
                    "-c:v",
                    "mpeg4",
                    str(source),
                ],
                check=True,
                timeout=10,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            output = normalize_video(str(source), directory)
            self.assertGreater(Path(output.path).stat().st_size, 0)
            self.assertEqual(output.source_frames, 2)

    @unittest.skipUnless(shutil.which("ffprobe"), "FFprobe unavailable")
    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg unavailable")
    def test_archive_is_sampled_across_its_original_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "lecture.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=32x32:r=25:d=900",
                    "-c:v",
                    "mpeg4",
                    str(source),
                ],
                check=True,
                timeout=30,
            )
            video = normalize_video(str(source), directory)
            self.assertTrue(video.sampled)
            self.assertEqual(video.source_frames, 22500)
            self.assertEqual(video.duration, 900)
            result = subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=nb_frames,duration",
                    "-of",
                    "json",
                    video.path,
                ]
            )
            stream = json.loads(result)["streams"][0]
            self.assertEqual(int(stream["nb_frames"]), settings.max_sampled_frames)
            self.assertAlmostEqual(float(stream["duration"]), 900)

    @unittest.skipUnless(shutil.which("ffprobe"), "FFprobe unavailable")
    def test_real_playlist_cannot_read_local_file(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "playlist"
            source.write_text(
                "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n"
            )
            with self.assertRaises(subprocess.CalledProcessError):
                normalize_video(str(source), directory)
