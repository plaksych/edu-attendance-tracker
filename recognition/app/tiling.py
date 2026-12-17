"""Overlapping crops in original pixels and cross-pass person suppression."""

from dataclasses import dataclass
from math import ceil, isfinite
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.config import Settings


@dataclass(frozen=True, slots=True)
class Tile:
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class Box:
    left: float
    top: float
    right: float
    bottom: float
    score: float
    source: int


def plan_tiles(
    width: int, height: int, size: int, overlap: float, limit: int
) -> list[Tile]:
    if min(width, height, size, limit) <= 0 or not 0 <= overlap < 1:
        raise ValueError("Invalid tile geometry")
    if max(width, height) <= 640:
        return []

    def positions(length):
        last = max(0, length - size)
        steps = ceil(last / (size * (1 - overlap)))
        return [round(last * i / steps) for i in range(steps + 1)] if steps else [0]

    while size < max(width, height):
        xs, ys = positions(width), positions(height)
        if len(xs) * len(ys) <= limit:
            return [
                Tile(x, y, min(width, size), min(height, size)) for y in ys for x in xs
            ]
        size += 32
    return []


def project(rows, tile: Tile, source: int, width: int, height: int) -> list[Box]:
    """Discard truncated boxes on internal seams only, preserving frame edges."""
    boxes = []
    for left, top, right, bottom, score, *_ in rows:
        if not all(map(isfinite, (left, top, right, bottom, score))):
            continue
        left, top = max(0, left), max(0, top)
        right, bottom = min(tile.width, right), min(tile.height, bottom)
        if right <= left or bottom <= top:
            continue
        if (
            (tile.x and left <= 4)
            or (tile.y and top <= 4)
            or (tile.x + tile.width < width and right >= tile.width - 4)
            or (tile.y + tile.height < height and bottom >= tile.height - 4)
        ):
            continue
        boxes.append(
            Box(
                left + tile.x,
                top + tile.y,
                right + tile.x,
                bottom + tile.y,
                score,
                source,
            )
        )
    return boxes


def duplicate(a: Box, b: Box, iou: float) -> bool:
    dx = min(a.right, b.right) - max(a.left, b.left)
    dy = min(a.bottom, b.bottom) - max(a.top, b.top)
    if dx <= 0 or dy <= 0:
        return False
    intersection = dx * dy
    aw, bw = a.right - a.left, b.right - b.left
    ah, bh = a.bottom - a.top, b.bottom - b.top
    if intersection >= iou * (aw * ah + bw * bh - intersection):
        return True
    # A head/torso may be contained in a larger detection of the same person.
    return (
        a.source != b.source
        and intersection >= 0.8 * min(aw * ah, bw * bh)
        and abs(a.top - b.top) <= 0.25 * min(ah, bh)
        and abs(a.left + a.right - b.left - b.right) <= 0.7 * min(aw, bw)
    )


def merge(boxes: list[Box], iou: float, limit: int) -> list[Box]:
    kept = []
    for box in sorted(boxes, key=lambda b: b.score, reverse=True):
        if not any(duplicate(box, other, iou) for other in kept):
            kept.append(box)
            if len(kept) == limit:
                break
    return kept


def frame_tiles(width: int, height: int, config: "Settings") -> list[Tile]:
    if not config.inference_tiling_enabled:
        return []
    return plan_tiles(
        width,
        height,
        config.inference_tile_size,
        config.inference_tile_overlap,
        config.inference_max_tiles,
    )


def video_sample_limit(width: int, height: int, config: "Settings") -> int:
    tiles = frame_tiles(width, height, config)
    if not tiles:
        return config.max_sampled_frames
    # Reserve one additional pass over the representative frame for annotation.
    return min(
        config.max_sampled_frames,
        max(1, config.inference_video_pass_budget // (1 + len(tiles)) - 1),
    )
