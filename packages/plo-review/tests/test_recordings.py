"""Hands rebuilt from real recordings against results checked by eye.

The expected results live beside the caches (`<assets>/../expected/<recording>.json`),
outside the repo like the footage. Without them these tests are skipped."""

import json

import pytest

from plo_review import hands, reads

EXPECTED = reads.cache_dir().parent / "expected"
CHIPS = ("BET", "CALL", "RAISE")


def _cases():
    for path in sorted(EXPECTED.glob("*.json")) if EXPECTED.is_dir() else []:
        if path.name.endswith(".showdowns.json"):
            continue
        cache = reads.cache_dir() / f"{path.stem}.jsonl"
        for want in json.loads(path.read_text())["hands"]:
            yield pytest.param(cache, want, id=f"{path.stem} {want['table']} {want['start']}")


CASES = list(_cases())
_built: dict = {}


def _hands(cache):
    if cache not in _built:
        _built[cache] = hands.build(reads.load(cache))
    return _built[cache]


def _money(d):
    return {int(k): round(v * 100) for k, v in d.items()}


@pytest.mark.skipif(not CASES, reason="no expected results beside the caches")
@pytest.mark.parametrize("cache, want", CASES)
def test_hand_matches_what_was_checked_by_eye(cache, want):
    if not cache.exists():
        pytest.skip(f"no cache {cache.name}")
    found = [h for h in _hands(cache) if h.table == want["table"] and abs(h.start - want["start"]) <= 1.0]
    assert found, f"no hand starting near {want['start']}"
    h = found[0]
    got = [(a.street, a.seat, a.type, a.to_amount) for a in h.actions if a.type != "POST_ANTE"]
    for street, seat, kind, *rest in want["actions"]:
        amount = rest[0] if rest and rest[0] is not None else None
        match = [g for g in got if g[:3] == (street, seat, kind) and (amount is None or g[3] == round(amount * 100))]
        assert match, f"missing {street} seat {seat} {kind} {amount or ''}"
    for street in {a[0] for a in want["actions"]}:  # chips go in in this order
        wanted = [(a[1], a[2], round(a[3] * 100)) for a in want["actions"] if a[0] == street and a[2] in CHIPS]
        shown = [(g[1], g[2], g[3]) for g in got if g[0] == street and g[2] in CHIPS]
        assert [x for x in shown if x in wanted] == wanted, street
    for street, seat, kind in want.get("absent", []):
        assert not [g for g in got if g[:3] == (street, seat, kind)], f"unexpected {street} seat {seat} {kind}"
    if "board" in want:
        assert h.board == want["board"]
    if "dealt" in want:
        assert sorted(h.stack_start) == want["dealt"]
    for seat, v in _money(want.get("stack_start", {})).items():
        assert h.stack_start.get(seat) == v, f"seat {seat} start"
    if "pot" in want:
        assert sum(p.amount for p in h.pots) == round(want["pot"] * 100)
    assert h.won == _money(want.get("won", {}))
    assert h.returned == _money(want.get("uncalled", {})) or "uncalled" not in want
    if "rake" in want:
        assert h.rake == round(want["rake"] * 100)
    assert h.hero_net == round(want["hero_net"] * 100)


SHOWDOWNS = sorted(EXPECTED.glob("*.showdowns.json")) if EXPECTED.is_dir() else []
SHOWN_READ = 0.9  # share of shown cards that must be read; none may be wrong


@pytest.mark.skipif(not SHOWDOWNS, reason="no showdowns checked by eye beside the caches")
@pytest.mark.parametrize("path", SHOWDOWNS, ids=lambda p: p.name)
def test_showdown_cards_match_what_was_read_by_eye(path):
    cache = reads.cache_dir() / f"{path.name.removesuffix('.showdowns.json')}.jsonl"
    if not cache.exists():
        pytest.skip(f"no cache {cache.name}")
    built = _hands(cache)
    read = wrong = total = 0
    problems = []
    for want in json.loads(path.read_text()):
        # Listed by start; a hand found to start earlier contains that time.
        found = [h for h in built if h.table == want["table"] and h.start <= want["start_ts"] + 1.0 < h.end + 1.0]
        assert found, f"no hand at {want['table']} {want['start_ts']}"
        h = max(found, key=lambda h: h.start)
        for seat, cards in want["showdown"].items():
            got = h.shown.get(int(seat), [None] * 5)
            for slot, (w, g) in enumerate(zip(cards, got, strict=True)):
                total += 1
                if g is not None:
                    read += 1
                    if g != w:
                        wrong += 1
                        problems.append(f"{want['table']} {want['start_ts']} seat {seat} slot {slot}: {g} not {w}")
    assert not wrong, problems
    assert read >= SHOWN_READ * total, f"read {read} of {total}"
