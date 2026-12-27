import pytest

from plo_review import text


@pytest.mark.parametrize(
    "raw, name",
    [
        ("NimbleStorm6.. /", "NimbleStorm6.."),  # plate border read as "/"
        ("NimbleStorm6..:", "NimbleStorm6.."),
        ("| C17 Utah Moo..", "C17 Utah Moo.."),
        ("Hjehu11", "Hjehu11"),
        ("  ", None),
    ],
)
def test_clean_name(raw, name):
    assert text.clean_name(raw) == name


@pytest.mark.parametrize(
    "raw, action",
    [
        ("CHECK", "CHECK"),
        ("B8", "BB"),
        ("sitting 0ut", "SITTING OUT"),
        ("ALL IN", "ALL-IN"),
        ("RAlSE", "RAISE"),
        ("", None),
        ("STRADDLE", "STRADDLE"),
        ("hello", "?HELLO"),  # unknown text is surfaced, not dropped
    ],
)
def test_snap_action(raw, action):
    assert text.snap_action(raw) == action
