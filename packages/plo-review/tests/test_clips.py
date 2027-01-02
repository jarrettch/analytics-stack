"""Choosing hands to clip and merging their windows (cutting needs ffmpeg and a recording)."""

import shutil
import subprocess

import numpy as np
import pytest

from plo_review import cli, clips
from plo_review.video import Video


def hand(table, start, end, pot=1.0, problems=(), all_in=False, review=None):
    h = {
        "table_name": table,
        "start_ts": start,
        "end_ts": end,
        "pots": [{"amount": pot}],
        "actions": [{"all_in": all_in}],
        "flags": {"problems": list(problems), "low_confidence": bool(problems)},
    }
    if review:
        h["review"] = review
    return h


def test_flagged_all_in_big_and_noted_hands_are_picked():
    hands = [
        hand("A", 0, 10, pot=0.5),
        hand("A", 20, 30, pot=0.5, problems=["x"]),
        hand("A", 40, 50, pot=0.5, all_in=True),
        hand("A", 60, 70, pot=9.0),
        hand("A", 80, 90, pot=0.5, review={"note": "n"}),
    ]
    picked = clips.pick(hands, top=1)
    assert [h["start_ts"] for h in picked] == [20, 40, 60, 80]
    assert len(clips.pick(hands, every=True)) == 5


def test_overlapping_hands_on_other_tables_share_a_clip():
    hands = [hand("A", 10, 40), hand("B", 30, 60), hand("A", 100, 120)]
    got = clips.windows(hands, duration=121)
    assert [(w.start, w.end, w.hands) for w in got] == [
        (8.0, 64.0, ["A@10.00", "B@30.00"]),
        (98.0, 121, ["A@100.00"]),
    ]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_clip_starts_on_the_keyframe_it_records(tmp_path):
    """A keyframe at 1.933333 s: given as 1.933 the copy starts on the one before."""
    video, out = tmp_path / "v.mp4", tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=15:duration=6",
         "-g", "29", "-pix_fmt", "yuv420p", str(video)],
        check=True,
    )  # fmt: skip
    first = clips.keyframe_at_or_before(video, 2.5)
    assert first == pytest.approx(29 / 15, abs=1e-5)
    clips.cut(video, first, 4.0, out)
    with Video(video) as whole, Video(out) as clip:
        got = clip.frame_at(0).astype(int)
        off = {t: float(np.abs(whole.frame_at(t).astype(int) - got).mean()) for t in (0.0, first)}
    assert off[first] < off[0.0]


def test_a_folder_is_not_a_recording(tmp_path, monkeypatch):
    monkeypatch.setenv("PLO_REVIEW_VIDEO_DIRS", str(tmp_path))
    assert cli._find_video("", None) is None and cli._find_video("", str(tmp_path)) is None
    (tmp_path / "a.mp4").touch()
    assert cli._find_video("a.mp4", None) == tmp_path / "a.mp4"
