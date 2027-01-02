"""The corrections overlay, on hands as `hands.to_json` writes them."""

import json

from plo_review import corrections


def act(street, seat, kind, amount=0.0, to_amount=None, all_in=False):
    to = amount if to_amount is None else to_amount
    return {"street": street, "seat": seat, "type": kind, "amount": amount, "to_amount": to, "all_in": all_in, "ts": 0.0, "inferred": False}


def fix(h, i, to_amount):
    """An overlay entry's fix for action `i`, as the review page writes it."""
    a = h["actions"][i]
    return {"to_amount": to_amount, "street": a["street"], "seat": a["seat"], "type": a["type"], "was": a["to_amount"]}


def hand(start=100.0):
    """Seat 3 bets 1.00 on the flop, hero calls; seat 3 wins 3.10 of 3.20 (0.10 rake)."""
    return {
        "table_name": "PLO1",
        "start_ts": start,
        "seats": [
            {"seat": 0, "name": None, "stack_start": 10.0, "stack_end": 8.4},
            {"seat": 3, "name": "x", "stack_start": 10.0, "stack_end": 11.5},
        ],
        "hero": {"seat": 0, "cards": ["Ah", "Kh", "7c", "6d", "2s"]},
        "showdown": {"3": ["9c", "9d", "8s", "5c", "3d"]},
        "board": ["9s", "4s", "2h", "5s", "Kd"],
        "actions": [
            act("preflop", 3, "POST_BB", 0.10),
            act("preflop", 0, "CALL", 0.10),
            act("preflop", 3, "RAISE", 0.50, 0.60),
            act("preflop", 0, "CALL", 0.50, 0.60),
            act("flop", 3, "BET", 1.00),
            act("flop", 0, "CALL", 1.00),
        ],
        "pots": [{"amount": 3.20, "eligible_seats": [0, 3], "winners": [3]}],
        "won": {"3": 3.10},
        "uncalled": {},
        "rake": 0.10,
        "result": {"hero_net": -1.60},
        "flags": {"incomplete": False, "problems": ["paid 3.10 from a pot of 3.30"], "low_confidence": True},
    }


def test_cards_are_replaced_and_listed():
    h = hand()
    orphans = corrections.apply([h], {"PLO1@100.00": {"board": ["9s", "4s", "2h", "5s", "Kc"], "note": "river is a club"}})
    assert orphans == [] and h["board"][-1] == "Kc"
    assert h["review"] == {"key": "PLO1@100.00", "corrected": ["board 9s 4s 2h 5s Kd -> 9s 4s 2h 5s Kc"], "note": "river is a club"}
    assert h["flags"]["problems"]  # a correction alone doesn't clear the flags


def test_an_amount_fix_rederives_the_street_the_pots_and_the_result():
    h = hand()
    # The preflop raise was to 0.70, not 0.60; hero's call matched it.
    corrections.apply([h], {"PLO1@100.00": {"actions": {"2": fix(h, 2, 0.70), "3": fix(h, 3, 0.70)}, "won": {"3": 3.30}}})
    amounts = [a["amount"] for a in h["actions"]]
    assert amounts == [0.10, 0.10, 0.60, 0.60, 1.00, 1.00]
    assert h["pots"] == [{"amount": 3.40, "eligible_seats": [0, 3], "winners": [3]}]
    assert h["rake"] == 0.10 and h["result"]["hero_net"] == -1.70
    assert [s["stack_end"] for s in h["seats"]] == [8.30, 11.60]


def test_a_returned_bet_follows_its_corrected_amount():
    """Hero's river bet was 1.00, read as 10.00; seat 3 folds and it comes back."""
    h = hand()
    h["actions"] += [act("river", 0, "BET", 10.0), act("river", 3, "FOLD")]
    h |= {"uncalled": {"0": 10.0}, "won": {"0": 3.10}, "pots": [{"amount": 3.20, "eligible_seats": [0], "winners": [0]}]}
    h["result"]["hero_net"] = 1.50
    h["seats"][0]["stack_start"] = 20.0
    corrections.apply([h], {"PLO1@100.00": {"actions": {"6": fix(h, 6, 1.00)}}})
    assert h["uncalled"] == {"0": 1.00} and h["rake"] == 0.10 and h["result"]["hero_net"] == 1.50
    assert h["pots"] == [{"amount": 3.20, "eligible_seats": [0], "winners": [0]}]


