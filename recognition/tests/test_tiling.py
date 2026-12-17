import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

import numpy as np

from app.config import settings
from app.detector import PersonDetector
from app.tiling import Box, Tile, merge, plan_tiles, project, video_sample_limit


class Tensor(np.ndarray):
    def new_tensor(self, data):
        return np.array(data).view(Tensor)


class Result:
    def __init__(self, rows):
        self.update(np.array(rows).reshape(-1, 6).view(Tensor))

    def update(self, boxes):
        self.boxes = SimpleNamespace(data=boxes, conf=boxes[:, 4])

    def plot(self):
        return self.boxes.data.copy()


class TilingTests(unittest.TestCase):
    def test_lecture_video_budget(self):
        from app.runner import profile_environment

        with patch.dict("os.environ", profile_environment(True)):
            config = type(settings)()
        self.assertEqual(config.inference_tile_size, 288)
        self.assertEqual(config.inference_max_tiles, 60)
        tiles = plan_tiles(1920, 1080, 288, 0.25, 60)
        samples = video_sample_limit(1920, 1080, config)
        self.assertLessEqual(
            (1 + samples) * (1 + len(tiles)), config.inference_video_pass_budget
        )
        self.assertEqual(profile_environment(False), {})

    def test_grid_covers_borders_and_obeys_limit(self):
        self.assertEqual(plan_tiles(640, 480, 416, 0.25, 24), [])
        for w, h in [(1920, 1080), (1080, 1920), (8192, 900), (4000, 4000), (641, 83)]:
            tiles = plan_tiles(w, h, 416, 0.25, 24)
            self.assertLessEqual(len(tiles), 24)
            self.assertEqual((tiles[0].x, tiles[0].y), (0, 0))
            self.assertEqual(
                (tiles[-1].x + tiles[-1].width, tiles[-1].y + tiles[-1].height), (w, h)
            )
            for axis, span in [("x", "width"), ("y", "height")]:
                starts = sorted({getattr(t, axis) for t in tiles})
                for a, b in zip(starts, starts[1:]):
                    self.assertLessEqual(b - a, getattr(tiles[0], span) * 0.75 + 1)

    def test_seams_invalid_rectangles_and_outer_edges(self):
        rows = [
            [0, 0, 40, 40, 0.8],
            [100, 50, 415, 150, 0.9],
            [20, 30, 20, 50, 0.6],
            [5, 4, 50, 55, float("nan")],
        ]
        self.assertEqual(
            project(rows, Tile(0, 0, 416, 416), 1, 720, 416),
            [Box(0, 0, 40, 40, 0.8, 1)],
        )
        self.assertEqual(
            project(rows, Tile(304, 0, 416, 416), 2, 720, 416),
            [Box(404, 50, 719, 150, 0.9, 2)],
        )

    def test_nested_detection_and_seated_neighbor(self):
        head = Box(20, 10, 60, 55, 0.7, 1)
        torso = Box(10, 10, 70, 145, 0.9, 0)
        neighbor = Box(20, 75, 60, 120, 0.8, 1)
        self.assertEqual(merge([head, neighbor, torso], 0.45, 300), [torso, neighbor])
        self.assertEqual(merge([head, neighbor, torso], 0.45, 1), [torso])

    def test_model_merges_on_original_frame_before_plotting(self):
        detector = PersonDetector("unused")
        detector._model = Mock()
        detector._model.predict.side_effect = [
            [Result([[310, 10, 350, 60, 0.6, 0]])],
            [Result([[310, 10, 350, 60, 0.9, 0]])],
            [Result([[6, 10, 46, 60, 0.8, 0], [150, 70, 210, 120, 0.5, 0]])],
        ]
        with (
            patch.object(settings, "inference_tile_size", 416),
            patch.object(settings, "inference_tiling_enabled", True),
        ):
            detection = detector.detect(np.zeros((400, 720, 3), dtype=np.uint8), 0.22)
        self.assertEqual(detection.person_count, 2)
        self.assertEqual(detection.confidences, [0.9, 0.5])
        self.assertEqual(
            detection.annotated_frame.tolist(),
            [[310, 10, 350, 60, 0.9, 0], [454, 70, 514, 120, 0.5, 0]],
        )
        self.assertEqual(detector.metadata["tiling"]["tiles_per_frame"], 2)
        self.assertTrue(
            all(
                c.kwargs["conf"] == 0.22 for c in detector._model.predict.call_args_list
            )
        )

    def test_empty_and_disabled(self):
        detector = PersonDetector("unused")
        detector._model = Mock()
        detector._model.predict.return_value = [Result([])]
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for enabled in (False, True):
            detector._model.predict.reset_mock()
            with patch.object(settings, "inference_tiling_enabled", enabled):
                self.assertEqual(detector.detect(frame, 0.22).person_count, 0)
                if enabled:
                    self.assertGreater(detector._model.predict.call_count, 1)
                else:
                    detector._model.predict.assert_called_once()

    def test_video_pass_budget_includes_annotation(self):
        with patch.object(settings, "inference_tiling_enabled", True):
            self.assertEqual(video_sample_limit(1920, 1080, settings), 8)
            self.assertEqual(
                video_sample_limit(640, 480, settings), settings.max_sampled_frames
            )
        with patch.object(settings, "inference_tiling_enabled", False):
            self.assertEqual(
                video_sample_limit(1920, 1080, settings), settings.max_sampled_frames
            )
