import pytest

from plo_review.title import parse_title


@pytest.mark.parametrize(
    ("text", "game", "blinds", "ante", "name"),
    [
        ("Ring Game (PLO5) | 0.01/0.02 CHIPS | PLO55902", "PLO5", (0.01, 0.02), None, "PLO55902"),
        ("Ring Game (PLO5) | 0.01/0.02 CHIPS 1 PLO54861", "PLO5", (0.01, 0.02), None, "PLO54861"),
        ("Ring Game (PLO5) | 0.01/0.02 CHIPS I PLO56053", "PLO5", (0.01, 0.02), None, "PLO56053"),
        # separator read as "1" and merged into the stakes
        ("Ring Game (PLO5) 10.05/0.10/0.20 (0.05) CHIPS I PLO55550", "PLO5", (0.05, 0.10, 0.20), 0.05, "PLO55550"),
        # two blinds plus an ante, as listed in the lobby
        ("Ring Game (PLO5) | 0.05/0.10(0.02) CHIPS | PLO56614", "PLO5", (0.05, 0.10), 0.02, "PLO56614"),
        # separator dropped: a leading "1" belongs to the stakes
        ("Ring Game (PLO5) 15.00/30.00 CHIPS | PLO55902", "PLO5", (15.0, 30.0), None, "PLO55902"),
        ("Ring Game (PLO5) 10.00/20.00 CHIPS | PLO55902", "PLO5", (10.0, 20.0), None, "PLO55902"),
        ("Ring Game (PLO5) 11.00/2.00 CHIPS | PLO55902", "PLO5", (1.0, 2.0), None, "PLO55902"),
        # hypothetical: no NL footage yet, so the real NL title format is unverified
        ("Ring Game (NLH) | 0.05/0.10 CHIPS | NLH12345", "NLH", (0.05, 0.10), None, "NLH12345"),
    ],
)
def test_parses_real_ocr_output(text, game, blinds, ante, name):
    info = parse_title(text)
    assert info is not None
    assert (info.game, info.blinds, info.ante, info.name) == (game, blinds, ante, name)


@pytest.mark.parametrize(
    "text",
    [
        # low-resolution reads from the 1108x720 sessions
        "Ring Geme (PLOS) 10.0%.0.02 CHP31 PLO64741",
        "Ring Game (PLOE) 10.010.02 CHIPS | PLOS4829",
        "",
        # dropped decimal point must not read 0.20 as 20
        "Ring Game (PLO5) | 0.05/0.10/020 (0.05) CHIPS | PLO55550",
    ],
)
def test_rejects_garbage(text):
    assert parse_title(text) is None


def test_rejects_small_blind_above_big_blind():
    assert parse_title("Ring Game (PLO5) | 0.02/0.01 CHIPS | PLO55902") is None


def test_plo5_flag():
    assert parse_title("Ring Game (PLO5) | 0.01/0.02 CHIPS | PLO55902").is_plo5
    assert not parse_title("Ring Game (NLH) | 0.05/0.10 CHIPS | NLH12345").is_plo5


def test_title_crop_outside_frame_is_empty():
    import numpy as np

    from plo_review.detect import Table
    from plo_review.title import title_crop

    frame = np.zeros((500, 800, 3), np.uint8)
    assert title_crop(frame, Table(x=900, y=-100, scale=1.0, score=1.0)).size == 0


def test_title_crop_stops_before_the_title_bar_icons_on_a_narrow_window():
    """Laptop windows: big title bar (2.0x), smaller canvas (1.34x), so ~675
    title-bar px wide. Icons start ~175 px left of the close button; the crop
    must end before them so OCR doesn't append icon glyphs after the name."""
    import numpy as np

    from plo_review.detect import Table
    from plo_review.title import title_crop

    t = Table(x=100, y=50, scale=1.34, score=1.0, chrome=2.0)
    crop = title_crop(np.zeros((1964, 3024, 3), np.uint8), t)
    crop_right = 40 + crop.shape[1] / 2  # canonical title-bar px from the window's left edge
    icons_start = (t.close_x - t.x) / t.c - 175
    assert crop_right < icons_start
    assert crop_right > 440  # still room for "0.05/0.10/0.20 (0.05) CHIPS | PLO55550"
