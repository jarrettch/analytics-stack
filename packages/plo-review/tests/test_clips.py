"""Choosing hands to clip and merging their windows (cutting needs ffmpeg and a recording)."""

from plo_review import clips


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
