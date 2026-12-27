"""Read player names and action labels with Apple Vision.

Names sit on the seat plate above the stack. The client truncates long names
with ".." ("Letdagamesbe.."), so the truncated form is the identity. The plate's
curved border can come back as a stray "/" or "|" at either end.

Action labels sit under the plate. Seen on footage (2026-12-18): CALL, CHECK,
RAISE, BET, FOLD, SB, BB, STRADDLE, POST, SITTING OUT, ALL-IN. Vision reads them
cleanly apart from "B8" for "BB", so reads are snapped to that vocabulary. Any
other text comes back as "?TEXT", so a label we haven't met shows up in the cache
instead of passing for an empty box (as STRADDLE did at first). A showdown hand
label or popup crossing the box gives a few of these too.
"""

from __future__ import annotations

import difflib

import cv2
import numpy as np

from .numbers import Ocr, vision_ocr
from .seatmap import Box

ACTIONS = ("FOLD", "CHECK", "CALL", "BET", "RAISE", "ALL-IN", "SB", "BB", "STRADDLE", "POST", "SITTING OUT")
UPSCALE = 3
_BORDER = "/|\\()[]: "  # the plate's curved edge, read as a character


def _ocr_box(canvas: np.ndarray, box: Box, ocr: Ocr) -> str:
    x, y, w, h = box
    crop = canvas[y : y + h, x : x + w]
    return ocr(cv2.resize(crop, None, fx=UPSCALE, fy=UPSCALE, interpolation=cv2.INTER_CUBIC)).strip()


def clean_name(raw: str) -> str | None:
    """A name as read, minus stray border characters at either end."""
    name = raw.strip().strip(_BORDER)
    return name or None


def read_name(canvas: np.ndarray, box: Box, ocr: Ocr = vision_ocr) -> str | None:
    return clean_name(_ocr_box(canvas, box, ocr))


def snap_action(raw: str) -> str | None:
    """The action label a read most likely is, "?TEXT" if it's none of them, or
    None if there's no text."""
    text = raw.upper().replace("8", "B").replace("0", "O").strip()
    if not text:
        return None
    if text in ACTIONS:
        return text
    close = difflib.get_close_matches(text, ACTIONS, n=1, cutoff=0.75)
    return close[0] if close else f"?{raw.upper().strip()}"


def read_action(canvas: np.ndarray, box: Box, ocr: Ocr = vision_ocr) -> str | None:
    return snap_action(_ocr_box(canvas, box, ocr))
