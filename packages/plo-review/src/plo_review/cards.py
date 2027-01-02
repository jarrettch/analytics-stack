"""Read board and hero cards off a normalized canvas.

A card is a rank plus a suit. The rank is matched against 13 greyscale
templates of the rank glyph in the card's top-left corner (averaged from
footage; kept outside the repo in `<assets>/ranks/<rank>.png`). The deck is
4-colour, so the suit is the card's background colour: grey spades, green
clubs, blue diamonds, red hearts.

TM_CCOEFF_NORMED subtracts the mean and divides by the spread, so a dimmed
card (hero after folding, losing board cards at showdown) scores like a lit
one. Hue survives the dimming, so suits do too.

The hero's cards are fanned: each is tilted by a fixed angle (HERO_ANGLES,
measured on footage), so they're matched with templates rotated to that angle.
Cards shown at a showdown are a smaller fan above the player's plate (SHOWN_SLOTS).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from . import assets
from .seatmap import BOARD_RANKS, HERO_RANKS, Box

RANKS = "23456789TJQKA"
SUITS = "cdhs"

# Degrees, counter-clockwise, of each hero card left to right (best match over
# 1-degree sweeps, 2026-12-18; scores 0.92-0.96 against 0.62-0.95 upright).
HERO_ANGLES = (14, 6, 0, -5, -10)
# How far a glyph may sit from its rank box. Board: the 0.896x recording lands
# 1-3 px off and the glyph starts ~4 px into the box. Hero: also the fan's
# per-card offsets and the drop when the hand is folded.
BOARD_SEARCH = (8, 6)
HERO_SEARCH = (10, 12)
MIN_SCORE = 0.75  # below this, no card (felt, logo, card back, mid-flip)...
# ...unless it beats every other rank by far: a hero 10 whose "0" the next card
# (another 10) covers scores 0.743 with a 0.20 lead, while no empty hero slot in
# 1,422 (2026-12-25 14-11-22, 2026-12-14 23-49-01) scored over 0.70 or led by over 0.09.
LOW_SCORE = 0.70
WIDE_MARGIN = 0.15
# Matched patch's contrast over the template's: lit >= 0.72, dimmed >= 0.23,
# flat empty slots <= 0.01 (2026-12-18).
MIN_CONTRAST = 0.15
MIN_MARGIN = 0.08  # best minus runner-up rank score; below it the read is unsure
# Cards shown at a showdown, left to right: x offset into the seat's
# `shown_cards` box, then the (template scale, tilt) to try, best match kept.
# Measured on 61 hands shown in 2026-12-25 14-11-22. The first card leans most
# and varies most (winning cards are raised and turned a little).
SHOWN_SLOTS = (
    (0, ((0.7, 12), (0.75, 12), (0.75, 16), (0.7, 8))),
    (21, ((0.8, 4),)),
    (42, ((0.8, 0),)),
    (63, ((0.8, -4),)),
    (84, ((0.8, -8),)),
)
SHOWN_SEARCH = (-6, -12, 34, 50)  # x, y, w, h of each slot's window, from its offset
DIM_GLYPH_V = 120  # median glyph brightness (HSV V): dimmed 75-90, lit >=150 (2026-12-18)


@dataclass(frozen=True)
class CardRead:
    rank: str
    suit: str | None  # None when the background colour fits no suit
    score: float
    runner_up: str
    runner_up_score: float
    dimmed: bool

    @property
    def card(self) -> str | None:
        return self.rank + self.suit if self.suit else None

    @property
    def margin(self) -> float:
        return self.score - self.runner_up_score

    @property
    def confident(self) -> bool:
        return self.suit is not None and self.margin >= MIN_MARGIN


class RankTemplates:
    """The 13 rank glyphs, upright and at any angle asked for (rotated once, kept)."""

    def __init__(self, upright: dict[str, np.ndarray]):
        self._by_angle = {(0.0, 1.0): upright}

    def at(self, angle: float, scale: float = 1.0) -> dict[str, np.ndarray]:
        key = (float(angle), float(scale))
        if key not in self._by_angle:
            upright = self._by_angle[0.0, 1.0]
            if scale != 1.0:
                upright = {r: cv2.resize(t, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) for r, t in upright.items()}
            self._by_angle[key] = {rank: rotate(t, angle) for rank, t in upright.items()}
        return self._by_angle[key]


def load_templates() -> RankTemplates:
    templates = {}
    for rank in RANKS:
        path = assets.assets_dir() / "ranks" / f"{rank}.png"
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if image is None:
            raise FileNotFoundError(f"missing rank template {path}; templates are kept outside the repo")
        templates[rank] = image
    return RankTemplates(templates)


def rotate(template: np.ndarray, angle: float) -> np.ndarray:
    """The template rotated counter-clockwise, enlarged to fit, edges extended."""
    h, w = template.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos) + 1, int(h * cos + w * sin) + 1
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    return cv2.warpAffine(template, m, (nw, nh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def suit_of(hue: float, saturation: float) -> str | None:
    """Suit from the card background's median hue (OpenCV 0-180) and saturation."""
    if saturation < 60:
        return "s"
    if hue < 15 or hue >= 155:
        return "h"
    if 35 <= hue < 90:
        return "c"
    if 90 <= hue < 140:
        return "d"
    return None


