"""The frame-reads cache's per-region change-and-vote logic."""

import numpy as np
import pytest

from plo_review import reads


def _frame(value: int, noise: float = 0.0, seed: int = 0) -> np.ndarray:
    """A 10x20 region: background 40 with a block whose brightness encodes the picture."""
    g = np.full((10, 20), 40.0, np.float32)
    g[2:8, 4:16] = value
    if noise:
        g += np.random.default_rng(seed).uniform(-noise, noise, g.shape).astype(np.float32)
    return g


def _run(watch, frames, values, colours=None):
    """Feed frames at 15 fps; `values[i]` is what a read of frame i returns."""
    rows, reads_made = [], []
    for i, (g, v) in enumerate(zip(frames, values, strict=True)):

        def read(v=v, i=i):
            reads_made.append(i)
            return v

        colour = colours[i] if colours else (0.0, 0.0, 0.0)
        row = watch.step(i / 15, g, colour, read)
        if row:
            rows.append((i, row))
    return rows, reads_made


def test_reads_after_settling_and_votes():
    frames = [_frame(200)] * 8
    rows, made = _run(reads._Watch(), frames, ["A"] * 8)
    assert made == [1, 2, 3]  # still for SETTLE frames, then VOTES reads
    assert rows == [(3, {"since": 0.0, "value": "A", "agreement": 1.0, "reads": 3})]


def test_nothing_is_read_while_the_region_moves():
    frames = [_frame(200), _frame(100), _frame(200), _frame(100)] + [_frame(220)] * 6
    rows, made = _run(reads._Watch(), frames, ["X"] * 4 + ["B"] * 6)
    assert min(made) >= 5 and rows[0][1]["value"] == "B"


def test_codec_noise_is_not_a_change():
    """A keyframe shifts every pixel a little to a new noise pattern that then
    holds; no pixel moves by PIXEL_STEP, so nothing is re-read."""
    frames = [_frame(200, noise=6, seed=1)] * 5 + [_frame(200, noise=6, seed=2)] * 6
    rows, made = _run(reads._Watch(), frames, ["A"] * 11)
    assert made == [1, 2, 3] and len(rows) == 1


def test_change_is_reread_and_dated_from_when_it_started():
    frames = [_frame(200)] * 5 + [_frame(90)] + [_frame(90)] * 5
    rows, _ = _run(reads._Watch(), frames, ["A"] * 5 + ["B"] * 6)
    assert [r["value"] for _, r in rows] == ["A", "B"]
    assert rows[1][1]["since"] == round(5 / 15, 3)


def test_a_tint_fading_is_reread_though_grey_barely_moves():
    """The win animation's blue wash over a dimmed 9h, read as 9d until it fades."""
    tint, clean = (60.0, 30.0, 30.0), (30.0, 30.0, 50.0)
    frames = [_frame(80)] * 11
    rows, _ = _run(reads._Watch(), frames, ["9d~"] * 5 + ["9h~"] * 6, [tint] * 5 + [clean] * 6)
    assert [r["value"] for _, r in rows] == ["9d~", "9h~"]


def test_same_value_after_a_change_writes_nothing():
    """An animation passes over a name; the name reads the same afterwards."""
    frames = [_frame(200)] * 5 + [_frame(90)] + [_frame(200)] * 2 + [_frame(120)] * 6
    rows, _ = _run(reads._Watch(), frames, ["A"] * 14)
    assert [r["value"] for _, r in rows] == ["A"]


def test_slow_fade_is_caught_against_the_reference():
    """Each frame moves pixels by less than PIXEL_STEP; together they move far."""
    frames = [_frame(200)] * 5 + [_frame(200 - 30 * k) for k in range(1, 5)] + [_frame(80)] * 6
    rows, _ = _run(reads._Watch(), frames, ["A"] * 9 + ["B"] * 6)
    assert [r["value"] for _, r in rows] == ["A", "B"]


def test_unsure_reads_lower_agreement_without_voting():
    rows, _ = _run(reads._Watch(), [_frame(200)] * 6, [None, "A", None, None, None, None])
    assert rows == [(3, {"since": 0.0, "value": "A", "agreement": 0.33, "reads": 3})]


def test_a_shaky_read_is_upgraded_when_the_same_value_reads_cleanly():
    """19.88 seen through glare (1 vote of 3), then cleanly once the glare goes."""
    frames = [_frame(200)] * 5 + [_frame(90)] * 6 + [_frame(200)] * 6
    values = [None, "19.88", None, None, None] + ["19.88"] * 12
    rows, _ = _run(reads._Watch(), frames, values)
    assert [(r["value"], r["agreement"]) for _, r in rows] == [("19.88", 0.33), ("19.88", 1.0)]


def test_a_clean_read_is_not_rewritten_by_a_shaky_one():
    frames = [_frame(200)] * 5 + [_frame(90)] * 6
    rows, _ = _run(reads._Watch(), frames, ["A"] * 5 + [None, None, "A", None, None, None])
    assert [r["agreement"] for _, r in rows] == [1.0]


def test_template_match_needs_contrast_as_well_as_shape():
    """Normalized correlation scores a faint copy of the template 1.0."""
    rng = np.random.default_rng(0)
    template = rng.integers(0, 255, (20, 40, 3)).astype(np.uint8)
    read = reads._template_present(template, (10, 10, 40, 20), reads.BACKS_SCORE)
    for strength, expected in ((1.0, "yes"), (0.4, "yes"), (0.05, "no")):
        canvas = np.full((40, 60, 3), 60, np.uint8)
        canvas[10:30, 10:50] = 60 + template * strength * 0.7
        assert read(canvas) == expected, strength


def test_first_row_describes_the_recording(tmp_path, monkeypatch):
    import cv2

    path = tmp_path / "clip.mp4"
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 15, (64, 48))
    for _ in range(30):
        out.write(np.zeros((48, 64, 3), np.uint8))
    out.release()
    blank = np.zeros((4, 4, 3), np.uint8)
    monkeypatch.setattr(reads.assets, "load_image", lambda name: blank)
    monkeypatch.setattr(reads.cards, "load_templates", dict)
    monkeypatch.setattr(reads.seatmap, "all_maps", list)
    meta = next(iter(reads.build(path)))
    assert (meta["event"], meta["video"], meta["fps"], meta["duration"]) == ("meta", "clip.mp4", 15.0, 2.0)


def test_a_vote_does_not_span_a_hidden_stretch():
    watch, g, made = reads._Watch(), _frame(200), []
    for t in (0.0, 0.1, 0.2):  # two of three votes, then the table is hidden
        assert watch.step(t, g, (0.0, 0.0, 0.0), lambda: made.append(1) or "A") is None
    assert len(watch.votes) == 2
    watch.resume()
    rows = [watch.step(10 + i / 10, g, (0.0, 0.0, 0.0), lambda: "B") for i in range(4)]
    (row,) = [r for r in rows if r]
    assert (row["value"], row["agreement"], row["since"]) == ("B", 1.0, 10.0)


def test_a_run_stopped_part_way_leaves_the_old_cache(tmp_path):
    path = tmp_path / "rec.jsonl"
    reads.write(iter([{"event": "meta"}]), path)

    def stopped():
        yield {"t": 1.0}
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        reads.write(stopped(), path)
    assert reads.load(path) == [{"event": "meta"}]
