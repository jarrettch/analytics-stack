import math

import cv2
import numpy as np
import pytest

from plo_review import seatmap as sm
from plo_review.calibrate import cluster
from plo_review.detect import CANVAS_H, CANVAS_W

MAPS = {m.name: m for m in sm.all_maps()}


def _overlap(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


@pytest.mark.parametrize(("name", "seats"), [("6max", 6), ("8max", 8)])
def test_map_has_its_seats_clockwise_from_the_bottom(name, seats):
    m = MAPS[name]
    assert len(m.seats) == seats
    angles = [
        (math.degrees(math.atan2(s.avatar[1] - CANVAS_H / 2, s.avatar[0] - CANVAS_W / 2)) - 90) % 360 for s in m.seats
    ]
    assert angles == sorted(angles)
    assert m.seats[0].avatar[1] == max(s.avatar[1] for s in m.seats)  # seat 0 is the bottom one


@pytest.mark.parametrize("name", ["6max", "8max"])
def test_every_region_is_on_the_canvas(name):
    for key, (x, y, w, h) in MAPS[name].regions().items():
        assert x >= 0 and y >= 0 and x + w <= CANVAS_W and y + h <= CANVAS_H, key


@pytest.mark.parametrize("name", ["6max", "8max"])
@pytest.mark.parametrize("kind", ["name", "stack", "action", "card_backs", "bet", "dealer_button"])
def test_seats_do_not_share_a_region(name, kind):
    """A read for one seat must never pick up a neighbour's text or chips."""
    boxes = [s.regions()[kind] for s in MAPS[name].seats]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1 :]:
            assert not _overlap(a, b)


def test_plate_text_is_beside_the_avatar_not_on_it():
    for m in MAPS.values():
        for s in m.seats:
            ax, ay = s.avatar
            x, _, w, _ = s.name
            assert x >= ax + sm.AVATAR_R - 4 or x + w <= ax - sm.AVATAR_R + 6


def _table_with_avatars(centres) -> np.ndarray:
    canvas = np.full((CANVAS_H, CANVAS_W, 3), 30, np.uint8)
    for x, y in centres:
        cv2.circle(canvas, (x, y), sm.AVATAR_R, (200, 200, 200), 3)
        cv2.circle(canvas, (x, y), sm.AVATAR_R - 6, (60, 90, 140), -1)
    return canvas


@pytest.mark.parametrize("name", ["6max", "8max"])
def test_detects_table_size_from_avatars(name):
    canvas = _table_with_avatars(s.avatar for s in MAPS[name].seats)
    assert sm.detect_map(canvas).name == name


@pytest.mark.parametrize("name", ["6max", "8max"])
def test_short_handed_table_still_resolves(name):
    """Empty seats show nothing at all; a few occupied seats are enough."""
    seats = MAPS[name].seats
    canvas = _table_with_avatars([seats[0].avatar, seats[2].avatar, seats[3].avatar])
    assert sm.detect_map(canvas).name == name


@pytest.mark.parametrize("name", ["6max", "8max"])
def test_stray_circles_off_every_seat_do_not_cancel_a_short_handed_table(name):
    """Circles on the felt (chips, pot, animations) fit no map's seat, so they are no evidence."""
    seats = MAPS[name].seats
    canvas = _table_with_avatars([seats[1].avatar, seats[2].avatar, (420, 300), (620, 300)])
    assert len(sm.avatar_centres(canvas)) == 4
    assert sm.detect_map(canvas).name == name


def test_only_seats_every_map_shares_is_unsure():
    """Top and bottom seats sit in the same place on 6-max and 8-max."""
    six = MAPS["6max"].seats
    canvas = _table_with_avatars([six[0].avatar, six[3].avatar])
    assert sm.detect_map(canvas) is None


def test_cluster_keeps_recurring_points_only():
    points = [(100.0, 50.0), (101.0, 50.5), (99.5, 49.0), (300.0, 300.0)]
    (c,) = cluster(points, min_count=2)
    assert (round(c.x), round(c.y), c.count) == (100, 50, 3)


def _hands_panel_over(canvas: np.ndarray) -> np.ndarray:
    out = canvas.copy()
    out[15:650, 8:333] = (45, 33, 30)  # the panel's colour (BGR), as measured
    cv2.putText(out, "HANDS", (24, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1)
    for y in range(80, 600, 60):  # rows of hands, inside the panel's margins
        cv2.rectangle(out, (30, y), (300, y + 30), (90, 90, 90), -1)
    return out


def _textured_table() -> np.ndarray:
    """Real backgrounds aren't flat: brightness spread >= 6 along the panel's strips."""
    table = _table_with_avatars([s.avatar for s in sm.load("6max").seats])
    shade = (40 + 15 * np.sin(np.arange(CANVAS_H) / 9.0)).astype(np.uint8)[:, None, None]
    table[:, :60] = shade
    return table


def test_hands_panel_is_found_over_a_table():
    table = _textured_table()
    cv2.ellipse(table, (CANVAS_W // 2, CANVAS_H // 2), (380, 160), 0, 0, 360, (60, 140, 200), 25)  # rail
    assert sm.hands_panel(table) is None
    assert sm.hands_panel(_hands_panel_over(table)) == "panel"


def test_hand_replaying_from_the_panel_is_found():
    table = _textured_table()
    assert sm.hands_panel((table * 0.45).astype(np.uint8)) is None  # a darker table alone isn't it
    dimmed = (_hands_panel_over(table) * 0.45).astype(np.uint8)
    dimmed[100:560, 190:810] = (40, 35, 30)  # the replay window
    cv2.ellipse(dimmed, (500, 260), (230, 110), 0, 0, 360, (90, 90, 90), 20)
    assert sm.hands_panel(dimmed) == "replay"


def test_panel_covers_the_left_seats_only():
    assert sm.covered_seats(sm.load("6max")) == {1, 2}
    assert sm.covered_seats(sm.load("8max")) == {1, 2, 3}
