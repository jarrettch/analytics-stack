import cv2
import numpy as np
import pytest

from plo_review import detect as d

from . import synthetic as syn


def _find(frame):
    return d.find_tables(frame, syn.logo(), syn.close())


def test_finds_tiled_tables_at_canonical_scale():
    frame = syn.desktop()
    for i, (x, y) in enumerate([(0, 0), (1006, 0), (0, 706), (1006, 706)]):
        syn.place(frame, syn.window(i), x, y, 1.0)
    tables = _find(frame)
    assert [(t.x, t.y) for t in tables] == [(0, 0), (1006, 0), (0, 706), (1006, 706)]
    assert all(t.scale == pytest.approx(1.0, abs=0.01) for t in tables)


@pytest.mark.parametrize("scale", [0.733, 0.85, 1.1])
def test_measures_scale_from_close_button(scale):
    frame = syn.desktop()
    syn.place(frame, syn.window(), 120, 90, scale)
    (table,) = _find(frame)
    assert table.scale == pytest.approx(scale, rel=0.01)
    assert (table.x, table.y) == pytest.approx((120, 90), abs=2)


def test_ignores_logo_without_title_bar_and_close_button():
    """The large logo printed on the felt matches the template but isn't a window."""
    frame = syn.desktop()
    win = syn.window()
    size = d.LOGO_SIZE
    win[300 : 300 + size, 450 : 450 + size] = syn.logo()  # logo on the felt
    syn.place(frame, win, 0, 0, 1.0)
    tables = _find(frame)
    assert [(t.x, t.y) for t in tables] == [(0, 0)]


def test_normalize_returns_canonical_canvas():
    frame = syn.desktop()
    win = syn.window()
    syn.place(frame, win, 300, 200, 0.8)
    (table,) = _find(frame)
    canvas = d.normalize(frame, table)
    assert canvas.shape == (d.CANVAS_H, d.CANVAS_W, 3)
    expected = win[d.CANVAS_TOP :]
    assert np.abs(canvas.astype(int) - expected.astype(int)).mean() < 6


def test_resolution_gate_and_clipping():
    frame = syn.desktop(1108, 720)
    syn.place(frame, syn.window(), 3, 113, 0.43)
    (table,) = _find(frame)
    assert not table.passes_gate()
    assert not table.clipped(frame.shape)
    assert d.Table(x=-50, y=0, scale=1.0, score=1.0).clipped((1440, 2560, 3))


@pytest.mark.parametrize(("scale", "chrome"), [(1.22, 1.88), (0.62, 1.0), (1.0, 0.8)])
def test_resized_window_has_its_own_canvas_scale(scale, chrome):
    """The client keeps its title bar at a fixed size when a window is resized."""
    frame = syn.desktop(3024, 1964)
    syn.place(frame, syn.window(), 150, 120, scale, chrome)
    (table,) = d.find_tables(frame, syn.logo(), syn.close())
    assert table.scale == pytest.approx(scale, rel=0.01)
    assert table.c == pytest.approx(chrome, rel=0.04)
    assert (table.x, table.y) == (pytest.approx(150, abs=2), pytest.approx(120, abs=2))
    x, y, w, h = table.canvas
    assert y == pytest.approx(120 + round(d.CANVAS_TOP * chrome), abs=3)
    assert y + h == pytest.approx(120 + d.WINDOW_H * scale, abs=3)  # window keeps its aspect


def test_neighbouring_windows_each_take_their_own_close_button():
    frame = syn.desktop(3024, 1964)
    w = round(d.WINDOW_W * 1.22)
    syn.place(frame, syn.window(0), 10, 100, 1.22, 1.88)
    syn.place(frame, syn.window(1), 10 + w + 2, 100, 1.22, 1.88)
    tables = d.find_tables(frame, syn.logo(), syn.close())
    assert [t.scale for t in tables] == [pytest.approx(1.22, rel=0.01)] * 2


def test_window_with_hidden_close_button_is_not_stretched_to_the_next_one():
    """If a window's close button isn't matched (hovered, say), the search must
    not run on to the neighbour's close button and report one double-width window."""
    frame = syn.desktop(2040, 760)
    left = syn.window(0)
    left[d.CLOSE_DY : d.CLOSE_DY + d.CLOSE_SIZE, d.CLOSE_DX : d.CLOSE_DX + d.CLOSE_SIZE] = 160  # hovered: a flat blob
    syn.place(frame, left, 0, 0, 1.0)
    right = syn.window(1)
    logo = right[d.LOGO_DY : d.LOGO_DY + d.LOGO_SIZE, d.LOGO_DX : d.LOGO_DX + d.LOGO_SIZE]
    noise = np.random.default_rng(0).integers(-25, 25, logo.shape)
    logo[:] = np.clip(logo.astype(int) + noise, 0, 255)  # scores below the left logo, as in the recording
    syn.place(frame, right, 1006, 0, 1.0)
    tables = _find(frame)
    assert [(t.x, round(t.scale, 2)) for t in tables] == [(1006, 1.0)]


def test_faint_close_button_shape_on_title_bar_is_not_taken_as_the_close_button():
    """A flat patch can correlate with the close template (compression noise
    does); without contrast it must not cut the window width short."""
    frame = syn.desktop(1200, 760)
    syn.place(frame, syn.window(), 50, 20, 1.0)
    faint = syn.close().astype(int)
    faint = (faint - faint.mean()) * 0.04 + syn.TITLE_GREY  # same shape, ~4% of the contrast
    y = 20 + d.CLOSE_DY
    frame[y : y + d.CLOSE_SIZE, 650 : 650 + d.CLOSE_SIZE] = np.clip(faint, 0, 255).astype(np.uint8)
    (table,) = _find(frame)
    assert table.scale == pytest.approx(1.0, abs=0.01)


@pytest.mark.parametrize(("scale", "chrome"), [(1.25, 1.85), (1.34, 2.0), (1.0, 1.0)])
def test_normalize_puts_table_features_at_canonical_coordinates(scale, chrome):
    """Laptop windows have a shorter canvas, with the table fitted inside it;
    after normalizing, a seat sits where it does at the default window size."""
    win = syn.window()
    cx, cy = 192, d.CANVAS_TOP + 282  # left seat's avatar on 8-max
    cv2.circle(win, (cx, cy), 20, (255, 255, 255), -1)
    frame = syn.desktop(3024, 1964)
    syn.place(frame, win, 100, 80, scale, chrome)
    (table,) = _find(frame)
    canvas = cv2.cvtColor(d.normalize(frame, table), cv2.COLOR_BGR2GRAY)
    ys, xs = np.nonzero(canvas > 200)
    assert (xs.mean(), ys.mean()) == (pytest.approx(cx, abs=2), pytest.approx(cy - d.CANVAS_TOP, abs=2))
