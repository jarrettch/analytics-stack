"""Read a table's title bar: game type, stakes and table name.

Example: "Ring Game (PLO5) | 0.01/0.02 CHIPS | PLO55390"
         "Ring Game (PLO5) | 0.05/0.10/0.20 (0.05) CHIPS | PLO55550"

Apple Vision reads the "|" separators as "|", "I", "l" or "1", and a "1" can
merge into the stakes that follow ("| 0.05" -> "10.05").
"""

import re
from dataclasses import dataclass

import cv2
import numpy as np

from .detect import CONTROLS_GAP, Table


def _title_regex(glued_one: bool) -> re.Pattern[str]:
    # Separator before the stakes. With `glued_one`, a "1" directly before the
    # stakes is taken as the separator ("10.05/0.10" -> "0.05/0.10"); without,
    # it belongs to the stakes ("15.00/30.00").
    sep = r"(?:[|Il]\s*|1\s*)?" if glued_one else r"(?:[|Il]\s*|1\s+)?"
    return re.compile(
        r"\((?P<game>[A-Z0-9 ]+?)\)\s*" + sep +
        # Decimals required: a dropped "." must fail the parse, not read 0.20 as 20.
        r"(?P<stakes>\d+\.\d+(?:/\d+\.\d+)+)"
        r"(?:\s*\((?P<ante>\d+\.\d+)\))?"
        r"\s*CHIPS\s*[|1Il]?\s*"
        r"(?P<name>[A-Z]{2,6}\d{4,7})\s*$"
    )


# Literal reading first; the glued-"1" reading only if that gives impossible stakes.
_TITLES = (_title_regex(glued_one=False), _title_regex(glued_one=True))


@dataclass(frozen=True)
class TitleInfo:
    raw: str
    game: str  # e.g. "PLO5"
    blinds: tuple[float, ...]  # (sb, bb) or (sb, bb, third) as shown
    ante: float | None
    name: str  # e.g. "PLO55390"

    @property
    def is_plo5(self) -> bool:
        return self.game == "PLO5"


def parse_title(text: str) -> TitleInfo | None:
    """Parse OCR'd title text; None if it doesn't fit the expected format."""
    for regex in _TITLES:
        match = regex.search(text.strip())
        if not match:
            continue
        blinds = tuple(float(v) for v in match["stakes"].split("/"))
        if any(b <= 0 for b in blinds) or list(blinds) != sorted(blinds):
            continue
        ante = float(match["ante"]) if match["ante"] else None
        return TitleInfo(raw=text, game=match["game"].strip(), blinds=blinds, ante=ante, name=match["name"])
    return None


def title_crop(frame: np.ndarray, table: Table) -> np.ndarray:
    """Title text region (right of the logo, left of the window controls), at 2x canonical scale."""
    x, y, _, h = table.title_bar
    s = table.c
    fh, fw = frame.shape[:2]
    right = min(x + round(760 * s), table.close_x - round(CONTROLS_GAP * s), fw)
    crop = frame[max(y, 0) : min(y + h, fh), max(x + round(40 * s), 0) : right]
    if crop.size == 0:  # title bar outside the frame
        return crop
    return cv2.resize(crop, None, fx=2 / s, fy=2 / s, interpolation=cv2.INTER_CUBIC)


def read_title(frame: np.ndarray, table: Table) -> tuple[str, TitleInfo | None]:
    """(raw OCR text, parsed title). The lobby window has the same title-bar
    chrome as a table; its title ("ClubWPT Gold | Poker Training") doesn't parse."""
    from ocrmac import ocrmac  # macOS only; optional dependency
    from PIL import Image

    crop = title_crop(frame, table)
    if crop.size == 0:
        return "", None
    crop = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    lines = ocrmac.OCR(Image.fromarray(crop), recognition_level="accurate", language_preference=["en-US"]).recognize()
    text = " ".join(line for line, _, _ in lines)
    return text, parse_title(text)
