"""Measure seat-map anchors from footage (how the 6-max and 8-max maps were built).

Over many normalized canvases of one table size, find every avatar circle,
dealer button, bet chip and card-back fan, and cluster their positions. Real
anchors recur at the same pixel across frames (spread under ~1 px); animation
and chips in motion don't. Seats are ordered clockwise from the bottom seat,
and each button and bet chip is assigned to its nearest avatar, which is a
draft: check it with `plo-review seatmap`, which draws the map on footage.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from .detect import CANVAS_H, CANVAS_W
from .seatmap import BACKS_X, BACKS_Y, NAME_ROWS, STACK_ROWS, TEXT_COLUMN, avatar_centres


@dataclass
class Cluster:
    x: float
    y: float
    count: int
    spread: float  # std of positions, px


def cluster(points: list[tuple[float, float]], tolerance: float = 12.0, min_count: int = 2) -> list[Cluster]:
    groups: list[list[tuple[float, float]]] = []
    for p in points:
        for g in groups:
            if abs(g[0][0] - p[0]) < tolerance and abs(g[0][1] - p[1]) < tolerance:
                g.append(p)
                break
        else:
            groups.append([p])
    out = []
    for g in groups:
        if len(g) < min_count:
            continue
        a = np.array(g)
        x, y = np.median(a, axis=0)
        out.append(Cluster(float(x), float(y), len(g), float(a.std(axis=0).max())))
    return out


def template_hits(canvas: np.ndarray, template: np.ndarray, threshold: float = 0.8) -> list[tuple[float, float]]:
    """Centres of every match of `template` above `threshold`, best first."""
    result = cv2.matchTemplate(canvas, template, cv2.TM_CCOEFF_NORMED)
    h, w = template.shape[:2]
    hits = []
    while True:
        _, score, _, (x, y) = cv2.minMaxLoc(result)
        if score < threshold:
            return hits
        hits.append((x + w / 2, y + h / 2))
        cv2.rectangle(result, (x - w // 2, y - h // 2), (x + w // 2, y + h // 2), -1.0, -1)


def _plate_side(canvases: list[np.ndarray], ax: int, ay: int) -> str:
    """The side of the avatar where the name and stack text is."""
    def text(side: str) -> float:
        dx, w = TEXT_COLUMN[side]
        total = 0.0
        for rows in (NAME_ROWS, STACK_ROWS):
            y0, y1 = max(ay + rows[0], 0), ay + rows[0] + rows[1]
            x0, x1 = max(ax + dx, 0), ax + dx + w
            total += sum(float((cv2.cvtColor(c[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY) > 150).mean()) for c in canvases)
        return total

    return max(TEXT_COLUMN, key=text)


def _clockwise_from_bottom(c: Cluster) -> float:
    # Image y points down, so increasing angle runs bottom -> left -> top -> right.
    angle = math.degrees(math.atan2(c.y - CANVAS_H / 2, c.x - CANVAS_W / 2))
    return (angle - 90) % 360


def measure(canvases: list[np.ndarray], button: np.ndarray, bet_chip: np.ndarray, backs: np.ndarray) -> dict:
    """Draft seat map (same shape as seatmaps/*.json) plus the raw clusters."""
    # Avatars show in most frames, so a high bar filters circles found in
    # animations. A button shows only while its seat deals, but template matches
    # at 0.8 are rarely false, so two frames will do.
    avatars = cluster([p for c in canvases for p in avatar_centres(c)], min_count=max(2, len(canvases) // 10))
    buttons = cluster([p for c in canvases for p in template_hits(c, button)])
    chips = cluster([p for c in canvases for p in template_hits(c, bet_chip)])
    fans = cluster([p for c in canvases for p in template_hits(c, backs, 0.6)], tolerance=15)
    avatars.sort(key=_clockwise_from_bottom)
    if not avatars:
        raise ValueError(f"no avatar seen in enough of the {len(canvases)} canvases to call it a seat")

    def nearest(c: Cluster) -> int:
        return min(range(len(avatars)), key=lambda i: math.dist((avatars[i].x, avatars[i].y), (c.x, c.y)))

    seats = []
    for i, a in enumerate(avatars):
        seat: dict = {"avatar": [round(a.x), round(a.y)]}
        # The card-back fan hangs over the plate. The hero's seat shows no backs
        # (its own cards are face up), so fall back to where the text is.
        fan = max((f for f in fans if nearest(f) == i), key=lambda f: f.count, default=None)
        if fan:
            fx, fy = fan.x - backs.shape[1] / 2 - a.x, fan.y - backs.shape[0] / 2 - a.y
            seat["plate"] = min(BACKS_X, key=lambda side: abs(BACKS_X[side] - fx))
            if abs(fx - BACKS_X[seat["plate"]]) > 4 or abs(fy - BACKS_Y) > 4:
                seat["warning"] = f"card backs at ({fx:.0f}, {fy:.0f}), not at a known offset"
        else:
            seat["plate"] = _plate_side(canvases, round(a.x), round(a.y))
        for key, found in (("bet_chip", chips), ("button", buttons)):
            mine = sorted((c for c in found if nearest(c) == i), key=lambda c: -c.count)
            seat[key] = [round(mine[0].x), round(mine[0].y)] if mine else None
        seats.append(seat)
    return {
        "seats": seats,
        "clusters": {
            name: [(round(c.x), round(c.y), c.count, round(c.spread, 1)) for c in found]
            for name, found in (("avatars", avatars), ("buttons", buttons), ("bet_chips", chips), ("card_backs", fans))
        },
    }
