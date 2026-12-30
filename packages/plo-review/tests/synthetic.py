"""Synthetic client windows for tests. Real templates are cropped from the
client and stay out of the repo, so tests draw stand-ins with the same layout."""

import cv2
import numpy as np

from plo_review import detect as d

TITLE_GREY = 41
CANVAS_GREY = 22


def logo() -> np.ndarray:
    img = np.full((d.LOGO_SIZE, d.LOGO_SIZE, 3), TITLE_GREY, np.uint8)
    card = np.array([[6, 2], [20, 2], [16, 20], [2, 20]], np.int32)
    cv2.fillPoly(img, [card + [1, 0]], (40, 20, 220))  # red edge
    cv2.fillPoly(img, [card - [1, 0]], (220, 60, 30))  # blue edge
    cv2.fillPoly(img, [np.array([[8, 4], [18, 4], [14, 18], [4, 18]], np.int32)], (245, 245, 245))
    cv2.circle(img, (11, 11), 2, (0, 0, 0), -1)
    return img


def close() -> np.ndarray:
    img = np.full((d.CLOSE_SIZE, d.CLOSE_SIZE, 3), TITLE_GREY, np.uint8)
    cv2.line(img, (3, 3), (14, 14), (235, 235, 235), 2)
    cv2.line(img, (14, 3), (3, 14), (235, 235, 235), 2)
    return img


def window(seed: int = 0) -> np.ndarray:
    """A canonical 1004x704 table window."""
    rng = np.random.default_rng(seed)
    win = np.full((d.WINDOW_H, d.WINDOW_W, 3), CANVAS_GREY, np.uint8)
    win[: d.CANVAS_TOP] = TITLE_GREY
    win[0] = win[d.CANVAS_TOP - 1] = 4
    win[d.LOGO_DY : d.LOGO_DY + d.LOGO_SIZE, d.LOGO_DX : d.LOGO_DX + d.LOGO_SIZE] = logo()
    win[d.CLOSE_DY : d.CLOSE_DY + d.CLOSE_SIZE, d.CLOSE_DX : d.CLOSE_DX + d.CLOSE_SIZE] = close()
    cv2.putText(win, "Ring Game (PLO5)", (45, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (230, 230, 230), 1)
    cv2.ellipse(win, (502, 370), (400, 200), 0, 0, 360, (60, 70, 50), 12)  # table rail
    for _ in range(6):  # seats
        x, y = int(rng.integers(100, 900)), int(rng.integers(100, 620))
        cv2.rectangle(win, (x, y), (x + 80, y + 40), (90, 90, 90), -1)
    return win


def place(frame: np.ndarray, win: np.ndarray, x: int, y: int, scale: float, chrome: float | None = None) -> None:
    """Draw a canonical window at (x, y). `scale` sizes the canvas; `chrome` the
    title bar (default: same as `scale`, the client's default window size). With
    a different `chrome`, the title bar is laid out for the resized width: logo
    at the left, controls at the right, and the table is fitted into the rest
    of the WINDOW_W:WINDOW_H window, as the client does."""
    chrome = scale if chrome is None else chrome
    w = round(d.WINDOW_W * scale)
    title_h = round(d.CANVAS_TOP * chrome)
    canvas_h = round(d.WINDOW_H * scale) - title_h  # window keeps its aspect; the canvas stretches
    units = round(w / chrome)  # title-bar width in canonical pixels
    bar = np.empty((d.CANVAS_TOP, units, 3), np.uint8)
    controls = d.WINDOW_W - 200  # right part of the canonical bar: icons and controls
    bar[:, :200] = win[: d.CANVAS_TOP, :200]
    bar[:, units - (d.WINDOW_W - controls) :] = win[: d.CANVAS_TOP, controls:]
    bar[:, 200 : units - (d.WINDOW_W - controls)] = win[: d.CANVAS_TOP, 200:201]
    interp = lambda f: cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC  # noqa: E731
    frame[y : y + title_h, x : x + w] = cv2.resize(bar, (w, title_h), interpolation=interp(chrome))
    # The table is fitted to the canvas at one scale and centred; the rest of
    # the canvas is background.
    fit = min(w / d.CANVAS_W, canvas_h / d.CANVAS_H)
    tw, th = round(d.CANVAS_W * fit), round(d.CANVAS_H * fit)
    frame[y + title_h : y + title_h + canvas_h, x : x + w] = CANVAS_GREY
    tx, ty = x + (w - tw) // 2, y + title_h + (canvas_h - th) // 2
    frame[ty : ty + th, tx : tx + tw] = cv2.resize(win[d.CANVAS_TOP :], (tw, th), interpolation=interp(fit))


def desktop(width: int = 2560, height: int = 1440) -> np.ndarray:
    frame = np.zeros((height, width, 3), np.uint8)
    frame[:] = (90, 60, 30)
    return frame