def test_a_payout_fix_moves_the_pot_to_who_was_paid():
    h = hand()
    corrections.apply([h], {"PLO1@100.00": {"won": {"3": 0, "0": 3.10}}})
    assert h["pots"][0]["winners"] == [0] and h["won"] == {"0": 3.10} and h["result"]["hero_net"] == 1.50


def test_a_fix_is_not_applied_to_another_action():
    """An answered read adds a call before the action that was fixed."""
    h = hand()
    entry = {"actions": {"4": fix(h, 4, 1.20)}}
    h["actions"].insert(3, act("preflop", 5, "CALL", 0.60))
    before = json.loads(json.dumps(h["actions"]))
    corrections.apply([h], {"PLO1@100.00": entry})
    assert h["actions"] == before and h["review"]["corrected"] == []
    assert h["review"]["skipped"][0].startswith("flop seat 3 bet -> 1.20")


def test_an_all_in_follows_the_corrected_amount():
    h = hand()
    corrections.apply([h], {"PLO1@100.00": {"actions": {"4": fix(h, 4, 9.40), "5": fix(h, 5, 9.40)}, "won": {"3": 19.90}}})
    assert [a["all_in"] for a in h["actions"]] == [False] * 4 + [True, True]


def test_corrections_that_leave_the_hand_impossible_are_flagged():
    h = hand()
    h["flags"]["problems"], h["flags"]["low_confidence"] = [], False
    corrections.apply([h], {"PLO1@100.00": {"hero": ["9c", "Kh", "7c", "6d", "2s"]}})  # seat 3 showed the 9c
    assert h["flags"]["problems"] == ["the same card twice"] and h["flags"]["low_confidence"]
    h = hand()
    corrections.apply([h], {"PLO1@100.00": {"actions": {"4": fix(h, 4, 2.00)}}})  # the call wasn't fixed with the bet
    assert "flop: seat 0's call to 1.00 doesn't fit a bet of 2.00" in h["flags"]["problems"]


def test_checked_clears_the_problems_and_keeps_them():
    h = hand()
    corrections.apply([h], {"PLO1@100.00": {"checked": True}})
    assert h["flags"]["problems"] == [] and not h["flags"]["low_confidence"]
    assert h["review"]["checked"] and h["review"]["cleared"] == ["paid 3.10 from a pot of 3.30"]


def test_an_entry_follows_its_hand_when_a_rebuild_moves_the_start():
    near, far = hand(101.2), hand(140.0)
    orphans = corrections.apply([far, near], {"PLO1@100.00": {"note": "n"}, "PLO1@200.00": {"note": "gone"}})
    assert near["review"]["note"] == "n" and "review" not in far
    assert orphans == ["PLO1@200.00"]


def test_bad_values_are_skipped_and_listed():
    h = hand()
    entry = {"hero": ["Ah", "Kh", "7c", "6d"], "board": ["Zz"], "actions": {"2": {"to_amount": "x"}}, "won": {"3": "x"}}
    corrections.apply([h], {"PLO1@100.00": entry})
    assert h["hero"]["cards"] == ["Ah", "Kh", "7c", "6d", "2s"] and h["board"][0] == "9s"
    assert h["review"]["corrected"] == [] and len(h["review"]["skipped"]) == 4


def test_the_file_is_read_from_the_corrections_folder(tmp_path):
    path = corrections.path_for(tmp_path, "2026-12-25 14-11-22")
    assert corrections.load(path) == {}
    path.parent.mkdir()
    path.write_text(json.dumps({"hands": {"PLO1@100.00": {"note": "x"}}}))
    assert corrections.load(path) == {"PLO1@100.00": {"note": "x"}}
