import cv2
import numpy as np

from plo_review.detect import Table
from plo_review.title import parse_title
from plo_review.tracker import Tracker, _title_strip

from . import synthetic as syn

SCALE = 0.75


def _frame(with_table: bool = True):
    frame = syn.desktop(1600, 900)
    if with_table:
        syn.place(frame, syn.window(), 40, 30, SCALE)
    return frame


def _titles(*names):
    """Fake title reader returning `names` in order, then repeating the last."""
    queue = list(names)

    def read(frame, table):
        name = queue.pop(0) if len(queue) > 1 else queue[0]
        text = f"Ring Game (PLO5) | 0.01/0.02 CHIPS | {name}"
        return text, parse_title(text)

    return read


def _run(tracker, frames):
    return _run_from(tracker, 0, frames)


def _run_from(tracker, start, frames):
    events = []
    for ts, frame in enumerate(frames, start):
        events += tracker.update(float(ts), frame)
    return [(e.ts, e.kind, e.track.track_id, e.track.name) for e in events]


def test_opens_identifies_and_closes_after_misses():
    tracker = Tracker(syn.logo(), syn.close(), _titles("PLO10001"), miss_limit=3)
    frames = [_frame()] * 4 + [_frame(False)] * 4
    events = _run(tracker, frames)
    assert events == [
        (0.0, "opened", 1, "PLO10001"),
        (0.0, "identified", 1, "PLO10001"),
        (6.0, "closed", 1, "PLO10001"),  # third consecutive miss
    ]
    assert tracker.tracks[0].closed_at == 3.0  # last time it was seen


def test_one_bad_name_read_does_not_split_the_table():
    reads = _titles("PLO10001", "PL010001", "PLO10001")
    tracker = Tracker(syn.logo(), syn.close(), reads, title_every=1.0, name_confirmations=3)
    events = _run(tracker, [_frame()] * 6)
    assert [e[1] for e in events] == ["opened", "identified"]
    assert len(tracker.tracks) == 1


def test_persistent_new_name_starts_a_new_table():
    reads = _titles("PLO10001", "PLO20002")
    tracker = Tracker(syn.logo(), syn.close(), reads, title_every=5.0, name_confirmations=3)
    events = _run(tracker, [_frame()] * 10)
    # New name first read at t=5; re-read on each sample while pending, so
    # confirmed at t=7 instead of t=15, and the split is dated t=5.
    assert (7.0, "closed", 1, "PLO10001") in events
    assert (7.0, "identified", 2, "PLO20002") in events
    old, new = tracker.tracks
    assert old.closed_at == 5.0 and new.first_seen == 5.0
    assert [t.name for t in tracker.open_tracks] == ["PLO20002"]


def _counting(text):
    calls = []

    def read(frame, table):
        calls.append(table)
        return text, parse_title(text)

    return read, calls


def test_unread_title_is_retried_every_title_retry():
    read, calls = _counting("Ring Geme (PLOS) 10.0%.0.02")
    tracker = Tracker(syn.logo(), syn.close(), read, title_every=10.0, title_retry=2.0)
    _run(tracker, [_frame()] * 10)
    assert len(calls) == 5  # t = 0, 2, 4, 6, 8


def test_lobby_is_read_once():
    read, calls = _counting("ClubWPT Gold | Poker Training")
    tracker = Tracker(syn.logo(), syn.close(), read)
    _run(tracker, [_frame()] * 10)
    assert len(calls) == 1
    assert tracker.tracks[0].lobby


def test_window_below_resolution_gate_is_read_every_title_every():
    read, calls = _counting("Ring Geme (PLOS) 10.0%.0.02")
    frame = syn.desktop(1600, 900)
    syn.place(frame, syn.window(), 40, 30, 0.5)
    tracker = Tracker(syn.logo(), syn.close(), read, title_every=5.0, title_retry=1.0)
    _run(tracker, [frame] * 10)
    assert len(calls) == 2  # t = 0, 5