def background_suit(hsv: np.ndarray) -> str | None:
    """Suit from background pixels (N x 3, OpenCV HSV), by median hue and saturation."""
    sat = float(np.median(hsv[:, 1]))
    if sat < 60:
        return suit_of(0.0, sat)
    # Red sits at both ends of the 0-180 hue circle, so a plain median of
    # pixels at 2 and 178 lands near 90 (blue). Count reds first.
    reds = (hsv[:, 0] < 15) | (hsv[:, 0] >= 155)
    hue = 0.0 if reds.mean() > 0.5 else float(np.median(hsv[~reds, 0]))
    return suit_of(hue, sat)


def read_card(
    canvas: np.ndarray,
    box: Box,
    templates: RankTemplates,
    angle: float = 0,
    search: tuple[int, int] = BOARD_SEARCH,
) -> CardRead | None:
    """The card whose rank sits in or near `box`, or None if no card is there."""
    x, y, w, h = box
    sx, sy = search
    return _read_window(canvas, (x - sx, y - sy, x + w + sx, y + h + sy), templates.at(angle), (x, x + w))


def read_shown(canvas: np.ndarray, box: Box, templates: RankTemplates) -> list[CardRead | None]:
    """The five cards a player shows at a showdown, in a seat's `shown_cards` box."""
    x, y, _, _ = box
    wx, wy, ww, wh = SHOWN_SEARCH
    out = []
    for dx, variants in SHOWN_SLOTS:
        window = (x + dx + wx, y + wy, x + dx + wx + ww, y + wy + wh)
        reads = [
            r for scale, angle in variants if (r := _read_window(canvas, window, templates.at(angle, scale), inside_ink=True))
        ]
        out.append(max(reads, key=lambda r: r.score, default=None))
    return out


