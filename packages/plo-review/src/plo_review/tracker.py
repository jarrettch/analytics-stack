"""Follow table windows through a recording.

Full detection over every window size is ~1 s per frame, so it runs at the
start, after a table closes, and every `full_every` seconds. When the screen
outside known tables changes (a window opened or moved), a cheaper pass over
sizes near the known one runs, at most every `min_full_gap` seconds. Between those, each known table is
confirmed with one small logo match.

Identity is the table name from the title bar, read every `title_every`
seconds once known. Unread titles are retried every `title_retry` seconds;
windows below the resolution gate only every `title_every`, and the lobby
(same chrome, title "... Poker Training") is read once. A name change only
counts after `name_confirmations` consecutive reads agree, so one bad OCR read
can't split a hand; while a change is pending the title is re-read on every
sample, and the split is dated to the first read of the new name.

Windows overlap when one is maximized or dragged, and a maximized window can
take over another's top-left corner. So every sample also checks, per table,
that the title text hasn't changed since it was read (if it has, the title is
re-read at once and the table isn't `readable` until it's confirmed) and that
the close button is where the window's size puts it (if not, detection reruns).
A table with another window over it, or over its close button, isn't
`readable` either. A table is
closed after `miss_limit` consecutive failed presence checks.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

import cv2
import numpy as np

from .detect import (
    CONTROLS_GAP,
    Table,
    close_score,
    covers,
    find_tables,
    in_title_bar,
    logo_score,
    scales_near,
)
from .title import TitleInfo

PRESENT_SCORE = 0.60
THUMB_SCALE = 1 / 8
PIXEL_CHANGE = 12  # grey levels; a thumbnail pixel counts as changed above this
CHANGED_FRACTION = 0.01  # of the thumbnail outside known tables
TITLE_STEP = 40  # grey levels; as in reads.PIXEL_STEP, codec noise stays under this
TITLE_PIXELS = 3  # title pixels changing by more than that before it's re-read
RECHECK_FIRST = 0.5  # s between detections prompted by one table, doubling
RECHECK_MAX = 8.0  # up to this, so a popup left open doesn't run one per sample
LOBBY_MARKER = "Poker Training"


@dataclass
class Track:
    track_id: int
    table: Table
    first_seen: float
    last_seen: float
    title: TitleInfo | None = None
    title_text: str = ""  # last raw OCR text, kept for unidentified windows
    closed_at: float | None = None
    misses: int = 0
    pending_name: str | None = None
    pending_count: int = 0
    pending_since: float = 0.0
    last_title_read: float = float("-inf")
    lobby: bool = False
    title_strip: np.ndarray | None = None  # title text's pixels when last read
    verified: bool = True  # False once the strip has changed, until it's re-read
    close_visible: bool = True
    prior: Table | None = None  # geometry before the last change of size
    next_recheck: float = float("-inf")
    recheck_gap: float = RECHECK_FIRST

    @property
    def name(self) -> str | None:
        return self.title.name if self.title else None


@dataclass(frozen=True)
class Event:
    ts: float
    kind: str  # "opened" | "closed" | "identified"
    track: Track


@dataclass
class Tracker:
    logo: np.ndarray
    close: np.ndarray
    read_title: Callable[[np.ndarray, Table], tuple[str, TitleInfo | None]]
    full_every: float = 30.0
    min_full_gap: float = 3.0  # change-triggered detections, at most this often
    title_every: float = 10.0
    title_retry: float = 2.0
    miss_limit: int = 3
    name_confirmations: int = 3
    tracks: list[Track] = field(default_factory=list)
    _next_id: int = 1
    _last_full: float = float("-inf")  # any detection pass
    _last_all: float = float("-inf")  # all-sizes pass
    _thumb: np.ndarray | None = None
    _mask: np.ndarray | None = None  # True outside known tables
    _frame: np.ndarray | None = None  # the last sample
    _recheck: bool = False  # a table no longer looks as detected: detect on this or the next sample
    _scale: float | None = None  # typical title-bar scale in this recording

    @property
    def open_tracks(self) -> list[Track]:
        return [t for t in self.tracks if t.closed_at is None]

    def update(self, ts: float, frame: np.ndarray) -> list[Event]:
        self._frame = frame
        events: list[Event] = []
        if self._thumb is None or ts - self._last_all >= self.full_every:
            events += self._full_detect(ts, frame, all_scales=True)
        elif self._recheck or (ts - self._last_full >= self.min_full_gap and self._outside_changed(frame)):
            events += self._full_detect(ts, frame, all_scales=False)
        else:
            events += self._check_presence(ts, frame)
        self._check_titles(ts, frame)
        events += self._read_titles(ts, frame)
        return events

    def readable(self, track: Track) -> bool:
        """Whether the track's canvas can be trusted to show its table."""
        if track.misses or not track.verified or track.pending_name or not track.close_visible:
            return False
        others = (t for t in self.open_tracks if t is not track and not t.misses and t.close_visible)
        return not any(covers(t.table, track.table, self._frame) for t in others)

    def doubt(self, ts: float, track: Track) -> None:
        """The track doesn't look as detected: run detection again soon, less
        and less often while nothing changes."""
        if ts >= track.next_recheck:
            self._recheck = True
            track.next_recheck = ts + track.recheck_gap
            track.recheck_gap = min(track.recheck_gap * 2, RECHECK_MAX)

    def trust(self, track: Track) -> None:
        track.next_recheck, track.recheck_gap = float("-inf"), RECHECK_FIRST

    def finish(self, ts: float) -> list[Event]:
        events = []
        for track in self.open_tracks:
            track.closed_at = ts
            events.append(Event(ts, "closed", track))
        return events

    # -- detection -----------------------------------------------------------

    def _outside_thumb(self, frame: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Thumbnail of the frame and a mask that is True outside open tables."""
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        thumb = cv2.resize(grey, None, fx=THUMB_SCALE, fy=THUMB_SCALE, interpolation=cv2.INTER_AREA).astype(np.int16)
        mask = np.ones(thumb.shape, dtype=bool)
        for track in self.open_tracks:
            t = track.table
            x0, y0 = int(t.x * THUMB_SCALE), int(t.y * THUMB_SCALE)
            x1, y1 = int((t.x + t.width) * THUMB_SCALE) + 1, int((t.y + t.height) * THUMB_SCALE) + 1
            mask[max(y0, 0) : y1, max(x0, 0) : x1] = False
        return thumb, mask

    def _outside_changed(self, frame: np.ndarray) -> bool:
        """Did a meaningful share of the screen outside known tables change?

        Counted over unmasked pixels only, so a table opening in the last free
        quarter of the screen isn't diluted by the masked-out tables.
        """
        thumb, mask = self._outside_thumb(frame)
        if self._thumb is None or thumb.shape != self._thumb.shape:
            return True
        region = mask & self._mask
        if not region.any():
            return False
        changed = np.abs(thumb - self._thumb)[region] > PIXEL_CHANGE
        return float(changed.mean()) > CHANGED_FRACTION

    def _full_detect(self, ts: float, frame: np.ndarray, all_scales: bool) -> list[Event]:
        # Change-triggered passes search only sizes near the known ones (~8x
        # cheaper): each open window's size plus the recording's typical size.
        # A new window of another size is found by the next periodic all-sizes
        # pass, within `full_every` seconds.
        near = None
        if not all_scales and self._scale:
            sizes = {self._scale, *(t.table.c for t in self.open_tracks)}
            near = sorted({s for size in sizes for s in scales_near(size)})
        found = find_tables(frame, self.logo, self.close, near)
        measured = [t.c for t in found]  # title-bar scales: what the logo search uses
        if measured:
            self._scale = float(np.median(measured))

        events: list[Event] = []
        unmatched = list(self.open_tracks)
        for table in found:
            track = next((t for t in unmatched if _same_window(t.table, table)), None)
            if track:
                unmatched.remove(track)
                if abs(track.table.width - table.width) > 0.02 * table.width:
                    track.prior = track.table
                track.table, track.last_seen, track.misses, track.close_visible = table, ts, 0, True
            else:
                events.append(Event(ts, "opened", self._open(ts, table)))
        # Not re-detected (e.g. its close button is covered): fall back to the
        # same cheap logo check as between detections before counting a miss.
        events += self._check_presence(ts, frame, unmatched)
        self._restore_sizes()

        self._last_full, self._recheck = ts, False
        if near is None:
            self._last_all = ts
        self._thumb, self._mask = self._outside_thumb(frame)
        return events

    def _restore_sizes(self) -> None:
        """Put back the last size of a table sized by its neighbour's close button
        while that neighbour's logo was covered too (2026-12-14 23-49-01 at 239 s,
        the lobby over both), if that size doesn't conflict as well."""
        for track in self.open_tracks:
            others = [t.table for t in self.open_tracks if t is not track and not t.misses]
            if (
                track.prior
                and any(in_title_bar(track.table, o) for o in others)
                and not any(in_title_bar(track.prior, o) for o in others)
            ):
                track.table, track.prior, track.close_visible = track.prior, None, False

    def _check_presence(self, ts: float, frame: np.ndarray, tracks: list[Track] | None = None) -> list[Event]:
        events: list[Event] = []
        for track in self.open_tracks if tracks is None else tracks:
            if logo_score(frame, self.logo, track.table) >= PRESENT_SCORE:
                track.last_seen, track.misses = ts, 0
                visible = close_score(frame, self.close, track.table) >= PRESENT_SCORE
                if not visible:
                    self.doubt(ts, track)
                elif not track.close_visible:
                    self.trust(track)
                track.close_visible = visible
            else:
                events += self._miss(ts, track)
        return events

    def _miss(self, ts: float, track: Track) -> list[Event]:
        track.misses += 1
        if track.misses < self.miss_limit:
            return []
        track.closed_at = track.last_seen
        self._thumb = None  # its area is unmasked now: re-detect on the next sample
        return [Event(ts, "closed", track)]

    def _open(self, ts: float, table: Table) -> Track:
        track = Track(track_id=self._next_id, table=table, first_seen=ts, last_seen=ts)
        self._next_id += 1
        self.tracks.append(track)
        return track

    # -- identity --------------------------------------------------------------

    def _check_titles(self, ts: float, frame: np.ndarray) -> None:
        for track in self.open_tracks:
            if track.title is None or track.misses or not track.verified or not track.table.passes_gate():
                continue
            strip = _title_strip(frame, track.table)
            if track.title_strip is None:
                track.title_strip = strip
            elif _strip_changed(strip, track.title_strip):
                track.verified = False
                self.doubt(ts, track)  # another window here may be another size

    def _title_due(self, ts: float, track: Track) -> bool:
        if track.misses or track.lobby:
            return False
        if track.pending_name:
            return True
        if not track.verified:
            return ts - track.last_title_read >= RECHECK_FIRST or track.title_strip is not None
        if track.title is None and track.table.passes_gate():
            return ts - track.last_title_read >= self.title_retry
        return ts - track.last_title_read >= self.title_every

    def _read_titles(self, ts: float, frame: np.ndarray) -> list[Event]:
        events: list[Event] = []
        for track in list(self.open_tracks):
            if not self._title_due(ts, track):
                continue
            track.last_title_read = ts
            text, info = self.read_title(frame, track.table)
            if info is None:
                track.title_text = text or track.title_text
                track.title_strip = None  # unread: retry every RECHECK_FIRST
                track.lobby = track.title is None and LOBBY_MARKER.lower() in text.lower()
                continue
            track.title_text = text
            track.title_strip, track.verified = _title_strip(frame, track.table), True
            if track.title is None:
                track.title = info
                events.append(Event(ts, "identified", track))
            elif info.name == track.name:
                track.pending_name, track.pending_count = None, 0
            else:
                if info.name == track.pending_name:
                    track.pending_count += 1
                else:
                    track.pending_name, track.pending_count, track.pending_since = info.name, 1, ts
                if track.pending_count >= self.name_confirmations:
                    # A different table now occupies this window position.
                    since = track.pending_since
                    track.closed_at = since
                    events.append(Event(ts, "closed", track))
                    new = self._open(since, track.table)
                    new.title, new.title_text, new.last_title_read, new.last_seen = info, text, ts, ts
                    new.title_strip = track.title_strip
                    events += [Event(ts, "opened", new), Event(ts, "identified", new)]
        return events


def _title_strip(frame: np.ndarray, table: Table) -> np.ndarray:
    """The title text's part of the title bar, in grey."""
    s = table.c
    x0, x1 = table.x + round(42 * s), min(table.close_x - round(CONTROLS_GAP * s), table.x + round(520 * s))
    y0, y1 = table.y + round(6 * s), table.y + round(31 * s)
    return cv2.cvtColor(frame[max(y0, 0) : y1, max(x0, 0) : max(x1, x0 + 1, 1)], cv2.COLOR_BGR2GRAY).astype(np.int16)


def _strip_changed(a: np.ndarray, b: np.ndarray) -> bool:
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])  # a resized window's strip may differ in width
    return int((np.abs(a[:h, :w] - b[:h, :w]) > TITLE_STEP).sum()) >= TITLE_PIXELS


def _same_window(a: Table, b: Table) -> bool:
    """Same top-left corner. Size may differ: resizing keeps the corner and the
    logo, so a stale track at the old size would otherwise pass the presence
    check forever beside the new one. A different table opened in the same spot
    is caught as a rename by the title reads."""
    tolerance = 20 * max(a.c, b.c)
    return abs(a.x - b.x) <= tolerance and abs(a.y - b.y) <= tolerance