def _tiles(count, scale=0.7):
    frame = syn.desktop(1500, 1050)
    w, h = round(1004 * scale), round(704 * scale)
    for i in range(count):
        syn.place(frame, syn.window(i), 20 + (i % 2) * (w + 10), 10 + (i // 2) * (h + 10), scale)
    return frame


def test_table_opened_in_last_free_tile_is_found_on_the_next_sample():
    tracker = Tracker(syn.logo(), syn.close(), _titles("PLO10001"), full_every=1000.0, min_full_gap=1.0)
    events = _run(tracker, [_tiles(3), _tiles(3), _tiles(4)])
    assert [(ts, kind) for ts, kind, *_ in events if kind == "opened"] == [(0.0, "opened")] * 3 + [(2.0, "opened")]


def test_change_triggered_detection_is_rate_limited():
    tracker = Tracker(syn.logo(), syn.close(), _titles("PLO10001"), full_every=1000.0, min_full_gap=3.0)
    events = _run(tracker, [_tiles(3), _tiles(4), _tiles(4), _tiles(4)])
    assert [ts for ts, kind, *_ in events if kind == "opened"][-1] == 3.0


def test_window_of_a_different_size_is_found():
    first = syn.desktop(1600, 1000)
    syn.place(first, syn.window(0), 10, 10, 0.75)
    both = first.copy()
    syn.place(both, syn.window(1), 800, 300, 0.55)
    tracker = Tracker(syn.logo(), syn.close(), _titles("PLO10001"), full_every=5.0, min_full_gap=1.0)
    _run(tracker, [first, first, both, both, both])
    assert not any(round(t.table.scale, 2) == 0.55 for t in tracker.open_tracks)  # near-size pass misses it
    _run_from(tracker, 5, [both])  # periodic all-sizes pass
    assert sorted(round(t.table.scale, 2) for t in tracker.open_tracks) == [0.55, 0.75]


def test_windows_of_two_sizes_survive_change_triggered_passes():
    frame = syn.desktop(1700, 1000)
    syn.place(frame, syn.window(0), 10, 10, 0.75)
    syn.place(frame, syn.window(1), 800, 10, 0.55)  # e.g. the lobby at another size
    tracker = Tracker(syn.logo(), syn.close(), _titles("PLO10001"), full_every=1000.0, min_full_gap=1.0)
    frames = [frame]
    for i in range(6):  # something keeps changing outside the windows
        f = frame.copy()
        f[700:1000, 100 * i : 100 * i + 400] = 200
        frames.append(f)
    events = _run(tracker, frames)
    assert not [e for e in events if e[1] == "closed"]
    assert sorted(round(t.table.scale, 2) for t in tracker.open_tracks) == [0.55, 0.75]


def test_flat_area_does_not_count_as_present():
    from plo_review.detect import Table, logo_score

    flat = syn.desktop(1600, 900)
    flat[:] = 22
    noise = np.random.default_rng(0).integers(0, 3, flat.shape, dtype=np.uint8)
    assert logo_score(flat + noise, syn.logo(), Table(x=40, y=30, scale=0.75, score=1.0)) == 0.0


def test_window_resized_in_place_continues_its_track():
    small, large = syn.desktop(1600, 900), syn.desktop(1600, 900)
    syn.place(small, syn.window(), 40, 30, 0.75)
    syn.place(large, syn.window(), 40, 30, 1.0, chrome=0.75)  # canvas resized, title bar fixed
    tracker = Tracker(syn.logo(), syn.close(), _titles("PLO10001"), full_every=2.0, min_full_gap=1.0)
    events = _run(tracker, [small, small, large, large, large])
    assert [kind for _, kind, *_ in events] == ["opened", "identified"]
    (track,) = tracker.open_tracks
    assert round(track.table.scale, 2) == 1.0


def _named_window(name, seed=0):
    win = syn.window(seed)
    win[4:32, 45:200] = syn.TITLE_GREY  # `place` keeps the bar's first 200 px
    cv2.putText(win, name, (50, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (230, 230, 230), 1)
    return win


def _by_pixels(**windows):
    """Title reader that recognizes which named window is drawn at the table."""
    known = {}
    for name in windows:
        frame = syn.desktop(1300, 900)
        syn.place(frame, _named_window(name), 10, 10, 1.0)
        known[name] = _title_strip(frame, Table(10, 10, 1.0, 1.0)).astype(int)

    def read(frame, table):
        strip = _title_strip(frame, table).astype(int)

        def gap(name):
            w = min(strip.shape[1], known[name].shape[1])
            return np.abs(strip[:, :w] - known[name][:, :w]).sum()

        text = f"Ring Game (PLO5) | 0.01/0.02 CHIPS | {min(known, key=gap)}"
        return text, parse_title(text)

    return read


def test_another_table_maximized_over_the_same_corner_is_a_new_table():
    """2026-12-14 23-49-01 at 798 s: PLO58442 maximized over PLO59282's corner was
    read as PLO59282, and the restored windows kept the maximized size for 27 s."""
    tiled, big = syn.desktop(2100, 1500), syn.desktop(2100, 1500)
    syn.place(tiled, _named_window("PLO10001"), 10, 10, 1.0)
    syn.place(big, _named_window("PLO20002"), 10, 10, 2.0, chrome=1.0)
    read = _by_pixels(PLO10001=1, PLO20002=1)
    tracker = Tracker(syn.logo(), syn.close(), read, full_every=1000.0, title_every=1000.0)
    _run(tracker, [tiled] * 4)
    tracker.update(4.0, big)
    assert not any(tracker.readable(t) for t in tracker.open_tracks)  # not trusted until re-identified
    _run_from(tracker, 5, [big] * 4)
    (track,) = tracker.open_tracks
    assert track.name == "PLO20002" and round(track.table.scale, 1) == 2.0 and tracker.readable(track)
    _run_from(tracker, 9, [tiled] * 5)
    (track,) = tracker.open_tracks
    assert track.name == "PLO10001" and round(track.table.scale, 1) == 1.0 and tracker.readable(track)


def test_table_under_another_window_is_not_readable():
    frame = syn.desktop(1500, 1100)
    syn.place(frame, syn.window(0), 10, 10, 0.75)
    syn.place(frame, syn.window(1), 300, 250, 0.75)  # over the first one's lower right
    tracker = Tracker(syn.logo(), syn.close(), _titles("PLO10001"))
    _run(tracker, [frame] * 2)
    under, over = sorted(tracker.open_tracks, key=lambda t: t.table.y)
    assert not tracker.readable(under) and tracker.readable(over)


def test_hidden_close_button_backs_off_redetection():
    covered = _frame()
    covered[30:60, 700:800] = 22  # a popup over the window's controls
    tracker = Tracker(syn.logo(), syn.close(), _titles("PLO10001"), full_every=1000.0, min_full_gap=1000.0)
    tracker.update(0.0, _frame())
    passes = []
    detect = tracker._full_detect
    tracker._full_detect = lambda ts, frame, all_scales: passes.append(ts) or detect(ts, frame, all_scales)
    for i in range(1, 300):
        tracker.update(i / 15, covered)
    assert 3 <= len(passes) <= 7  # 20 s: gaps of 0.5, 1, 2, 4, 8 s


def test_table_sized_by_its_neighbours_close_button_is_put_right():
    """2026-12-14 23-49-01 at 239 s: the lobby covered one table's close button and
    the next one's logo; the first became double width and stayed so."""
    clear = syn.desktop(1700, 800)
    syn.place(clear, syn.window(0), 10, 10, 0.8)
    syn.place(clear, syn.window(1), 815, 10, 0.8)
    both, one = clear.copy(), clear.copy()
    both[5:60, 760:860] = 120  # over the left table's close button and the right one's logo
    one[5:60, 760:812] = 120  # over the close button only
    tracker = Tracker(syn.logo(), syn.close(), _titles("PLO10001"), full_every=5.0, min_full_gap=1.0)
    _run(tracker, [clear] * 2 + [both] * 6)
    assert [round(t.table.scale, 1) for t in tracker.open_tracks] == [1.6]
    _run_from(tracker, 8, [one] * 12)
    left, right = sorted(tracker.open_tracks, key=lambda t: t.table.x)
    assert round(left.table.scale, 1) == round(right.table.scale, 1) == 0.8
    assert tracker.readable(right) and not tracker.readable(left)  # partly covered
    _run_from(tracker, 20, [clear] * 12)
    assert all(tracker.readable(t) for t in tracker.open_tracks)


def test_size_is_not_restored_to_one_that_conflicts_too():
    from plo_review.tracker import Track

    neighbour = Track(2, Table(1005, 10, 1.0, 1.0), 0.0, 0.0)
    track = Track(1, Table(0, 10, 2.0, 1.0, chrome=1.0), 0.0, 0.0)
    tracker = Tracker(syn.logo(), syn.close(), _titles("PLO10001"))
    tracker.tracks = [track, neighbour]
    track.prior = Table(0, 10, 1.8, 1.0, chrome=1.0)  # also runs through the neighbour's logo
    tracker._restore_sizes()
    assert track.table.scale == 2.0
    track.prior = Table(0, 10, 1.0, 1.0)
    tracker._restore_sizes()
    assert track.table.scale == 1.0 and not track.close_visible


def test_wider_window_crossing_a_narrower_one():
    """Both of the wide window's title-bar ends are outside the narrow one."""
    from plo_review.detect import covers

    table, lobby = Table(200, 20, 0.7, 1.0), Table(100, 300, 1.1, 1.0)
    over, under = syn.desktop(1500, 1200), syn.desktop(1500, 1200)
    syn.place(over, syn.window(0), 200, 20, 0.7)
    syn.place(over, syn.window(1), 100, 300, 1.1)
    syn.place(under, syn.window(1), 100, 300, 1.1)
    syn.place(under, syn.window(0), 200, 20, 0.7)
    assert covers(lobby, table, over) and not covers(table, lobby, over)
    assert not covers(lobby, table, under)
