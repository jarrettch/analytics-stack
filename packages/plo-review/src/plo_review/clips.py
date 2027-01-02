"""Short clips of the hands worth keeping, cut from a session recording.

`plo-review clips RECORDING` cuts the hands that are flagged, have an all-in,
have one of the biggest pots, or have a note or correction (or every hand,
with `--all`) into `<review dir>/clips/<recording>/`, with `index.json`
saying which hands each clip holds. The recordings run to gigabytes; the
clips are what's left to review once one is gone. This never deletes the
recording: that's for the person reviewing to decide, after checking the
clips (and never for a recording with expected results, which the tests
re-read).

Cuts are `ffmpeg -c copy`, so nothing is re-encoded, but a copy can only
start on a keyframe. Each clip starts on the keyframe at or before its
window, found with `ffprobe`, and records that keyframe's time as
`first_frame_ts`: a time `t` in the recording is `t - first_frame_ts` in the
clip. Hands on different tables overlap in time, so overlapping windows are
cut as one clip.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

LEAD = 2.0  # seconds before a hand's first sign
TAIL = 4.0  # seconds after its end, for the payout and shown cards
JOIN = 3.0  # windows this close are cut as one clip
TOP_POTS = 10
KEYFRAME_SEARCH = (10.0, 60.0)  # seconds to look back for a keyframe, then wider


@dataclass
class Window:
    start: float
    end: float
    hands: list[str] = field(default_factory=list)


def hand_key(hand: dict) -> str:
    return f"{hand['table_name']}@{hand['start_ts']:.2f}"


def pick(hands: list[dict], every: bool = False, top: int = TOP_POTS) -> list[dict]:
    """The hands worth a clip."""
    if every:
        return list(hands)
    size = {id(h): sum(p["amount"] for p in h["pots"]) for h in hands}
    biggest = {id(h) for h in sorted(hands, key=lambda h: -size[id(h)])[:top] if size[id(h)] > 0}
    return [
        h
        for h in hands
        if h["flags"]["problems"]
        or h["flags"].get("low_confidence")
        or any(a["all_in"] for a in h["actions"])
        or id(h) in biggest
        or h.get("review")
    ]


def windows(hands: list[dict], duration: float | None = None) -> list[Window]:
    """Each hand's window, padded, with overlapping or near ones merged."""
    spans = sorted(
        (max(0.0, h["start_ts"] - LEAD), h["end_ts"] + TAIL if duration is None else min(duration, h["end_ts"] + TAIL), hand_key(h))
        for h in hands
    )
    out: list[Window] = []
    for start, end, key in spans:
        if out and start <= out[-1].end + JOIN:
            out[-1].end = max(out[-1].end, end)
            out[-1].hands.append(key)
        else:
            out.append(Window(start, end, [key]))
    return out


def keyframe_at_or_before(video: Path, t: float) -> float:
    """The time of the last video keyframe at or before `t`."""
    for back in KEYFRAME_SEARCH:
        lo = max(0.0, t - back)
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
                "-show_entries", "frame=pts_time", "-of", "csv=p=0",
                "-read_intervals", f"{lo}%{t + 0.05}", str(video),
            ],
            capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip
        times = [float(x) for x in out.split() if x.strip() and float(x) <= t + 1e-3]
        if times:
            return max(times)
        if lo == 0.0:
            break
    return 0.0


def cut(video: Path, start: float, end: float, out: Path) -> None:
    """Stream-copies [start, end) of `video` to `out`; `start` should be a keyframe.

    Its time is given to the microsecond: rounded to the millisecond it can fall
    just before the keyframe, and the copy then starts on the one before that."""
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y", "-ss", f"{start:.6f}", "-i", str(video),
            "-t", f"{end - start:.3f}", "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
            "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", str(out),
        ],
        check=True,
    )  # fmt: skip


def duration_of(video: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return float(out.strip())


def make(video: Path, hands: list[dict], out_dir: Path, every: bool = False, top: int = TOP_POTS) -> dict:
    """Cuts the clips and writes `index.json`; returns the index. Clips from
    an earlier run are replaced."""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("clips need ffmpeg and ffprobe (brew install ffmpeg)")
    chosen = pick(hands, every, top)
    duration = duration_of(video)
    part = out_dir.with_name(out_dir.name + ".part")
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True)
    clips = []
    for n, w in enumerate(windows(chosen, duration), 1):
        first = keyframe_at_or_before(video, w.start)
        name = f"clip-{n:03d}.mp4"
        cut(video, first, w.end, part / name)
        clips.append(
            {
                "file": name,
                "first_frame_ts": round(first, 3),
                "end_ts": round(w.end, 3),
                "hands": w.hands,
                "bytes": (part / name).stat().st_size,
            }
        )
    index = {"source": video.name, "source_bytes": video.stat().st_size, "hands_clipped": len(chosen), "clips": clips}
    (part / "index.json").write_text(json.dumps(index, indent=1) + "\n")
    shutil.rmtree(out_dir, ignore_errors=True)
    part.rename(out_dir)
    return index
