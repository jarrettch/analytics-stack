"""Review queue: the reads hand building had to drop, answered by eye.

A cached read is dropped when no value was read (`value` None) or when its
votes disagreed (agreement under hands.MIN_AGREEMENT). Most are harmless, a
chip still sliding between hands, but one inside a hand that doesn't
reconcile may be the reason it doesn't. `items` lists those: each dropped
read, other than names (matched loosely anyway), that falls inside a flagged
hand on the same table, plus every read already answered.

`crop` cuts the region out of the recording twice, side by side: when its
change started (`since`) and when the vote finished (`t`), enlarged with some
surroundings and the region outlined. A value mid-animation may show in only
one of them. The cache doesn't keep where a
table was on screen, so the table is found again in that frame by its title.

Answers live in `corrections/<recording>.reads.json`:
    {"reads": {"4/seat2.bet@412.400": {"value": "0.36"}, ...}}
keyed by track, region and the row's time. A value replaces the read, as if
every vote had agreed; `null` means "can't tell", and the read stays dropped.
`plo-review hands` applies them to the cache rows before building hands
(`apply`); the cache file itself is never edited, so answers survive a
rebuild, and after a re-read of the recording the answers that no longer
match a row are reported and kept.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import hands as hands_mod

PAD = (48, 20)  # canvas pixels of surroundings either side, then above and below
ZOOM = 3
SEAT_FIELDS = {"backs": "card_backs", "button": "dealer_button", "shown": "shown_cards"}


def key(row: dict) -> str:
    return f"{row['track']}/{row['roi']}@{row['t']:.3f}"


def path_for(review_dir: Path, recording: str) -> Path:
    return review_dir / "corrections" / f"{recording}.reads.json"


def load(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    return json.loads(path.read_text()).get("reads", {})


def dropped(row: dict) -> bool:
    return row.get("value") is None or row.get("agreement", 1.0) < hands_mod.MIN_AGREEMENT


def apply(rows: list[dict], answers: dict[str, dict]) -> tuple[list[dict], list[str]]:
    """The rows with answered reads replaced; and the answers matching no row."""
    if not answers:
        return rows, []
    seen: set[str] = set()
    out = []
    for r in rows:
        if "roi" in r and (k := key(r)) in answers:
            seen.add(k)
            value = answers[k].get("value")
            if value is not None:
                r = {**r, "value": value, "agreement": 1.0, "answered": True}
        out.append(r)
    return out, [k for k in answers if k not in seen]


@dataclass
class Item:
    key: str
    track: int
    roi: str
    t: float
    since: float
    table: str
    read: str | None  # what was read, if anything
    agreement: float
    hand: str | None  # the flagged hand it falls in ("TABLE@START")
    problems: list[str]


def _tables(rows: list[dict]) -> dict[int, str]:
    return {r["track"]: r["table"] for r in rows if r.get("table")}


def items(rows: list[dict], hand_rows: list[dict], answers: dict[str, dict]) -> list[Item]:
    tables = _tables(rows)
    flagged = [h for h in hand_rows if h["flags"]["problems"] or h.get("review", {}).get("cleared")]
    out = []
    for r in rows:
        if "roi" not in r or r["roi"].endswith(".name"):
            continue
        k = key(r)
        if not (dropped(r) or k in answers):
            continue
        table = tables.get(r["track"])
        # An answered read keeps its hand after the hand reconciles.
        among = [*flagged, *hand_rows] if k in answers else flagged
        hand = next(
            (h for h in among if h["table_name"] == table and h["start_ts"] - 1 <= r["t"] <= h["end_ts"] + 1),
            None,
        )
        if hand is None and k not in answers:
            continue
        out.append(
            Item(
                k, r["track"], r["roi"], r["t"], r.get("since", r["t"]), table or "?", r.get("value"), r.get("agreement", 0.0),
                hand and f"{hand['table_name']}@{hand['start_ts']:.2f}",
                (hand["flags"]["problems"] or hand.get("review", {}).get("cleared", [])) if hand else [],
            )
        )  # fmt: skip
    return out


def box_for(seat_map, roi: str) -> tuple[int, int, int, int]:
    """The canvas box a region is read from, as reads.regions places it."""
    from . import seatmap

    if roi == "pot":
        return seatmap.POT
    if roi.startswith("board"):
        return seatmap.BOARD_CARDS[int(roi[5:])]
    if roi.startswith("hero"):
        return seatmap.HERO_RANKS[int(roi[4:])]
    seat, field = roi.split(".")
    s = seat_map.seats[int(seat[4:])]
    return getattr(s, SEAT_FIELDS.get(field, field))


def _seat_map_at(rows: list[dict], track: int, t: float) -> str | None:
    name = None
    for r in rows:
        if r.get("track") == track and r.get("event") == "seat map" and r["t"] <= t + 1e-6:
            name = r["map"]
    return name


class Cropper:
    """Finds tables in frames of one recording and cuts regions out of them."""

    def __init__(self, video_path: Path, rows: list[dict]):
        from . import assets
        from .video import Video

        self.rows = rows
        self.tables = _tables(rows)
        self.video = Video(video_path)
        self.logo = assets.load_image("logo.png")
        self.close = assets.load_image("close.png")

    def crop(self, item: Item) -> np.ndarray | None:
        """The region at `since` and at `t`, side by side (or just `t`)."""
        at_t = self._crop_at(item, item.t)
        if at_t is None or item.t - item.since < 0.05:
            return at_t
        at_since = self._crop_at(item, item.since)
        if at_since is None or at_since.shape != at_t.shape:
            return at_t
        gap = np.full((at_t.shape[0], 12, 3), 90, np.uint8)
        return np.hstack([at_since, gap, at_t])

    def _crop_at(self, item: Item, t: float) -> np.ndarray | None:
        from . import seatmap
        from .detect import find_tables, normalize
        from .title import read_title

        map_name = _seat_map_at(self.rows, item.track, t)
        if map_name is None:
            return None
        try:
            frame = self.video.frame_at(t)
        except ValueError:  # past the last frame, as a read at the very end can be
            return None
        for table in find_tables(frame, self.logo, self.close):
            _, info = read_title(frame, table)
            if info is None or info.name != item.table:
                continue
            canvas = normalize(frame, table)
            x, y, w, h = box_for(seatmap.load(map_name), item.roi)
            px, py = PAD
            x0, y0 = max(0, x - px), max(0, y - py)
            x1, y1 = min(canvas.shape[1], x + w + px), min(canvas.shape[0], y + h + py)
            out = cv2.resize(canvas[y0:y1, x0:x1], None, fx=ZOOM, fy=ZOOM, interpolation=cv2.INTER_CUBIC)
            cv2.rectangle(out, ((x - x0) * ZOOM - 2, (y - y0) * ZOOM - 2), ((x - x0 + w) * ZOOM + 1, (y - y0 + h) * ZOOM + 1), (0, 200, 255), 2)
            return out
        return None

    def close_video(self) -> None:
        self.video.close()


def file_name(k: str) -> str:
    return k.replace("/", "_").replace("@", "_") + ".png"


def build(video_path: Path | None, rows: list[dict], hand_rows: list[dict], answers: dict[str, dict], out_dir: Path) -> dict:
    """Writes the queue (`queue.json`) and a crop per item into `out_dir`."""
    found = items(rows, hand_rows, answers)
    out_dir.mkdir(parents=True, exist_ok=True)
    cropper = Cropper(video_path, rows) if video_path else None
    entries = []
    try:
        for it in found:
            name = file_name(it.key)
            if cropper and not (out_dir / name).exists():
                image = cropper.crop(it)
                if image is not None:
                    cv2.imwrite(str(out_dir / name), image)
            entries.append(
                {
                    **it.__dict__,
                    "crop": name if (out_dir / name).exists() else None,
                    "answer": answers.get(it.key),
                }
            )
    finally:
        if cropper:
            cropper.close_video()
    queue = {"items": entries}
    (out_dir / "queue.json").write_text(json.dumps(queue, indent=1) + "\n")
    return queue
