"""Read chip amounts (pot, stacks, bets) off a normalized canvas.

Every amount is drawn next to a teal chip icon: "POT: <chip> 3.41",
"<chip> 12.86 CHIPS", and a bet's "0.05" on the plate's side of its chip.
Whole amounts drop the decimals ("4 CHIPS", "POT: 3").

The amount is located without OCR: find the chip, then the run of digit-tall
glyphs (and the decimal point) reading away from it, which stops before the
small caps of "CHIPS". Everything outside that run is painted over with the
background, and Apple Vision reads what's left.

Why not digit templates (the original plan): at ~11 px tall neighbouring digits
touch and an averaged template blurs, and a template decoder tried 2026-12-18
was confidently wrong ("4.64" read as "4.44", "0.60" as "0.40"). Vision read the
same crops cleanly at ~25 ms each. Its weak spot is a lone character: it drops
or misreads a single "4" or "6". So the number crop is shown to it twice, side
by side with a wide gap, and the read counts only if both copies agree: a single
digit then has context, and a misread rarely repeats identically.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

from .seatmap import Box

CHIP_HUE = (75, 93)  # OpenCV hue of the teal chip icon (measured 83-86)
MIN_CHIP_AREA = 30  # px after joining the ring's pieces; the icon is ~80
RUN_GAP = 6  # blank columns that end a number outright
DIGIT_MIN_H = 8  # digits are 10-11 px tall; CHIPS small caps 6-7
DIM_BOOST = 1.8  # a dimmed plate is ~0.6x as bright (chip V 74-94 vs 114-156)
LABEL_GAP = 4  # px left between "POT:" and its number once the chip is gone
UPSCALE = 4  # Vision reads ~40 px digits far better than 11 px ones
AMOUNT = re.compile(r"\d+(\.\d\d)?")
# Vision's look-alikes in a field that can only hold digits and a point.
_LOOKALIKES = str.maketrans({",": ".", "O": "0", "o": "0", "D": "0", "l": "1", "I": "1", "|": "1", "S": "5"})

Ocr = Callable[[np.ndarray], str]


@dataclass(frozen=True)
class NumberRead:
    text: str  # as read, e.g. "12.86"; "" when the chip is there but no amount could be read
    confident: bool  # both copies agree and the text is a well-formed amount
    dimmed: bool = False  # the plate is drawn dimmed (seen on a player sitting out)

    @property
    def value(self) -> float | None:
        return float(self.text) if self.confident else None


def vision_ocr(image: np.ndarray) -> str:
    """All text Apple Vision finds in a BGR image, space-separated (macOS only)."""
    from ocrmac import ocrmac  # optional dependency: `uv run --extra ocr`
    from PIL import Image

    rgb = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    lines = ocrmac.OCR(rgb, recognition_level="accurate", language_preference=["en-US"]).recognize()
    return " ".join(text for text, _, _ in lines)


def _text_mask(hsv: np.ndarray) -> np.ndarray:
    return (hsv[..., 2] > 120) & (hsv[..., 1] < 70)


def _chip(hsv: np.ndarray) -> tuple[int, int] | None:
    """(left, right) columns of the chip icon, or None if it isn't visible."""
    lo, hi = CHIP_HUE
    mask = ((hsv[..., 0] >= lo) & (hsv[..., 0] <= hi) & (hsv[..., 1] > 90) & (hsv[..., 2] > 100)).astype(np.uint8)
    # At canonical scale the icon's ring breaks into small pieces; join them.
    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n < 2:
        return None
    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[best, cv2.CC_STAT_AREA] < MIN_CHIP_AREA:
        return None
    x, w = int(stats[best, cv2.CC_STAT_LEFT]), int(stats[best, cv2.CC_STAT_WIDTH])
    return x + 1, x + w - 1  # undo the dilation


def _run(text: np.ndarray, start: int, step: int) -> tuple[int, int] | None:
    """Columns [a, b) of the number nearest `start`, reading away from the chip
    (`step` +1 rightwards, -1 leftwards).

    Ink splits into column groups at blank columns. The number is the groups
    that are digit-tall (touching digits make one wide group) or a dot-sized
    blob, taken in order from the chip; it ends at the first other group (the
    small caps of "CHIPS", 3 px after the digits) or at RUN_GAP blank columns.
    """
    ink = text.any(axis=0)
    groups: list[tuple[int, int]] = []  # (first, last) column in reading order
    x, n, blank = start, text.shape[1], 0
    while 0 <= x < n:
        if ink[x]:
            if groups and blank == 0:
                groups[-1] = (groups[-1][0], x)
            elif groups and blank >= RUN_GAP:
                break
            else:
                groups.append((x, x))
            blank = 0
        elif groups:
            blank += 1
        x += step
    kept: list[tuple[int, int]] = []
    tallest = 0
    for g0, g1 in groups:
        lo, hi = min(g0, g1), max(g0, g1) + 1
        rows = np.nonzero(text[:, lo:hi].any(axis=1))[0]
        h = int(rows.max()) - int(rows.min()) + 1
        tallest = max(tallest, h)
        digit = h >= DIGIT_MIN_H and h >= tallest - 2
        point = h <= 3 and hi - lo <= 3 and bool(kept)
        if not (digit or point):
            break
        kept.append((lo, hi))
    if not kept:
        return None
    return min(lo for lo, _ in kept), max(hi for _, hi in kept)


