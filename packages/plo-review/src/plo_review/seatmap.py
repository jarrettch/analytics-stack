"""Seat maps: where each element of a PLO5 table sits on the normalized canvas.

All coordinates are canonical canvas pixels (CANVAS_W x CANVAS_H, see detect.py).
A seat map stores only anchors measured from footage (`plo-review calibrate`):
each seat's avatar centre, which side of the avatar its name plate is on, and
where its bet chip and dealer button appear. Every per-seat region is derived
from the avatar with offsets that hold for every seat on both table sizes
(measured 2026-12-17 over 6-max and 8-max footage at 1.0x, 1.25x and 1.34x).

Board, pot and hero hole cards don't depend on the table size.

Seats are numbered clockwise from the bottom seat, which is the hero's when
seated: 0 = bottom, then bottom-left/left, ... around to the right.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib import resources

import cv2
import numpy as np

from .detect import CANVAS_H, CANVAS_W

Box = tuple[int, int, int, int]  # x, y, w, h

# -- shared by every table size -------------------------------------------------

CARD_W, CARD_H, CARD_PITCH = 58, 79, 59
BOARD_CARDS: tuple[Box, ...] = tuple((355 + CARD_PITCH * i, 252, CARD_W, CARD_H) for i in range(5))
# Rank in each card's top-left corner, sized on a "10" (the widest rank).
# The suit is the card's background colour (4-colour deck), read from the same box.
BOARD_RANKS: tuple[Box, ...] = tuple((x + 1, y + 1, 28, 36) for x, y, _, _ in BOARD_CARDS)
POT: Box = (430, 226, 145, 26)  # "POT: <chip> 6.12", centred; room for longer amounts
# Hero's five fanned hole cards: only a strip of each is visible, so the rank box
# ends where the next card covers it. Cards are tilted, so the boxes step in y.
HERO_RANKS: tuple[Box, ...] = (
    (437, 428, 31, 35),
    (463, 421, 27, 36),
    (489, 417, 27, 35),
    (513, 419, 28, 36),
    (536, 422, 28, 37),
)

# -- per seat, relative to the avatar centre ---------------------------------------

AVATAR_R = 32
TEXT_COLUMN = {"left": (-118, 90), "right": (30, 90)}  # (x offset, width) of the plate's text
NAME_ROWS = (-20, 14)  # (y offset, height)
STACK_ROWS = (4, 17)
ACTION_ROWS = (26, 21)  # FOLD / CHECK / BET / CALL / RAISE / ALL-IN label under the plate
BACKS_X = {"left": -114, "right": -1}  # five card backs above the plate
BACKS_Y, BACKS_W, BACKS_H = -68, 117, 40
BET_W, BET_HALF_H, BET_CHIP_HALF = 82, 11, 10  # chip plus amount; the amount is on the plate's side of the chip (up to 61 px)
BUTTON_HALF = 14


@dataclass(frozen=True)
class Seat:
    index: int
    avatar: tuple[int, int]
    plate: str  # "left" or "right" of the avatar
    bet_chip: tuple[int, int]
    button: tuple[int, int]

    def _text(self, rows: tuple[int, int]) -> Box:
        ax, ay = self.avatar
        dx, w = TEXT_COLUMN[self.plate]
        return ax + dx, ay + rows[0], w, rows[1]

    @property
    def name(self) -> Box:
        """Player name; covered by nothing, but read only when the seat is idle."""
        return self._text(NAME_ROWS)

    @property
    def stack(self) -> Box:
        return self._text(STACK_ROWS)

    @property
    def action(self) -> Box:
        return self._text(ACTION_ROWS)

    @property
    def avatar_box(self) -> Box:
        """Avatar, turn-timer ring and countdown: animated, so left out of stability checks."""
        ax, ay = self.avatar
        r = AVATAR_R + 2
        return ax - r, ay - r, 2 * r, 2 * r

    @property
    def card_backs(self) -> Box:
        """In-hand indicator: present while the player holds cards (check vs fold)."""
        ax, ay = self.avatar
        return ax + BACKS_X[self.plate], ay + BACKS_Y, BACKS_W, BACKS_H

    @property
    def shown_cards(self) -> Box:
        """Face-up cards at showdown, a little larger than the backs."""
        x, y, w, h = self.card_backs
        return x - 8, y - 10, w + 16, h + 14

    @property
    def bet(self) -> Box:
        bx, by = self.bet_chip
        x = bx - BET_CHIP_HALF if self.plate == "right" else bx + BET_CHIP_HALF - BET_W
        return x, by - BET_HALF_H, BET_W, 2 * BET_HALF_H

    @property
    def dealer_button(self) -> Box:
        bx, by = self.button
        return bx - BUTTON_HALF, by - BUTTON_HALF, 2 * BUTTON_HALF, 2 * BUTTON_HALF

    def regions(self) -> dict[str, Box]:
        return {
            "name": self.name,
            "stack": self.stack,
            "action": self.action,
            "avatar": self.avatar_box,
            "card_backs": self.card_backs,
            "shown_cards": self.shown_cards,
            "bet": self.bet,
            "dealer_button": self.dealer_button,
        }


@dataclass(frozen=True)
class SeatMap:
    name: str  # "6max", "8max"
    seats: tuple[Seat, ...]

    def regions(self) -> dict[str, Box]:
        """Every region, keyed e.g. "seat3.stack", "board2", "hero_rank0", "pot"."""
        out: dict[str, Box] = {"pot": POT}
        out |= {f"board{i}": box for i, box in enumerate(BOARD_RANKS)}
        out |= {f"hero_rank{i}": box for i, box in enumerate(HERO_RANKS)}
        for seat in self.seats:
            out |= {f"seat{seat.index}.{k}": box for k, box in seat.regions().items()}
        return out


def load(name: str) -> SeatMap:
    data = json.loads(resources.files("plo_review.seatmaps").joinpath(f"{name}.json").read_text())
    seats = tuple(
        Seat(i, tuple(s["avatar"]), s["plate"], tuple(s["bet_chip"]), tuple(s["button"]))
        for i, s in enumerate(data["seats"])
    )
    return SeatMap(name, seats)


def all_maps() -> tuple[SeatMap, ...]:
    return load("6max"), load("8max")


# -- table size ----------------------------------------------------------------------


def avatar_centres(canvas: np.ndarray) -> list[tuple[float, float]]:
    """Avatar circles on a normalized canvas (one per occupied seat)."""
    grey = cv2.medianBlur(cv2.cvtColor(canvas, cv2.COLOR_BGR2GRAY), 3)
    found = cv2.HoughCircles(
        grey, cv2.HOUGH_GRADIENT, dp=1, minDist=60, param1=80, param2=28,
        minRadius=AVATAR_R - 6, maxRadius=AVATAR_R + 4,
    )
    return [] if found is None else [(float(x), float(y)) for x, y, _ in found[0]]


def detect_map(canvas: np.ndarray, maps: tuple[SeatMap, ...] | None = None, tolerance: float = 6.0) -> SeatMap | None:
    """The seat map whose seats explain the avatars on this canvas, or None if unsure.

    Counts avatars at each map's seats, ignoring positions every map shares (the
    top and bottom seats), and keeps the map with the most. Empty seats only lower
    the count, so a short-handed table still resolves as long as one seat that
    differs between maps is occupied. An avatar at another map's seat counts
    against a map; circles at no map's seat are ignored.
    """
    maps = maps or all_maps()
    centres = avatar_centres(canvas)

    def near(p: tuple[float, float], q: tuple[int, int]) -> bool:
        return abs(p[0] - q[0]) <= tolerance and abs(p[1] - q[1]) <= tolerance

    shared = [s.avatar for s in maps[0].seats if all(any(near(s.avatar, t.avatar) for t in m.seats) for m in maps)]
    seats = [[s.avatar for s in m.seats if not any(near(s.avatar, q) for q in shared)] for m in maps]
    # Only circles at some map's own seat are evidence; stray circles elsewhere
    # (chips, pot, animations) would otherwise count against every map alike.
    distinct = [c for c in centres if any(near(c, q) for own in seats for q in own)]
    scores = []
    for own in seats:
        hits = sum(any(near(c, q) for q in own) for c in distinct)
        scores.append(hits - (len(distinct) - hits))
    best = max(range(len(maps)), key=lambda i: scores[i])
    if scores[best] <= 0 or (len(scores) > 1 and sorted(scores)[-2] == scores[best]):
        return None
    return maps[best]


def fits(canvas: np.ndarray, seat_map: SeatMap, tolerance: float = 6.0) -> bool:
    """Whether this canvas still shows a table with `seat_map`'s layout, as
    opposed to another window or popup over it, or a window since resized.

    Two avatars at its seats, or one when there's no other circle (a table with
    one player left)."""
    centres = avatar_centres(canvas)
    hits = sum(
        any(abs(x - s.avatar[0]) <= tolerance and abs(y - s.avatar[1]) <= tolerance for s in seat_map.seats)
        for x, y in centres
    )
    return hits >= 2 or (hits == 1 and len(centres) == 1)


# The HANDS panel (hand history) opens over the left third of the canvas, at the
# same place in both themes (2026-12-25 14-11-22 at 1575 s; 2026-12-14 23-49-01
# at 725 s). Strips just inside its left and right edges are flat and dark; on
# an open table the right strip crosses the rail and felt. Measured on 2026-12-25:
# brightness spread <= 1.5 with the panel, against >= 6 without, over 911 frames.
PANEL_STRIPS = ((12, 20), (322, 330))  # x ranges
PANEL_ROWS = (60, 620)
PANEL_FLAT = 3.0  # max std of a strip's brightness
PANEL_DARK = 70  # max channel median
PANEL_SAME = 15  # max channel difference between the two strips
# A hand replayed from the panel opens a window over the middle and dims the
# rest: the panel's left strip then reads flat and near black (spread 0.3,
# channels <= 31; 2026-12-14 23-49-01 at 365-380 s, the only match in 204 frames).
DIMMED_FLAT = 1.5
DIMMED_DARK = 37  # the panel itself: 44-45


PANEL_BOX = (8, 15, 325, 635)  # x, y, w, h: what the panel covers


def covered_seats(seat_map: SeatMap) -> frozenset[int]:
    """The seats the HANDS panel hides: every region of seats 1-2 (6-max) or 1-3
    (8-max). The board, pot and hero's cards stay clear of it."""
    px, py, pw, ph = PANEL_BOX
    out = set()
    for roi, (x, y, w, h) in seat_map.regions().items():
        if roi.startswith("seat") and x < px + pw and x + w > px and y < py + ph and y + h > py:
            out.add(int(roi[4 : roi.index(".")]))
    return frozenset(out)


