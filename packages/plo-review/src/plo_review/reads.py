"""Frame-reads cache: every region's value over time, read once per change.

Reading is the slow part (Vision calls, card matching); the state machine and
the review queue are iterated far more often than the video is decoded. So the
recording is decoded once, and each table region's reads are written to a
JSON-lines file outside the repo. Later stages run from that file.

Per region, per table, frame by frame:
- A region whose pixels change (see _differs, _tinted) is marked unsettled.
- Once it has been still for SETTLE frames it's read on VOTES consecutive
  still frames and the most common reading is stored, with its agreement. So
  nothing is read mid-animation, and one bad read is outvoted.
- A region that never changes is never re-read, and a re-read that gives the
  same value as before writes nothing, unless the earlier read was shaky
  (agreement below CLEAN) and this one isn't: then the row is written again
  with the better agreement. Same value twice in a row = upgrade, not a change.

Each stored row is one region's settled value:
  {"t": 412.4, "since": 411.9, "track": 3, "roi": "seat2.stack", "value": "12.86",
   "agreement": 1.0, "reads": 3}
`since` is when the change started, `t` when the vote finished. Table rows mark
tracks opening, being identified, getting a seat map and closing, and stretches
when a table can't be read ("hidden", then "visible"): another window or a popup
over it, or its title being re-checked. Nothing is read while hidden, so the last
values stand, and a hand that spans a hidden stretch may have missed actions.
The HANDS panel covers only the left seats: {"event": "covered", "seats": [1, 2, 3]}
until {"event": "uncovered"}, and those seats aren't read meanwhile. The first row
describes the recording: {"event": "meta", "video": ..., "fps": ..., "duration": ...}.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import assets, cards, numbers, seatmap, text
from .detect import normalize
from .seatmap import Box, SeatMap
from .tracker import Track, Tracker
from .video import Video

PIXEL_STEP = 40  # grey levels; codec noise stays under this
MIN_PIXELS = 3  # pixels moving by more than PIXEL_STEP that make a change
TINT_SHIFT = 8.0  # shift of a region's mean colour (any channel); codec noise stays under 5
STILL_MEAN = 1.0  # mean |grey difference| a still region stays under (noise ~0.2)
SETTLE = 2  # still frames before reading
VOTES = 3  # reads per settled change
CLEAN = 2 / 3  # agreement from which a read counts as clean
# Card-back fan match. Over 14,410 seat views, seats without backs (or with cards
# still being dealt) score under 0.3 and settled fans 0.37-1.0. The 0.6 used at
# first reported the ~170 fans between 0.4 and 0.6 as folded.
BACKS_SCORE = 0.35
BUTTON_SCORE = 0.8  # real buttons score >= 0.9; 3 of those views fall between 0.5 and 0.9
# Contrast of the matched patch relative to the template's. Normalized
# correlation ignores contrast, so faint noise could match; real fans and
# buttons have at least 0.39.
MIN_CONTRAST = 0.25

Reader = Callable[[np.ndarray], str | None]  # canvas -> value


def cache_dir() -> Path:
    return assets.assets_dir().parent / "cache"


def _template_present(template: np.ndarray, box: Box, threshold: float) -> Reader:
    def read(canvas: np.ndarray) -> str | None:
        x, y, w, h = box
        pad = 4
        region = canvas[max(y - pad, 0) : y + h + pad, max(x - pad, 0) : x + w + pad]
        if region.shape[0] < template.shape[0] or region.shape[1] < template.shape[1]:
            return None
        _, score, _, (mx, my) = cv2.minMaxLoc(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED))
        patch = region[my : my + template.shape[0], mx : mx + template.shape[1]]
        return "yes" if score >= threshold and patch.std() >= MIN_CONTRAST * template.std() else "no"

    return read


def _card(read: Callable[[np.ndarray], cards.CardRead | None]) -> Reader:
    def value(canvas: np.ndarray) -> str | None:
        r = read(canvas)
        if r is None:
            return "none"
        if not r.confident:
            return None
        return r.card + ("~" if r.dimmed else "")  # "~": drawn dimmed (folded / losing)

    return value


def _amount(box: Box, kind: str, side: str, ocr: numbers.Ocr) -> Reader:
    def value(canvas: np.ndarray) -> str | None:
        r = numbers.read_amount(canvas, box, kind, side, ocr)
        if r is None:
            return "none"
        if not r.confident:
            return None
        return r.text + ("~" if r.dimmed else "")

    return value


SHOWN_MIN = 3  # cards read before a showdown hand counts as shown (backs read none)


def _shown(read: Callable[[np.ndarray], list[cards.CardRead | None]]) -> Reader:
    """A hand shown at a showdown as "As Kd Qc 3h ??" ("??" unread), or "none"."""

    def value(canvas: np.ndarray) -> str | None:
        got = [r.card if r and r.confident else None for r in read(canvas)]
        if sum(c is not None for c in got) < SHOWN_MIN:
            return "none"
        return " ".join(c or "??" for c in got)

    return value


def regions(seat_map: SeatMap, templates: dict, ocr: numbers.Ocr) -> dict[str, tuple[Box, Reader]]:
    """Every region the state machine needs: (box watched for changes, reader).

    Readers return a string, "none" when the thing isn't shown, or None when
    the read is unsure (unsure reads lower agreement but don't vote)."""
    ranks: cards.RankTemplates = templates["ranks"]
    out: dict[str, tuple[Box, Reader]] = {"pot": (seatmap.POT, _amount(seatmap.POT, "pot", "right", ocr))}
    for i, box in enumerate(seatmap.BOARD_RANKS):
        out[f"board{i}"] = (seatmap.BOARD_CARDS[i], _card(lambda c, b=box: cards.read_card(c, b, ranks)))
    for i, (box, angle) in enumerate(zip(seatmap.HERO_RANKS, cards.HERO_ANGLES, strict=True)):
        out[f"hero{i}"] = (
            box,
            _card(lambda c, b=box, a=angle: cards.read_card(c, b, ranks, a, cards.HERO_SEARCH)),
        )
    for seat in seat_map.seats:
        p = f"seat{seat.index}."
        out[p + "stack"] = (seat.stack, _amount(seat.stack, "stack", "right", ocr))
        out[p + "bet"] = (seat.bet, _amount(seat.bet, "bet", seat.plate, ocr))
        out[p + "name"] = (seat.name, lambda c, b=seat.name: text.read_name(c, b, ocr) or "none")
        out[p + "action"] = (seat.action, lambda c, b=seat.action: text.read_action(c, b, ocr) or "none")
        out[p + "backs"] = (seat.card_backs, _template_present(templates["backs"], seat.card_backs, BACKS_SCORE))
        out[p + "button"] = (seat.dealer_button, _template_present(templates["button"], seat.dealer_button, BUTTON_SCORE))
        if seat.index:
            out[p + "shown"] = (seat.shown_cards, _shown(lambda c, b=seat.shown_cards: cards.read_shown(c, b, ranks)))
    return out


def _differs(a: np.ndarray, b: np.ndarray) -> bool:
    """A real change, not codec noise: OBS keyframes (every 2 s) shift a static
    region's mean by up to ~2.4 grey levels but move no pixel by more than ~40,
    while a glyph or card changing moves hundreds of pixels by far more."""
    return int((np.abs(a - b) > PIXEL_STEP).sum()) >= MIN_PIXELS


def _tinted(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    """The region changed colour. The "YOU WIN" wash turned a dimmed 9h blue
    (read as 9d) and back without moving any pixel's grey level by PIXEL_STEP,
    so on grey alone the wrong suit was never re-read."""
    return any(abs(x - y) > TINT_SHIFT for x, y in zip(a, b, strict=True))


@dataclass
class _Watch:
    """One region's change-and-vote state."""

    last: np.ndarray | None = None  # previous frame's crop
    ref: np.ndarray | None = None  # crop when the current value was read
    ref_colour: tuple[float, ...] = ()  # its mean colour
    still: int = 0  # consecutive frames without movement
    votes: list[str | None] = field(default_factory=list)
    reading: bool = True  # False once the current picture has been read
    since: float | None = None  # when the picture being read started to change
    value: object = object()  # last value written (a sentinel until the first)
    clean: bool = False  # it was written with agreement >= CLEAN

    def step(
        self, ts: float, grey: np.ndarray, colour: tuple[float, ...], read: Callable[[], str | None]
    ) -> dict | None:
        # Moving: any change from the last frame, even a faint one (a fade's
        # steps, or a keyframe, which only restarts a vote). Whether to re-read
        # is decided by _differs against the reference.
        moving = self.last is not None and (
            _differs(grey, self.last) or float(np.abs(grey - self.last).mean()) > STILL_MEAN
        )
        self.last = grey
        if self.since is None:
            self.since = ts
        if moving:
            self.still, self.votes = 0, []
        else:
            self.still += 1
        if not self.reading:
            if self.still < SETTLE:
                return None
            if not (_differs(grey, self.ref) or _tinted(colour, self.ref_colour)):  # settled back where it was read
                self.since = None
                return None
            # Settled somewhere new; compared with the reference rather than
            # the previous frame, so a slow fade counts too.
            self.reading = True
        if self.still < SETTLE:
            return None
        self.votes.append(read())
        if len(self.votes) < VOTES:
            return None
        counts = Counter(v for v in self.votes if v is not None)
        value, n = counts.most_common(1)[0] if counts else (None, 0)
        row = {"since": round(self.since, 3), "value": value, "agreement": round(n / len(self.votes), 2), "reads": len(self.votes)}
        self.reading, self.ref, self.ref_colour, self.votes, self.since = False, grey, colour, [], None
        clean = n >= CLEAN * row["reads"]
        # Changed pixels, same reading (an animation passing over): nothing to
        # write, unless it confirms a value first read through glare.
        if value == self.value and (self.clean or not clean):
            return None
        self.value, self.clean = value, clean
        return row


    def resume(self) -> None:
        """The table is visible again after being hidden: a vote half taken before
        can't be finished with frames from after."""
        self.last, self.still, self.votes, self.since = None, 0, [], None


@dataclass
class _Table:
    track: Track
    seat_map: SeatMap | None = None
    map_votes: Counter = field(default_factory=Counter)
    regions: dict[str, tuple[Box, Reader]] = field(default_factory=dict)
    watches: dict[str, _Watch] = field(default_factory=dict)
    hidden_since: float | None = None
    hidden_told: bool = False  # the "hidden" row has been written
    covered: frozenset[int] = frozenset()  # seats under the HANDS panel


HIDDEN_AFTER = 0.5  # s a table must be unreadable before a "hidden" row is written
MAP_VOTES = 5  # frames agreeing on a seat map before it's fixed for the track


def build(
    video_path: str | Path,
    every: int = 1,
    start: float = 0.0,
    end: float | None = None,
    ocr: numbers.Ocr = numbers.vision_ocr,
) -> Iterator[dict]:
    """Rows of the frame-reads cache for one recording, in time order.

    `every`: decode every n-th frame (1 at 15 fps; 2 for a 30 fps recording)."""
    from .title import read_title

    templates = {
        "ranks": cards.load_templates(),
        "backs": assets.load_image("backs.png"),
        "button": assets.load_image("button.png"),
    }
    maps = seatmap.all_maps()
    tracker = Tracker(assets.load_image("logo.png"), assets.load_image("close.png"), read_title)
    tables: dict[int, _Table] = {}
    last = 0.0
    with Video(video_path) as video:
        yield {
            "event": "meta",
            "video": video.path.name,
            "fps": round(video.info.fps, 3),
            "duration": round(video.info.duration, 3),
            "every": every,
            "start": start,
            "end": end,
        }
        for ts, frame in video.frames(start=start, step=every):
            if end is not None and ts > end:
                break
            last = ts
            for event in tracker.update(ts, frame):
                yield _event_row(event)
            for track in tracker.open_tracks:
                if track.lobby or not track.table.passes_gate() or (track.title and not track.title.is_plo5):
                    continue
                table = tables.setdefault(track.track_id, _Table(track))
                canvas = normalize(frame, track.table)
                shown, panel = tracker.readable(track), None
                if shown and table.seat_map is not None:
                    shown = seatmap.fits(canvas, table.seat_map)
                    panel = seatmap.hands_panel(canvas) if shown else None
                    if panel == "replay":
                        shown = False  # the table is fine, just covered: no re-detection
                    elif shown and table.hidden_since is not None:
                        tracker.trust(track)
                    elif not shown:
                        tracker.doubt(ts, track)
                if not shown:
                    if table.hidden_since is None:
                        table.hidden_since = ts
                    if not table.hidden_told and ts - table.hidden_since >= HIDDEN_AFTER:
                        table.hidden_told = True
                        yield {"t": round(table.hidden_since, 3), "track": track.track_id, "event": "hidden"}
                    continue
                if table.hidden_told:
                    yield {"t": round(ts, 3), "track": track.track_id, "event": "visible"}
                if table.hidden_since is not None:
                    for watch in table.watches.values():
                        watch.resume()
                table.hidden_since, table.hidden_told = None, False
                if table.seat_map is None:
                    found = seatmap.detect_map(canvas, maps)
                    if found:
                        table.map_votes[found.name] += 1
                        if table.map_votes[found.name] >= MAP_VOTES:
                            table.seat_map = seatmap.load(found.name)
                            table.regions = regions(table.seat_map, templates, ocr)
                            yield {"t": round(ts, 3), "track": track.track_id, "event": "seat map", "map": found.name}
                    continue
                covered = seatmap.covered_seats(table.seat_map) if panel == "panel" else frozenset()
                if covered != table.covered:
                    if covered:
                        yield {"t": round(ts, 3), "track": track.track_id, "event": "covered", "seats": sorted(covered)}
                    else:
                        yield {"t": round(ts, 3), "track": track.track_id, "event": "uncovered"}
                        for roi, watch in table.watches.items():
                            if roi.startswith("seat") and int(roi[4 : roi.index(".")]) in table.covered:
                                watch.resume()
                    table.covered = covered
                grey = cv2.cvtColor(canvas, cv2.COLOR_BGR2GRAY).astype(np.float32)
                for roi, (box, reader) in table.regions.items():
                    if roi.startswith("seat") and int(roi[4 : roi.index(".")]) in covered:
                        continue
                    x, y, w, h = box
                    watch = table.watches.setdefault(roi, _Watch())
                    colour = cv2.mean(canvas[y : y + h, x : x + w])[:3]
                    row = watch.step(ts, grey[y : y + h, x : x + w], colour, lambda r=reader, c=canvas: r(c))
                    if row:
                        yield {"t": round(ts, 3), "track": track.track_id, "roi": roi, **row}
        for event in tracker.finish(last):
            yield _event_row(event)


def _event_row(event) -> dict:
    row = {"t": round(event.ts, 3), "track": event.track.track_id, "event": event.kind}
    if event.track.title:
        row["table"] = event.track.title.name
        row["game"] = event.track.title.game
        row["blinds"] = list(event.track.title.blinds)
        if event.track.title.ante:
            row["ante"] = event.track.title.ante
    return row


def write(rows: Iterator[dict], path: Path) -> int:
    """Written beside the old cache and swapped in at the end, so a run that's
    stopped part way leaves the old one whole."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    n = 0
    with part.open("w") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
            n += 1
    part.replace(path)
    return n


def load(path: Path) -> list[dict]:
    with path.open() as f:
        return [json.loads(line) for line in f]
