"""Find ClubWPT Gold table windows in a frame and normalize them to canonical size.

Anchor: the client's logo at the left end of each window's title bar, then the
first close button to its right. The client draws its title bar at a fixed
size, and a resized window scales only the table canvas below it, so a table
has two scales: `chrome` (title bar, from the logo and close-button sizes) and
`scale` (canvas, from the window width between the two anchors). At the
client's default window size they are equal. Template matching runs on
greyscale. All geometry
below is in canonical pixels: the external 2560x1440 monitor captured 1:1,
where a tiled window is 1004x704.
"""

from dataclasses import dataclass

import cv2
import numpy as np

WINDOW_W = 1004
WINDOW_H = 704
LOGO_DX = 13  # logo's left edge, from the window's left edge
LOGO_DY = 7  # logo's top edge, from the window's top edge
LOGO_SIZE = 22
CLOSE_DX = 971  # close-button template's left edge, from the window's left edge
CLOSE_DY = 9
CLOSE_SIZE = 18
CANVAS_TOP = 37  # table canvas starts below the title bar
CANVAS_W = WINDOW_W
CANVAS_H = WINDOW_H - CANVAS_TOP

MIN_SCALE = 0.30
MAX_SCALE = 2.20  # title bar on a Retina display captured at native pixels: 1.88
SCALE_STEP = 1.04
MATCH_THRESHOLD = 0.80  # greyscale; real logos score >=0.90 even at scale 0.43
MIN_CONTRAST = 0.5  # matched patch's std / template's std; real >=0.93, flat felt noise <0.05
CLOSE_THRESHOLD = 0.75  # real close buttons >=0.93; text, icons, min/max <=0.56 (0.48-0.91 at scale 0.43)
MIN_TITLE_SPAN = 300  # logo to close button, chrome pixels; narrowest plausible window
CONTROLS_GAP = 190  # title-bar icons start 175-184 chrome px left of the close button (measured 1.0-2.0x); title text ends left of that
CLOSE_SEARCH = 0.15  # how far the logo-only scale may be off (seen: 7% at scale 0.43 in colour, 12% synthetic grey)

# Title-bar background: flat dark grey, unsaturated.
TITLE_GREY = (28.0, 60.0)
TITLE_MAX_STD = 9.0
TITLE_MAX_CHROMA = 16.0  # mean max(B,G,R) - min(B,G,R); HSV saturation is unstable this dark

# Set by chip amounts, the first reads to degrade (2026-12-18, 1.0x frames
# shrunk): all read down to 0.8x, 2% unread at 0.7x, 19% at 0.65x, most below.
# Cards read correctly to 0.4x; names misread single characters from 0.8x.
GATE_MIN_SCALE = 0.7


