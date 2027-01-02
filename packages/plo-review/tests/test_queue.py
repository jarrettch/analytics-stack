"""The review queue: which dropped reads are listed, and how answers apply."""

from plo_review import queue


def row(t, roi, value, agreement=1.0, track=1):
    return {"t": t, "since": t - 0.3, "track": track, "roi": roi, "value": value, "agreement": agreement, "reads": 3}


ROWS = [
    {"t": 0.0, "track": 1, "event": "opened", "table": "PLO1", "game": "PLO5", "blinds": [0.01, 0.02]},
    row(12.0, "seat2.bet", None, 0.0),  # inside the flagged hand
    row(14.0, "seat3.stack", "4.79", 0.33),  # inside, votes disagreed
    row(15.0, "seat3.name", None, 0.0),  # names aren't queued
    row(16.0, "seat4.stack", "2.10"),  # a clean read
    row(40.0, "seat2.bet", None, 0.0),  # inside a clean hand
]
HANDS = [
    {"table_name": "PLO1", "start_ts": 10.0, "end_ts": 30.0, "flags": {"problems": ["pots shown but not explained: 1.00"]}},
    {"table_name": "PLO1", "start_ts": 35.0, "end_ts": 50.0, "flags": {"problems": []}},
]


def test_dropped_reads_in_flagged_hands_are_queued():
    got = queue.items(ROWS, HANDS, {})
    assert [i.key for i in got] == ["1/seat2.bet@12.000", "1/seat3.stack@14.000"]
    assert got[0].hand == "PLO1@10.00" and got[0].problems == ["pots shown but not explained: 1.00"]


def test_answered_reads_stay_listed_after_their_hand_reconciles():
    clean = [{**h, "flags": {"problems": []}} for h in HANDS]
    got = queue.items(ROWS, clean, {"1/seat3.stack@14.000": {"value": "4.79"}})
    assert [(i.key, i.hand) for i in got] == [("1/seat3.stack@14.000", "PLO1@10.00")]


def test_answers_replace_reads_and_cant_tell_leaves_them_dropped():
    answers = {
        "1/seat2.bet@12.000": {"value": "0.36"},
        "1/seat3.stack@14.000": {"value": None},
        "9/pot@1.000": {"value": "1.00"},
    }
    rows, unmatched = queue.apply(ROWS, answers)
    assert unmatched == ["9/pot@1.000"]
    assert rows[1]["value"] == "0.36" and rows[1]["agreement"] == 1.0 and rows[1]["answered"]
    assert rows[2] == ROWS[2]
    assert ROWS[1]["value"] is None  # the cache rows themselves are untouched