def hands_panel(canvas: np.ndarray) -> str | None:
    """What of the HANDS panel is open: "panel" (the list, over the left seats;
    the table still fits its seat map, as enough avatars show), "replay" (a hand
    replaying from it, over everything) or None."""
    y0, y1 = PANEL_ROWS
    strips = [canvas[y0:y1, x0:x1].reshape(-1, 3).astype(np.float32) for x0, x1 in PANEL_STRIPS]
    medians = [np.median(s, axis=0) for s in strips]
    spread = [float(s.mean(axis=1).std()) for s in strips]
    if spread[0] <= DIMMED_FLAT and float(medians[0].max()) <= DIMMED_DARK:
        return "replay"
    if (
        all(v <= PANEL_FLAT for v in spread)
        and all(float(m.max()) <= PANEL_DARK for m in medians)
        and float(np.abs(medians[0] - medians[1]).max()) <= PANEL_SAME
    ):
        return "panel"
    return None


# -- drawing ----------------------------------------------------------------------

_COLOURS = {
    "name": (255, 200, 0),
    "stack": (0, 255, 0),
    "action": (0, 165, 255),
    "avatar": (128, 128, 128),
    "card_backs": (255, 0, 255),
    "shown_cards": (180, 0, 180),
    "bet": (0, 255, 255),
    "dealer_button": (255, 255, 255),
}


def draw(canvas: np.ndarray, seat_map: SeatMap) -> np.ndarray:
    """The canvas with every region outlined, for checking a map against footage."""
    out = canvas.copy()

    def rect(box: Box, colour: tuple[int, int, int]) -> None:
        x, y, w, h = box
        cv2.rectangle(out, (x, y), (x + w - 1, y + h - 1), colour, 1)

    rect(POT, (0, 255, 255))
    for box in BOARD_CARDS:
        rect(box, (90, 90, 90))
    for box in BOARD_RANKS + HERO_RANKS:
        rect(box, (0, 0, 255))
    for seat in seat_map.seats:
        for kind, box in seat.regions().items():
            if kind != "shown_cards":
                rect(box, _COLOURS[kind])
        ax, ay = seat.avatar
        cv2.putText(out, str(seat.index), (ax - 5, ay + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 2)
    cv2.putText(out, seat_map.name, (10, CANVAS_H - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
    assert out.shape[:2] == (CANVAS_H, CANVAS_W)
    return out