@dataclass(frozen=True)
class Table:
    x: int  # window's left edge in the frame
    y: int  # window's top edge (title bar) in the frame
    scale: float  # canvas scale: window width / WINDOW_W
    score: float  # logo match score
    chrome: float | None = None  # title-bar scale; None means equal to `scale`

    @property
    def c(self) -> float:
        return self.chrome if self.chrome is not None else self.scale

    @property
    def width(self) -> int:
        return round(WINDOW_W * self.scale)

    @property
    def title_height(self) -> int:
        return round(CANVAS_TOP * self.c)

    @property
    def height(self) -> int:
        # The client keeps the whole window at WINDOW_W:WINDOW_H. A title bar
        # larger than `scale` leaves a shorter canvas (laptop: 1004x650 in
        # canonical units); the table inside is fitted to it (see `normalize`).
        return round(WINDOW_H * self.scale)

    @property
    def canvas(self) -> tuple[int, int, int, int]:
        """Table canvas below the title bar, as (x, y, w, h) in frame pixels.
        Not always CANVAS_W:CANVAS_H; see `normalize`."""
        return self.x, self.y + self.title_height, self.width, self.height - self.title_height

    @property
    def title_bar(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.width, self.title_height

    @property
    def close_x(self) -> int:
        """Close button's left edge in the frame."""
        return self.x + self.width - round((WINDOW_W - CLOSE_DX) * self.c)

    def clipped(self, frame_shape: tuple[int, ...]) -> bool:
        """Whether part of the table canvas is outside the frame (window borders don't count)."""
        h, w = frame_shape[:2]
        x, y, cw, ch = self.canvas
        slack = round(3 * self.c)
        return x < -slack or y < -slack or x + cw > w + slack or y + ch > h + slack

    def passes_gate(self) -> bool:
        return self.scale >= GATE_MIN_SCALE


def _scales() -> list[float]:
    out, s = [], MIN_SCALE
    while s <= MAX_SCALE:
        out.append(s)
        s *= SCALE_STEP
    return out


def scales_near(scale: float, tolerance: float = 0.08) -> list[float]:
    """Logo search scales for re-detection once a window's title-bar scale is known."""
    return [s for s in _scales() if abs(s - scale) / scale <= tolerance] or [scale]


def _grey(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image


def _logo_candidates(frame: np.ndarray, logo: np.ndarray, scales: list[float]) -> list[tuple[float, int, int, float]]:
    """(score, x, y, scale) for local maxima of the logo match at each scale. Greyscale inputs."""
    found = []
    for s in scales:
        size = round(LOGO_SIZE * s)
        if size < 8:
            continue
        template = cv2.resize(logo, (size, size), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
        result = cv2.matchTemplate(frame, template, cv2.TM_CCOEFF_NORMED)
        peaks = (result >= MATCH_THRESHOLD) & (result == cv2.dilate(result, np.ones((5, 5), np.uint8)))
        # Normalized correlation scales contrast up, so compression noise on flat
        # felt can "match"; the real logo is a white card on dark grey.
        min_std = MIN_CONTRAST * float(template.std())
        for y, x in zip(*np.nonzero(peaks)):
            if float(frame[y : y + size, x : x + size].std()) >= min_std:
                found.append((float(result[y, x]), int(x), int(y), s))
    return found


def _suppress(candidates: list[tuple[float, int, int, float]]) -> list[tuple[float, int, int, float]]:
    kept: list[tuple[float, int, int, float]] = []
    for c in sorted(candidates, reverse=True):
        score, x, y, s = c
        if all(abs(x - kx) > LOGO_SIZE * max(s, ks) or abs(y - ky) > LOGO_SIZE * max(s, ks) for _, kx, ky, ks in kept):
            kept.append(c)
    return kept


def _is_title_bar(frame: np.ndarray, x: int, y: int, s: float) -> bool:
    """The strip left of and below the logo must be flat title-bar grey.

    `x` is the logo's left edge, `y` the window's top edge. Rejects the large
    ClubWPT logo printed on the felt, which matches the template at small
    window scales.
    """
    h, w = frame.shape[:2]
    regions = [
        # under the logo, above the canvas
        (y + round((LOGO_DY + LOGO_SIZE + 1) * s), y + round((CANVAS_TOP - 4) * s), x, x + round(200 * s)),
        # left of the logo
        (y + round((LOGO_DY + 3) * s), y + round((LOGO_DY + LOGO_SIZE - 3) * s), x - round((LOGO_DX - 3) * s), x - round(3 * s)),
    ]
    for y0, y1, x0, x1 in regions:
        y0, y1, x0, x1 = max(y0, 0), min(y1, h), max(x0, 0), min(x1, w)
        if y1 - y0 < 1 or x1 - x0 < 2:
            return False
        if not _is_title_grey(frame[y0:y1, x0:x1]):
            return False
    return True


def _is_title_grey(patch: np.ndarray) -> bool:
    if not patch.size:
        return False
    grey = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY).astype(np.float32)
    chroma = patch.max(axis=2).astype(np.float32) - patch.min(axis=2)
    return bool(
        TITLE_GREY[0] <= grey.mean() <= TITLE_GREY[1]
        and grey.std() <= TITLE_MAX_STD
        and chroma.mean() <= TITLE_MAX_CHROMA
    )


def _find_close(frame: np.ndarray, close: np.ndarray, lx: int, ly: int, s: float) -> tuple[int, float] | None:
    """The window's close button: the first one right of the logo along the title bar.

    Returns (close button's left x, title-bar scale), or None. `lx`, `ly` are the
    logo's matched position and `s` its matched scale, which may be off by up to
    CLOSE_SEARCH. The window width is unknown (windows can be resized), so the
    search runs to the frame's right edge; a neighbouring window's close button
    is further right. Greyscale inputs.
    """
    h, w = frame.shape[:2]
    hi_s = s * (1 + CLOSE_SEARCH)
    lo = lx + round(MIN_TITLE_SPAN * s * (1 - CLOSE_SEARCH))
    top = max(ly + round((CLOSE_DY - LOGO_DY) * s) - round(4 * hi_s), 0)
    bottom = min(ly + round((CLOSE_DY - LOGO_DY + CLOSE_SIZE + 4) * hi_s), h)
    if lo >= w or bottom <= top:
        return None
    band = frame[top:bottom, lo:]
    best = np.full(band.shape[1], -1.0, np.float32)  # best score per column, over sizes
    factor_at = np.ones(band.shape[1], np.float32)
    row_at = np.zeros(band.shape[1], np.int64)
    for factor in np.linspace(1 - CLOSE_SEARCH, 1 + CLOSE_SEARCH, 13):
        size = round(CLOSE_SIZE * s * factor)
        if size < 6 or band.shape[0] <= size or band.shape[1] <= size:
            continue
        template = cv2.resize(close, (size, size), interpolation=cv2.INTER_AREA if s * factor < 1 else cv2.INTER_CUBIC)
        result = cv2.matchTemplate(band, template, cv2.TM_CCOEFF_NORMED)
        column = result.max(axis=0)
        n = len(column)
        better = column > best[:n]
        best[:n][better], factor_at[:n][better] = column[better], factor
        row_at[:n][better] = result.argmax(axis=0)[better]
    # Leftmost button wins (a neighbour's is further right), but a peak on the
    # flat title bar (compression noise scores high under CCOEFF_NORMED) must
    # fail the same contrast floor as the logo, and the search moves on.
    close_std = float(close.std())
    step = round(CLOSE_SIZE * hi_s)
    start = 0
    while True:
        hits = np.nonzero(best[start:] >= CLOSE_THRESHOLD)[0]
        if not len(hits):
            return None
        first = start + int(hits[0])
        cx = first + int(np.argmax(best[first : first + step]))  # peak of this button
        size = round(CLOSE_SIZE * s * float(factor_at[cx]))
        patch = band[row_at[cx] : row_at[cx] + size, cx : cx + size]
        if patch.std() >= MIN_CONTRAST * close_std:
            return lo + cx, s * float(factor_at[cx])
        start = cx + step


def _best_size(frame: np.ndarray, template: np.ndarray, x: int, y: int, base: int, slack: int) -> tuple[int, float]:
    """(size, score) of the best match of `template` resized to each integer size
    within 12% of `base`, near (x, y). Greyscale inputs."""
    h, w = frame.shape[:2]
    best = (base, -1.0)
    for size in range(max(round(base * 0.88), 6), round(base * 1.12) + 1):
        x0, y0 = max(x - slack, 0), max(y - slack, 0)
        roi = frame[y0 : min(y + size + slack, h), x0 : min(x + size + slack, w)]
        if roi.shape[0] < size or roi.shape[1] < size:
            continue
        t = cv2.resize(template, (size, size), interpolation=cv2.INTER_AREA if size < template.shape[0] else cv2.INTER_CUBIC)
        score = float(cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED).max())
        if score > best[1]:
            best = (size, score)
    return best


def _title_scale(frame: np.ndarray, logo: np.ndarray, close: np.ndarray, lx: int, ly: int, cx: int, c: float) -> float:
    """Title-bar scale from the logo's and close button's best integer sizes.

    Coarse search steps leave `c` up to ~7% off; this brings it to ~1-2%,
    limited by whole-pixel template sizes. Greyscale inputs.
    """
    slack = max(round(3 * c), 3)
    logo_size, _ = _best_size(frame, logo, lx, ly, round(LOGO_SIZE * c), slack)
    close_size, _ = _best_size(frame, close, cx, ly + round((CLOSE_DY - LOGO_DY) * c), round(CLOSE_SIZE * c), slack)
    return (logo_size + close_size) / (LOGO_SIZE + CLOSE_SIZE)


def logo_score(frame: np.ndarray, logo: np.ndarray, table: Table, slack: int = 4) -> float:
    """How well the logo still matches where `table` says it is. Cheap: one small ROI."""
    s = table.c
    return _anchor_score(frame, logo, table.x + round(LOGO_DX * s), table.y + round(LOGO_DY * s), LOGO_SIZE, s, slack)


def close_score(frame: np.ndarray, close: np.ndarray, table: Table, slack: int = 4) -> float:
    """Same for the close button. Fails when the window is no longer this size."""
    s = table.c
    return _anchor_score(frame, close, table.close_x, table.y + round(CLOSE_DY * s), CLOSE_SIZE, s, slack)


def _anchor_score(frame: np.ndarray, anchor: np.ndarray, lx: int, ly: int, canonical: int, s: float, slack: int) -> float:
    size = max(round(canonical * s), 6)
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = max(lx - slack, 0), max(ly - slack, 0), min(lx + size + slack, w), min(ly + size + slack, h)
    if x1 - x0 < size or y1 - y0 < size:
        return 0.0
    template = cv2.resize(_grey(anchor), (size, size), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    result = cv2.matchTemplate(_grey(frame[y0:y1, x0:x1]), template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (mx, my) = cv2.minMaxLoc(result)
    patch = _grey(frame[y0 + my : y0 + my + size, x0 + mx : x0 + mx + size])
    if float(patch.std()) < MIN_CONTRAST * float(template.std()):  # flat felt/desktop noise
        return 0.0
    return float(score)


def find_tables(
    frame: np.ndarray, logo: np.ndarray, close: np.ndarray, scales: list[float] | None = None
) -> list[Table]:
    """All table windows in the frame, top-to-bottom then left-to-right.

    `scales` narrows the logo search (see `scales_near`); default is every scale.
    """
    grey, logo, close = _grey(frame), _grey(logo), _grey(close)
    tables: list[Table] = []
    candidates = _suppress(_logo_candidates(grey, logo, scales or _scales()))
    for score, lx, ly, s in candidates:
        # The close button confirms a real window: the large logo printed on the
        # felt has no close button beside it.
        found = _find_close(grey, close, lx, ly, s)
        if found is None:
            continue
        close_x, c = found
        # If this window's own close button wasn't matched (hovered, say), the
        # search runs on to the next window's. Its logo then sits inside this
        # title bar, which can't happen for a real window.
        if any(lx < ox < close_x and abs(oy - ly) <= CLOSE_SIZE * s for _, ox, oy, _ in candidates):
            continue
        c = _title_scale(grey, logo, close, lx, ly, close_x, c)
        x, y = lx - round(LOGO_DX * c), ly - round(LOGO_DY * c)
        if not _is_title_bar(frame, lx, y, c):
            continue
        width = close_x + round((WINDOW_W - CLOSE_DX) * c) - x
        # Windows may overlap (one maximized over the rest), so an overlap is no
        # reason to drop one; `covers` tells which is on top.
        tables.append(Table(x=x, y=y, scale=width / WINDOW_W, score=score, chrome=c))
    return sorted(tables, key=lambda t: (round(t.y / 50), t.x))


def covers(top: Table, under: Table, frame: np.ndarray) -> bool:
    """Whether `top` lies over part of `under`, both having been detected.

    A detected window's logo and close button are visible, so if either falls
    inside another window's rectangle, that other window is underneath. A wider
    window can also cross a narrower one with both ends outside it. Then either
    could be on top, so look for its title bar where they cross."""
    s = top.c
    y = top.y + (LOGO_DY + LOGO_SIZE / 2) * s
    if not under.y <= y < under.y + under.height:
        return False
    left, right = top.x + (LOGO_DX + LOGO_SIZE / 2) * s, top.close_x + CLOSE_SIZE / 2 * s
    if any(under.x <= ax < under.x + under.width for ax in (left, right)):
        return True
    if not (left < under.x and under.x + under.width <= right):
        return False
    # The strip under the title text is flat title-bar grey.
    y0, y1 = top.y + round((LOGO_DY + LOGO_SIZE + 1) * s), top.y + round((CANVAS_TOP - 4) * s)
    return _is_title_grey(frame[max(y0, 0) : max(y1, y0 + 1), max(under.x, 0) : under.x + under.width])


def in_title_bar(table: Table, other: Table) -> bool:
    """Whether `other`'s logo falls inside `table`'s title bar. That can't be:
    `table` was sized by the neighbour's close button, its own being covered."""
    x, y = other.x + (LOGO_DX + LOGO_SIZE / 2) * other.c, other.y + (LOGO_DY + LOGO_SIZE / 2) * other.c
    return table.x + 2 * LOGO_SIZE * table.c < x < table.close_x and table.y <= y < table.y + table.title_height


def normalize(frame: np.ndarray, table: Table) -> np.ndarray:
    """The table, scaled uniformly to CANVAS_W x CANVAS_H. Off-frame parts are black.

    When the canvas isn't CANVAS_W:CANVAS_H (a title bar larger than the canvas
    scale leaves it shorter), the client draws the table at one scale fitted to
    the canvas and centred; only the corner UI (menu, BLINDS, HANDS) sticks to
    the edges. So crop the centred CANVAS_W:CANVAS_H region rather than
    stretching: seats and cards then land on the seat map's coordinates.
    """
    x, y, w, h = table.canvas
    fit = min(w / CANVAS_W, h / CANVAS_H)
    cw, ch = round(CANVAS_W * fit), round(CANVAS_H * fit)
    x, y, w, h = x + (w - cw) // 2, y + (h - ch) // 2, cw, ch
    fh, fw = frame.shape[:2]
    padded = np.zeros((h, w, 3), dtype=frame.dtype)
    sx0, sy0, sx1, sy1 = max(x, 0), max(y, 0), min(x + w, fw), min(y + h, fh)
    if sx1 > sx0 and sy1 > sy0:
        padded[sy0 - y : sy1 - y, sx0 - x : sx1 - x] = frame[sy0:sy1, sx0:sx1]
    interp = cv2.INTER_AREA if fit > 1 else cv2.INTER_CUBIC  # shrinking vs enlarging
    return cv2.resize(padded, (CANVAS_W, CANVAS_H), interpolation=interp)
