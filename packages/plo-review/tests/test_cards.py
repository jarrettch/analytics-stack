"""Card reading on synthetic cards.

The real rank templates are crops of the client and stay outside the repo, so
these tests draw their own glyphs with OpenCV's font and build templates from
them the same way: a tight greyscale crop of a white rank on a card background.
"""

import cv2
import numpy as np
import pytest

from plo_review import cards
from plo_review.detect import CANVAS_H, CANVAS_W
from plo_review.seatmap import BOARD_RANKS, HERO_RANKS

FELT = (40, 34, 30)
# BGR backgrounds near the measured medians (HSV: spade S<32, heart hue ~175,
# club hue ~65, diamond hue ~105).
BACKGROUNDS = {"s": (85, 85, 85), "h": (70, 60, 190), "c": (70, 150, 50), "d": (170, 120, 50)}
GLYPH_W, GLYPH_H = 22, 30


def _glyph(rank: str, background=(85, 85, 85)) -> np.ndarray:
    """A white rank on a card background, cropped to GLYPH_W x GLYPH_H."""
    img = np.full((GLYPH_H, GLYPH_W, 3), background, np.uint8)
    text = "10" if rank == "T" else rank
    scale = 0.55 if rank == "T" else 0.9
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_DUPLEX, scale, 2)
    cv2.putText(img, text, ((GLYPH_W - tw) // 2, (GLYPH_H + th) // 2), cv2.FONT_HERSHEY_DUPLEX, scale, (255, 255, 255), 2)
    return img


@pytest.fixture(scope="module")
def templates() -> cards.RankTemplates:
    return cards.RankTemplates({r: cv2.cvtColor(_glyph(r), cv2.COLOR_BGR2GRAY) for r in cards.RANKS})


def _canvas() -> np.ndarray:
    return np.full((CANVAS_H, CANVAS_W, 3), FELT, np.uint8)


def _place(canvas, box, rank, suit, dx=4, dy=2, angle=0.0, dim=1.0) -> None:
    """A card whose rank glyph sits (dx, dy) into the rank box, optionally tilted and dimmed."""
    x, y, _, _ = box
    card = np.full((90, 64, 3), BACKGROUNDS[suit], np.uint8)
    card[4 : 4 + GLYPH_H, 4 : 4 + GLYPH_W] = _glyph(rank, BACKGROUNDS[suit])
    if angle:
        m = cv2.getRotationMatrix2D((4 + GLYPH_W / 2, 4 + GLYPH_H / 2), angle, 1.0)
        card = cv2.warpAffine(card, m, (64, 90), borderMode=cv2.BORDER_REPLICATE)
    card = np.clip(card.astype(np.float32) * dim, 0, 255).astype(np.uint8)
    canvas[y + dy - 4 : y + dy - 4 + 90, x + dx - 4 : x + dx - 4 + 64] = card


@pytest.mark.parametrize("rank", list(cards.RANKS))
@pytest.mark.parametrize("suit", list(cards.SUITS))
def test_reads_every_card_on_the_board(templates, rank, suit):
    canvas = _canvas()
    _place(canvas, BOARD_RANKS[2], rank, suit)
    read = cards.read_board(canvas, templates)[2]
    assert read.card == rank + suit and read.confident and not read.dimmed


def test_empty_board_slots_read_as_no_card(templates):
    assert cards.read_board(_canvas(), templates) == [None] * 5


@pytest.mark.parametrize("dx, dy", [(-3, -4), (9, 5), (0, 0)])
def test_tolerates_a_glyph_off_its_box(templates, dx, dy):
    """The 0.896x recording lands 1-3 px off; the glyph starts ~4 px into the box."""
    canvas = _canvas()
    _place(canvas, BOARD_RANKS[0], "Q", "d", dx=dx, dy=dy)
    assert cards.read_board(canvas, templates)[0].card == "Qd"


@pytest.mark.parametrize("suit", list(cards.SUITS))
def test_dimmed_card_keeps_rank_and_suit(templates, suit):
    """Folded hero cards and losing board cards at showdown are drawn at ~35% brightness."""
    canvas = _canvas()
    _place(canvas, BOARD_RANKS[4], "7", suit, dim=0.35)
    read = cards.read_board(canvas, templates)[4]
    assert read.card == "7" + suit and read.dimmed


@pytest.mark.parametrize("slot", range(5))
def test_reads_tilted_hero_cards_at_their_angle(templates, slot):
    canvas = _canvas()
    _place(canvas, HERO_RANKS[slot], "K", "h", angle=cards.HERO_ANGLES[slot])
    read = cards.read_hero(canvas, templates)[slot]
    assert read.card == "Kh"


def test_tilted_card_scores_higher_with_the_rotated_template(templates):
    canvas = _canvas()
    _place(canvas, HERO_RANKS[0], "8", "c", angle=cards.HERO_ANGLES[0])
    tilted = cards.read_card(canvas, HERO_RANKS[0], templates, cards.HERO_ANGLES[0], cards.HERO_SEARCH)
    upright = cards.read_card(canvas, HERO_RANKS[0], templates, 0, cards.HERO_SEARCH)
    assert tilted.score > (upright.score if upright else 0)


@pytest.mark.parametrize(
    "hue, sat, suit",
    [(0, 20, "s"), (110, 40, "s"), (176, 140, "h"), (3, 140, "h"), (65, 170, "c"), (105, 175, "d"), (145, 150, None)],
)
def test_suit_from_background(hue, sat, suit):
    assert cards.suit_of(hue, sat) == suit


def test_red_background_split_across_the_hue_wrap_is_a_heart():
    """Red sits at both ends of OpenCV's 0-180 hue; a plain median of 2 and 178 would say 90 (diamond)."""
    pixels = np.array([[2, 150, 180]] * 50 + [[178, 150, 180]] * 50, np.uint8)
    assert cards.background_suit(pixels) == "h"


def test_background_suit_ignores_a_strip_of_the_next_card():
    """Hero rank boxes overlap the next card by 1-5 px: a minority of other-coloured pixels."""
    pixels = np.array([[105, 175, 160]] * 80 + [[65, 170, 150]] * 20, np.uint8)
    assert cards.background_suit(pixels) == "d"


def _read(card: str | None, margin: float = 0.3) -> cards.CardRead | None:
    if card is None:
        return None
    return cards.CardRead(card[0], card[1], 0.95, "2", 0.95 - margin, False)


def test_vote_takes_the_most_common_reading():
    v = cards.vote([_read("Ah")] * 8 + [_read("Ad")] + [None])
    assert (v.card, v.agreement, v.frames, v.confident) == ("Ah", 0.8, 10, True)


def test_unsure_reads_lower_agreement_without_voting():
    v = cards.vote([_read("Ah")] * 3 + [_read("Kh", margin=0.01)] * 5)
    assert v.card == "Ah" and v.agreement == 3 / 8 and not v.confident


def test_vote_of_nothing():
    assert cards.vote([]) == cards.Vote(None, 0.0, 0)


def test_duplicates_flag_every_slot_holding_a_repeated_card():
    assert cards.duplicates(["Ah", "Kd", None, "Ah", "2c", None]) == {0, 3}
    assert cards.duplicates(["Ah", "Kd", None, None]) == set()


def test_faint_ghost_with_no_contrast_is_no_card(templates):
    """A near-flat patch can still correlate well; real dimmed cards keep >= 0.23 of the contrast."""
    canvas = _canvas()
    _place(canvas, BOARD_RANKS[3], "9", "s", dim=0.04)
    assert cards.read_board(canvas, templates)[3] is None


@pytest.mark.parametrize("slot", [1, 3])
def test_empty_hero_slot_does_not_read_its_neighbours_rank(templates, slot):
    """Mid-deal: only the middle card has landed. At HERO_SEARCH a neighbour's glyph
    doesn't fit in the window anyway; with wider slack the own-column rule must hold."""
    canvas = _canvas()
    _place(canvas, HERO_RANKS[2], "J", "c")
    wide = (30, cards.HERO_SEARCH[1])
    assert cards.read_card(canvas, HERO_RANKS[2], templates, 0, wide).card == "Jc"
    assert cards.read_card(canvas, HERO_RANKS[slot], templates, 0, cards.HERO_SEARCH) is None
    assert cards.read_card(canvas, HERO_RANKS[slot], templates, 0, wide) is None


def test_reads_with_a_single_template():
    one = cards.RankTemplates({"A": cv2.cvtColor(_glyph("A"), cv2.COLOR_BGR2GRAY)})
    canvas = _canvas()
    _place(canvas, BOARD_RANKS[0], "A", "s")
    read = cards.read_board(canvas, one)[0]
    assert (read.card, read.runner_up, read.runner_up_score) == ("As", "", 0.0)


def test_an_eight_is_not_a_rival_to_a_ten():
    """The "0" of a 10 nearly matches an 8, which left clear tens unsure."""
    ten = np.full((30, 24), 85, np.uint8)
    cv2.rectangle(ten, (3, 3), (6, 26), 255, -1)
    cv2.rectangle(ten, (11, 4), (20, 25), 255, 3)
    zero = ten[:, 8:].copy()  # stands in for an 8: exactly the 10's second digit
    other = np.full((30, 16), 85, np.uint8)
    cv2.line(other, (2, 3), (13, 26), 255, 3)
    canvas = _canvas()
    x, y, _, _ = BOARD_RANKS[0]
    canvas[y - 4 : y + 60, x - 4 : x + 50] = 85
    canvas[y + 2 : y + 32, x + 1 : x + 25] = ten[..., None]
    read = cards.read_card(canvas, BOARD_RANKS[0], cards.RankTemplates({"T": ten, "8": zero, "7": other}))
    assert read.rank == "T" and read.runner_up == "7" and read.confident


def _shown_fan(canvas, box, hand, dim=1.0) -> None:
    """Five cards fanned left to right as at a showdown, each later card over
    the one before, its glyph scaled and tilted as SHOWN_SLOTS expects."""
    x, y, _, _ = box
    for (dx, variants), card in zip(cards.SHOWN_SLOTS, hand.split(), strict=True):
        scale, angle = variants[0]
        face = np.full((90, 64, 3), BACKGROUNDS[card[1]], np.uint8)
        face[4 : 4 + GLYPH_H, 4 : 4 + GLYPH_W] = _glyph(card[0], BACKGROUNDS[card[1]])
        face = cv2.resize(face, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        h, w = face.shape[:2]
        m = cv2.getRotationMatrix2D((3 + GLYPH_W * scale / 2, 3 + GLYPH_H * scale / 2), angle, 1.0)
        face = cv2.warpAffine(face, m, (w, h), borderMode=cv2.BORDER_REPLICATE)
        face = np.clip(face.astype(np.float32) * dim, 0, 255).astype(np.uint8)
        canvas[y + 2 : y + 2 + h, x + dx + 2 : x + dx + 2 + w] = face


@pytest.mark.parametrize("hand", ["As Kd Qc Th 2s", "Tc 9h 9d 5c 4s", "Kh Kc 7d 6s 3h"])
def test_reads_a_hand_shown_at_showdown(templates, hand):
    from plo_review import seatmap

    box = seatmap.load("8max").seats[6].shown_cards
    canvas = _canvas()
    _shown_fan(canvas, box, hand)
    reads = cards.read_shown(canvas, box, templates)
    # Scores, not margins: OpenCV's font draws 5 and 8 alike at this size (margin
    # 0.05); on footage all 22 shown 5s read with a clear margin.
    assert [r.card for r in reads] == hand.split() and all(r.score >= cards.MIN_SCORE for r in reads)


def test_no_hand_shown_reads_nothing(templates):
    from plo_review import seatmap

    seat = seatmap.load("8max").seats[6]
    canvas = _canvas()
    x, y, w, h = seat.card_backs
    canvas[y : y + h, x : x + w] = (60, 40, 120)  # card backs: a plain pattern, no glyph
    cv2.rectangle(canvas, (x + 3, y + 3), (x + w - 3, y + h - 3), (90, 70, 160), 2)
    assert sum(r is not None and r.confident for r in cards.read_shown(canvas, seat.shown_cards, templates)) < 3