# The word drawn with an amount, as Vision spells it; it also tells Vision
# which way up the digits are (a lone "6" alone reads as "9").
LABELS = {
    "pot": re.compile(r"P[O0]T\s*:?\s*(\S+)"),
    "stack": re.compile(r"(\S+?)\s*CH[I1l|]?P[S5]?"),
}
_BARE = re.compile(r"(\S+)")


def number_crop(canvas: np.ndarray, box: Box, side: str = "right", keep_label: bool = False) -> np.ndarray | None:
    """What Vision gets to read for the amount beside the chip in `box`, at
    canonical scale: the chip painted over and, unless `keep_label`, everything
    but the number too. None when there's no chip; an empty array when there's
    a chip but no digits beside it."""
    x, y, w, h = box
    crop = canvas[y : y + h, x : x + w]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    chip = _chip(hsv)
    if chip is None:
        return None
    text = _text_mask(hsv)
    text[:, max(chip[0] - 1, 0) : chip[1] + 1] = False
    run = _run(text, chip[1] + 1, 1) if side == "right" else _run(text, chip[0] - 2, -1)
    if run is None:
        return np.zeros((0, 0, 3), np.uint8)
    a, b = run
    rows = np.nonzero(text[:, a:b].any(axis=1))[0]
    top, bottom = int(rows.min()), int(rows.max()) + 1
    background = np.median(crop.reshape(-1, 3)[~text.ravel()], axis=0).astype(np.uint8)
    out = crop.copy()
    if keep_label:
        out[:, max(chip[0] - 2, 0) : chip[1] + 2] = background
        # A label left of the chip ("POT:") is now a chip's width from its
        # number, and Vision drops a lone digit that far off ("POT: 0" read as
        # "POT:"). Close the gap to an ordinary space.
        before = np.nonzero(text[:, : chip[0]].any(axis=0))[0]
        if side == "right" and len(before) and a - (int(before[-1]) + 1) > LABEL_GAP:
            out = np.hstack([out[:, : int(before[-1]) + 1], out[:, a - LABEL_GAP :]])
        return out
    out[:] = background
    out[top:bottom, a:b] = crop[top:bottom, a:b]
    pad = 5
    return out[max(top - pad, 0) : bottom + pad, max(a - pad, 0) : b + pad]


def read_amount(
    canvas: np.ndarray, box: Box, kind: str = "bet", side: str = "right", ocr: Ocr = vision_ocr
) -> NumberRead | None:
    """The amount beside the chip icon in `box`. `kind` is "pot", "stack" or
    "bet"; `side` is where a bet's digits sit relative to its chip (the plate's
    side). None when there's no chip: no amount shown, or something covers it.

    The image is shown to Vision twice, side by side; the read is confident only
    if both copies give the same well-formed amount.
    """
    label = LABELS.get(kind)
    side = side if label is None else "right"
    crop, dimmed = number_crop(canvas, box, side, keep_label=label is not None), False
    if crop is None:
        x, y, w, h = box
        brighter = cv2.convertScaleAbs(canvas[y : y + h, x : x + w], alpha=DIM_BOOST)
        crop, dimmed = number_crop(brighter, (0, 0, w, h), side, keep_label=label is not None), True
    if crop is None:
        return None
    if crop.size == 0:
        return NumberRead("", False, dimmed)
    h = crop.shape[0]
    gap = np.empty((h, 3 * h, 3), np.uint8)
    gap[:] = np.median(crop.reshape(-1, 3), axis=0)
    twice = cv2.resize(np.hstack([crop, gap, crop]), None, fx=UPSCALE, fy=UPSCALE, interpolation=cv2.INTER_CUBIC)
    found = [m.translate(_LOOKALIKES) for m in (label or _BARE).findall(ocr(twice))]
    amounts = [t for t in found if AMOUNT.fullmatch(t)]
    if len(found) == 2 and len(amounts) == 2 and amounts[0] == amounts[1]:
        return NumberRead(amounts[0], True, dimmed)
    return NumberRead(amounts[0] if amounts else "", False, dimmed)
