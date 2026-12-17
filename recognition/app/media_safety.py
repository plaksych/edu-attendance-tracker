"""Bound input decoding and deny protocols in uploaded containers."""

import json
import math
import subprocess
import warnings
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from PIL import Image

from app.config import settings
from app.tiling import video_sample_limit


def validate_image(path: str) -> None:
    Image.MAX_IMAGE_PIXELS = settings.max_image_pixels
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(path) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValueError("unsupported_image_format")
            if image.width * image.height > settings.max_image_pixels:
                raise ValueError("image_pixel_limit")
            image.verify()


@dataclass(frozen=True)
class NormalizedVideo:
    path: str
    duration: float
    source_frames: int
    sampled: bool


def normalize_video(
    path: str, directory: str, sample_rate: float = 1.0
) -> NormalizedVideo:
    # Input is a cached pipe, not a URL. Cache permits seeking in ordinary MP4.
    # Referenced local files and network URLs are
    # unavailable to demuxers; only the generated AVI reaches OpenCV.
    with open(path, "rb") as source:
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "cache,pipe",
                "-read_ahead_limit",
                "-1",
                "-i",
                "cache:pipe:0",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,duration,nb_frames,avg_frame_rate,r_frame_rate:format=duration",
                "-of",
                "json",
            ],
            stdin=source,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=True,
        )
    info = json.loads(probe.stdout)
    stream = info["streams"][0]
    width, height = int(stream["width"]), int(stream["height"])
    if min(width, height) <= 0 or width * height > settings.max_image_pixels:
        raise ValueError("video_pixel_limit")
    duration_value = stream.get("duration")
    if duration_value in (None, "N/A"):
        duration_value = info.get("format", {}).get("duration")
    try:
        duration = float(duration_value)
    except (TypeError, ValueError):
        raise ValueError("video_duration_limit") from None
    if (
        not math.isfinite(duration)
        or not 0 < duration <= settings.max_video_duration_seconds
    ):
        raise ValueError("video_duration_limit")
    if stream.get("nb_frames") not in (None, "N/A"):
        frames = int(stream["nb_frames"])
    else:
        # Some WebM exports omit the average rate or report 0/0.
        for key in ("avg_frame_rate", "r_frame_rate"):
            try:
                fps = Fraction(stream.get(key, "0"))
            except (ValueError, ZeroDivisionError, TypeError):
                continue
            if fps > 0:
                break
        else:
            raise ValueError("video_frame_rate_unknown")
        frames = max(1, round(duration * fps))
    if not 0 < frames <= settings.max_video_frames:
        raise ValueError("video_frame_limit")
    # Full-rate MJPEG intermediates can be much larger than a camera archive.
    sample_cap = min(
        video_sample_limit(width, height, settings),
        settings.max_decoded_bytes // (width * height * 3),
    )
    if sample_cap < 1:
        raise ValueError("decode_resource_limit")
    sampled = frames > sample_cap
    filters = []
    if sampled:
        rate = min(sample_rate, sample_cap / duration)
        filters = ["-vf", f"fps={rate:.10f}:round=up"]
    output = str(Path(directory) / "sanitized.avi")
    with open(path, "rb") as source:
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-protocol_whitelist",
                "cache,pipe",
                "-read_ahead_limit",
                "-1",
                "-threads",
                "1",
                "-i",
                "cache:pipe:0",
                "-map",
                "0:v:0",
                "-an",
                "-sn",
                "-dn",
                "-t",
                str(duration),
                *filters,
                "-frames:v",
                str(sample_cap if sampled else settings.max_video_frames + 1),
                "-c:v",
                "mjpeg",
                "-q:v",
                "3",
                "-threads",
                "1",
                "-y",
                output,
            ],
            stdin=source,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=settings.job_timeout_seconds,
            check=True,
        )
    return NormalizedVideo(output, duration, frames, sampled)
