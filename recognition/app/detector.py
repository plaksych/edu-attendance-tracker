"""Обёртка над YOLOv8: подсчёт людей на кадре."""

import logging
import hashlib
import hmac
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import numpy as np

from app.config import settings
from app.tiling import Tile, frame_tiles, merge, project

logger = logging.getLogger(__name__)

PERSON_CLASS_ID = 0


@dataclass
class Detection:
    person_count: int
    confidences: list[float]
    annotated_frame: np.ndarray


class PersonDetector:
    """Потокобезопасный детектор: модель загружается один раз при первом обращении."""

    def __init__(self, model_path: str) -> None:
        self._model_path = model_path
        self._model = None
        self._lock = threading.Lock()
        self.metadata: dict = {}
        self._weights = None

    def _get_model(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    path = Path(self._model_path).resolve(strict=True)
                    expected = settings.model_sha256.lower()
                    if (
                        not re.fullmatch(r"[0-9a-f]{64}", expected)
                        or path.suffix != ".pt"
                    ):
                        raise ValueError(
                            "A trusted local checkpoint and SHA-256 are required"
                        )
                    # Load the exact private copy we hashed, not a path that can change.
                    self._weights = tempfile.TemporaryDirectory(
                        prefix="verified-model-"
                    )
                    verified = Path(self._weights.name) / "model.pt"
                    digest = hashlib.sha256()
                    with path.open("rb") as source, verified.open("xb") as target:
                        for chunk in iter(lambda: source.read(1024 * 1024), b""):
                            digest.update(chunk)
                            target.write(chunk)
                    if not hmac.compare_digest(digest.hexdigest(), expected):
                        self._weights.cleanup()
                        raise ValueError("Model SHA-256 mismatch")
                    os.environ["YOLO_OFFLINE"] = "true"
                    from ultralytics import YOLO

                    self._model = YOLO(str(verified), task="detect")
                    self.metadata = {
                        "engine": "server",
                        "provenance": "server_inference",
                        "model_name": path.name,
                        "model_sha256": digest.hexdigest(),
                        "runtime": "ultralytics",
                        "runtime_version": version("ultralytics"),
                        "image_size": settings.inference_image_size,
                        "iou_threshold": settings.inference_iou_threshold,
                        "max_detections": settings.inference_max_detections,
                        "person_class_id": PERSON_CLASS_ID,
                    }
        return self._model

    def detect(self, frame: np.ndarray, conf: float) -> Detection:
        model = self._get_model()
        height, width = frame.shape[:2]
        tiles = frame_tiles(width, height, settings)
        self.metadata["tiling"] = {
            "enabled": settings.inference_tiling_enabled,
            "tiles_per_frame": len(tiles),
            "crop_size": max(tiles[0].width, tiles[0].height) if tiles else None,
            "min_overlap": settings.inference_tile_overlap,
            "merge_iou": settings.inference_tile_iou_threshold,
            "tile_input": 640,
            "video_pass_budget": settings.inference_video_pass_budget,
        }

        def predict(image, size):
            return model.predict(
                image,
                classes=[PERSON_CLASS_ID],
                conf=conf,
                imgsz=size,
                iou=settings.inference_iou_threshold,
                max_det=settings.inference_max_detections,
                verbose=False,
            )[0]

        with self._lock:
            result = predict(frame, settings.inference_image_size)
            if tiles:
                candidates = project(
                    result.boxes.data.tolist(),
                    Tile(0, 0, width, height),
                    0,
                    width,
                    height,
                )
                for source, tile in enumerate(tiles, 1):
                    crop = frame[
                        tile.y : tile.y + tile.height, tile.x : tile.x + tile.width
                    ]
                    rows = predict(np.ascontiguousarray(crop), 640).boxes.data.tolist()
                    candidates.extend(project(rows, tile, source, width, height))
                people = merge(
                    candidates,
                    settings.inference_tile_iou_threshold,
                    settings.inference_max_detections,
                )
                # Plot exactly the boxes used in the count, on the full-resolution image.
                rows = [
                    [b.left, b.top, b.right, b.bottom, b.score, PERSON_CLASS_ID]
                    for b in people
                ]
                result.update(boxes=result.boxes.data.new_tensor(rows).reshape(-1, 6))
        confidences = result.boxes.conf.tolist() if result.boxes is not None else []
        return Detection(
            person_count=len(confidences),
            confidences=[float(value) for value in confidences],
            annotated_frame=result.plot(),
        )