def _read_window(
    canvas: np.ndarray,
    window: Box,
    glyphs: dict[str, np.ndarray],
    columns: tuple[int, int] | None = None,
    inside_ink: bool = False,
) -> CardRead | None:
    """The best rank glyph in a window (x0, y0, x1, y1), with its suit. `columns`:
    the glyph's centre must fall between them. `inside_ink`: take the suit only
    from columns the glyph spans, as on a narrow strip of a shown card the box
    around a wide glyph reaches the card before it (a dimmed 10s beside Jd read
    as a diamond, 2026-12-12 18-06-26 at 315 s)."""
    fh, fw = canvas.shape[:2]
    x0, y0, x1, y1 = max(window[0], 0), max(window[1], 0), min(window[2], fw), min(window[3], fh)
    grey = cv2.cvtColor(canvas[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    scored = []
    for rank, t in glyphs.items():
        th, tw = t.shape
        if th > grey.shape[0] or tw > grey.shape[1]:
            continue
        result = cv2.matchTemplate(grey, t, cv2.TM_CCOEFF_NORMED)
        # Only positions whose glyph centre is inside the box's own columns (real
        # hero glyphs centre 12-21 px in), so an empty slot can't take its
        # neighbour's rank. At HERO_SEARCH a neighbour's whole glyph doesn't fit
        # in the window anyway; this keeps it so if the slack ever grows.
        if columns:
            centres = x0 + np.arange(result.shape[1]) + tw / 2
            result[:, (centres < columns[0]) | (centres >= columns[1])] = -1.0
        _, score, _, loc = cv2.minMaxLoc(result)
        scored.append((score, rank, loc))
    scored.sort(reverse=True)
    if not scored or scored[0][0] < LOW_SCORE:
        return None
    score, rank, (lx, ly) = scored[0]
    t = glyphs[rank]
    th, tw = t.shape
    # TM_CCOEFF_NORMED divides out contrast, so flat felt noise can score high.
    patch = grey[ly : ly + th, lx : lx + tw]
    if float(patch.std()) < MIN_CONTRAST * float(t.std()):
        return None
    # The "0" of a 10 looks like an 8, so 8 runs a 10 close (margin down to
    # 0.02) without being a rival: on 506 real 8s the 10 template scored at
    # least 0.25 lower, so a 10 that wins is a 10.
    rivals = [(sc, r) for sc, r, _ in scored[1:] if not (rank == "T" and r == "8")]
    runner_score, runner_up = rivals[0] if rivals else (0.0, "")
    if score < MIN_SCORE and score - runner_score < WIDE_MARGIN:
        return None
    hsv = cv2.cvtColor(canvas[y0 + ly : y0 + ly + th, x0 + lx : x0 + lx + tw], cv2.COLOR_BGR2HSV).reshape(-1, 3)
    glyph = (t > (int(t.min()) + int(t.max())) // 2).ravel()
    # Only pixels inside the matched glyph's box: on the fanned hero cards that
    # stays on this card's uncovered strip, so the next card's colour doesn't count.
    if inside_ink:
        ink = np.flatnonzero((t > (int(t.min()) + int(t.max())) // 2).any(axis=0))
        inside = np.zeros(t.shape, bool)
        inside[:, ink[0] : ink[-1] + 1] = True
        background = hsv[~glyph & inside.ravel()]
    else:
        background = hsv[~glyph]
    glyph_v = float(np.median(hsv[glyph, 2]))
    return CardRead(
        rank=rank,
        suit=background_suit(background),
        score=float(score),
        runner_up=runner_up,
        runner_up_score=float(runner_score),
        dimmed=glyph_v < DIM_GLYPH_V,
    )


def read_board(canvas: np.ndarray, templates: RankTemplates) -> list[CardRead | None]:
    return [read_card(canvas, box, templates) for box in BOARD_RANKS]


def read_hero(canvas: np.ndarray, templates: RankTemplates) -> list[CardRead | None]:
    return [
        read_card(canvas, box, templates, angle, HERO_SEARCH)
        for box, angle in zip(HERO_RANKS, HERO_ANGLES, strict=True)
    ]


# -- across frames and slots ---------------------------------------------------------


@dataclass(frozen=True)
class Vote:
    card: str | None  # None: most frames showed no card
    agreement: float  # share of frames that read `card`
    frames: int

    @property
    def confident(self) -> bool:
        return self.agreement >= 0.8


def vote(reads: Iterable[CardRead | None]) -> Vote:
    """One slot over a stretch of stable frames: the most common reading.

    Unsure single reads (low margin, unknown suit) vote for nothing in
    particular, so they lower agreement without pulling it anywhere.
    """
    reads = list(reads)
    if not reads:
        return Vote(None, 0.0, 0)
    counts = Counter(r.card if r else None for r in reads if r is None or r.confident)
    if not counts:
        return Vote(None, 0.0, len(reads))
    card, n = counts.most_common(1)[0]
    return Vote(card, n / len(reads), len(reads))


def duplicates(cards: Sequence[str | None]) -> set[int]:
    """Indices of slots that read a card some other slot also read.

    One deck per hand: the board plus every known hand holds each card at most
    once, so a repeat means at least one of the slots is misread.
    """
    seen = Counter(c for c in cards if c)
    return {i for i, c in enumerate(cards) if c and seen[c] > 1}
