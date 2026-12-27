"""Chip amounts: locating the number beside the chip, and checking Vision's reads.

Vision itself is stubbed: these tests cover what's ours (where the number is,
what Vision is shown, how its text is checked), not Apple's OCR.
"""

import cv2
import numpy as np
import pytest

from plo_review import numbers

PLATE = (38, 30, 28)  # BGR, dark plate
CHIP = (150, 160, 30)  # BGR teal: OpenCV hue ~85
BOX = (0, 0, 120, 20)


def _plate(dim: float = 1.0, chip_at: int = 6, digits_at: int = 22, digits: str = "12.86", label: bool = True) -> np.ndarray:
    img = np.full((20, 120, 3), PLATE, np.uint8)
    cv2.circle(img, (chip_at + 5, 10), 5, CHIP, -1)
    cv2.putText(img, digits, (digits_at, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (235, 235, 235), 1)
    if label:  # small caps, shorter than the digits, 3 px after them
        (w, _), _ = cv2.getTextSize(digits, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
        cv2.putText(img, "CHIPS", (digits_at + w + 3, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.28, (235, 235, 235), 1)
    return np.clip(img.astype(np.float32) * dim, 0, 255).astype(np.uint8)


class _Stub:
    def __init__(self, reply: str):
        self.reply, self.images = reply, []

    def __call__(self, image: np.ndarray) -> str:
        self.images.append(image)
        return self.reply


def test_no_chip_means_no_amount():
    img = np.full((20, 120, 3), PLATE, np.uint8)
    cv2.putText(img, "12.86", (22, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (235, 235, 235), 1)
    assert numbers.read_amount(img, BOX, "stack", ocr=_Stub("12.86 CHIPS 12.86 CHIPS")) is None


def test_both_copies_agreeing_is_confident():
    r = numbers.read_amount(_plate(), BOX, "stack", ocr=_Stub("12.86 CHIPS 12.86 CHIPS"))
    assert (r.text, r.confident, r.value, r.dimmed) == ("12.86", True, 12.86, False)


def test_copies_disagreeing_is_unsure():
    """A lone 6 read upside down as 9 in one copy."""
    r = numbers.read_amount(_plate(digits="6"), BOX, "stack", ocr=_Stub("6 CHIPS 9 CHIPS"))
    assert not r.confident and r.value is None


def test_one_copy_missing_is_unsure():
    assert not numbers.read_amount(_plate(), BOX, "stack", ocr=_Stub("12.86 CHIPS")).confident


@pytest.mark.parametrize(
    "kind, reply, text",
    [
        ("stack", "1,98 CHIPS 1,98 CHIPS", "1.98"),
        ("stack", "O CHIPS O CHIPS", "0"),
        ("stack", "4 CH1PS 4 CHIPS", "4"),
        ("stack", "4.88 CHPS 4.88 CHPS", "4.88"),  # Vision drops the I below ~0.8x
        ("stack", "95.84 CHIP 95.84 CHIP", "95.84"),  # or the S
        ("pot", "POT: 3 P0T 3", "3"),
        ("bet", "0.05 0.05", "0.05"),
    ],
)
def test_lookalikes_and_label_spellings(kind, reply, text):
    label = kind == "stack"
    img = _plate(label=label) if kind != "pot" else _plate(label=False)
    r = numbers.read_amount(img, BOX, kind, ocr=_Stub(reply))
    assert (r.text, r.confident) == (text, True)


@pytest.mark.parametrize("reply", ["12.8 CHIPS 12.8 CHIPS", "1.2.3 CHIPS 1.2.3 CHIPS", "CHIPS CHIPS"])
def test_malformed_amounts_are_unsure(reply):
    assert not numbers.read_amount(_plate(), BOX, "stack", ocr=_Stub(reply)).confident


def test_vision_is_shown_the_crop_twice_upscaled():
    stub = _Stub("12.86 CHIPS 12.86 CHIPS")
    numbers.read_amount(_plate(), BOX, "stack", ocr=stub)
    (image,) = stub.images
    assert image.shape[0] == 20 * numbers.UPSCALE  # the whole plate row, label kept
    assert image.shape[1] == (2 * 120 + 3 * 20) * numbers.UPSCALE


def test_chip_is_painted_over_so_vision_cannot_read_it_as_a_zero():
    crop = numbers.number_crop(_plate(), BOX, keep_label=True)
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    assert numbers._chip(hsv) is None


def test_label_before_the_chip_is_closed_up_to_the_number():
    """With the chip's gap left in, Vision reads "POT: 0" as just "POT:"."""
    img = _plate(chip_at=45, digits_at=62, digits="0", label=False)
    cv2.putText(img, "POT:", (2, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (235, 235, 235), 1)
    crop = numbers.number_crop(img, BOX, keep_label=True)
    ink = np.nonzero(numbers._text_mask(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)).any(axis=0))[0]
    assert int(np.diff(ink).max()) - 1 <= max(numbers.LABEL_GAP, 6)  # no gap wider than between letters
    assert crop.shape[1] < img.shape[1] - 10


def test_bet_crop_holds_only_the_number_on_the_plate_side():
    """A left-plate bet: amount left of the chip; nothing right of the chip counts."""
    img = _plate(chip_at=70, digits_at=30, digits="0.05", label=False)
    cv2.putText(img, "9", (100, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (235, 235, 235), 1)
    crop = numbers.number_crop(img, BOX, side="left")
    assert crop is not None and 25 <= crop.shape[1] <= 45  # "0.05" plus 5 px padding each side


def test_run_stops_at_the_small_caps_label():
    text = np.zeros((16, 60), bool)
    text[2:13, 5:11] = True  # digit
    text[2:13, 12:18] = True  # digit
    text[11:13, 19:21] = True  # decimal point
    text[2:13, 22:28] = True  # digit
    text[6:13, 31:36] = True  # "C" of CHIPS: 7 px tall, 3 px after
    assert numbers._run(text, 0, 1) == (5, 28)


def test_run_reads_leftwards_for_a_left_plate_bet():
    text = np.zeros((16, 60), bool)
    text[2:13, 30:36] = True
    text[2:13, 38:44] = True
    assert numbers._run(text, 50, -1) == (30, 44)


def test_dimmed_plate_is_read_brightened_and_flagged():
    """A plate drawn at ~0.55 brightness (seen on a player sitting out)."""
    canvas = np.zeros((60, 200, 3), np.uint8)
    canvas[30:50, 40:160] = _plate(dim=0.55)
    r = numbers.read_amount(canvas, (40, 30, 120, 20), "stack", ocr=_Stub("5.78 CHIPS 5.78 CHIPS"))
    assert (r.text, r.confident, r.dimmed) == ("5.78", True, True)
