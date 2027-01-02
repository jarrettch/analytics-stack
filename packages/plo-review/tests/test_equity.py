"""The equity pass, on hands as `hands.to_json` writes them. A fake engine
stands in for plo-engine except in the last test."""

import json

import pytest

from plo_review import equity

HERO_CARDS = ["Ah", "Kh", "7c", "6d", "2s"]
SEAT3 = ["9c", "9d", "8s", "5c", "3d"]
SEAT5 = ["Qs", "Qd", "Jc", "Tc", "4h"]
BOARD = ["9s", "4s", "2h", "5s", "Kd"]


def act(street, seat, kind, amount=0.0, all_in=False):
    return {"street": street, "seat": seat, "type": kind, "amount": amount, "all_in": all_in}


def hand(actions, pots, won, hero_net, rake=0.0, shown=None, board=BOARD, uncalled=None, **flags):
    return {
        "hero": {"seat": 0, "cards": HERO_CARDS},
        "showdown": {"3": SEAT3} if shown is None else shown,
        "board": board,
        "actions": actions,
        "pots": pots,
        "won": won,
        "uncalled": uncalled or {},
        "rake": rake,
        "result": {"hero_net": hero_net},
        "flags": {"incomplete": False, "problems": [], **flags},
    }


class Fake:
    """Answers each request with fixed shares, and keeps the requests."""

    def __init__(self, shares_by_board):
        self.shares_by_board, self.requests = shares_by_board, []

    def __call__(self, requests):
        self.requests += requests
        return [self.answer(r) for r in requests]

    def answer(self, r):
        if "ranged" in r:
            return {"known": [0.4] * len(r["hands"]), "ranged": 0.6, "std_error": [0.003] * len(r["hands"]), "trials": 20_000}
        return {"shares": self.shares_by_board[r["board"]], "runouts": 1}


def heads_up_flop_all_in(**kw):
    """Hero shoves the flop for 0.90 more and seat 3 calls; seat 3 wins 1.90 of 2.00."""
    actions = [
        act("preflop", 3, "POST_BB", 0.10),
        act("preflop", 0, "CALL", 0.10),
        act("preflop", 3, "CHECK"),
        act("flop", 0, "BET", 0.90, all_in=True),
        act("flop", 3, "CALL", 0.90),
    ]
    pots = [{"amount": 2.0, "eligible_seats": [0, 3], "winners": [3]}]
    return hand(actions, pots, {"3": 1.90}, hero_net=-1.0, rake=0.10, **kw)


def test_a_flop_all_in_is_valued_at_the_flop():
    h = heads_up_flop_all_in()
    fake = Fake({"": [[0.5, 0.5]], "9s4s2h": [[0.7, 0.3]], "9s4s2h5s": [[1.0, 0.0]], "9s4s2h5sKd": [[1.0, 0.0]]})
    equity.annotate([h], fake)
    all_in = [r for r in fake.requests if "pots" in r]
    assert all_in == [{"hands": ["".join(HERO_CARDS), "".join(SEAT3)], "board": "9s4s2h", "pots": [[0, 1]]}]
    e = h["equity"]
    assert e["all_in"] == [{"street": "flop", "pot": 2.0, "equity": {"0": 0.7, "3": 0.3}, "hero_won": 0.0, "hero_ev": 1.33}]
    assert e["hero_ev_net"] == pytest.approx(-1.0 + 1.33)
    assert set(e["by_street"]) == {"preflop", "flop", "turn", "river"}


def test_each_side_pot_freezes_on_its_own_street():
    """Seat 5 is all-in for less on the flop; seat 3 shoves the turn and hero calls."""
    actions = [
        act("preflop", 5, "POST_BB", 0.10),
        act("preflop", 0, "CALL", 0.10),
        act("preflop", 3, "CALL", 0.10),
        act("preflop", 5, "CHECK"),
        act("flop", 5, "BET", 0.40, all_in=True),
        act("flop", 0, "CALL", 0.40),
        act("flop", 3, "CALL", 0.40),
        act("turn", 3, "BET", 1.00, all_in=True),
        act("turn", 0, "CALL", 1.00),
    ]
    pots = [
        {"amount": 1.50, "eligible_seats": [0, 3, 5], "winners": [5]},
        {"amount": 2.00, "eligible_seats": [0, 3], "winners": [0]},
    ]
    shown = {"3": SEAT3, "5": SEAT5}
    h = hand(actions, pots, {"5": 1.40, "0": 2.00}, hero_net=0.50, rake=0.10, shown=shown)
    fake = Fake({"": [[0.4, 0.3, 0.3]], "9s4s2h": [[0.5, 0.2, 0.3]], "9s4s2h5s": [[0.6, 0.4]], "9s4s2h5sKd": [[1, 0, 0]]})
    equity.annotate([h], fake)
    pots_asked = [(r["board"], r["pots"]) for r in fake.requests if "pots" in r]
    assert pots_asked == [("9s4s2h", [[0, 1, 2]]), ("9s4s2h5s", [[0, 1]])]
    got = {p["street"]: (p["hero_won"], p["hero_ev"]) for p in h["equity"]["all_in"]}
    # The rake came out of the main pot (1.50 paid 1.40), so the side pot paid all 2.00.
    assert got == {"flop": (0.0, 0.70), "turn": (2.00, 1.20)}
    assert h["equity"]["hero_ev_net"] == pytest.approx(0.50 + 0.70 - 0.0 + 1.20 - 2.00)


def test_a_river_all_in_is_the_result():
    actions = [
        act("preflop", 3, "POST_BB", 0.10),
        act("preflop", 0, "CALL", 0.10),
        act("river", 0, "BET", 0.90, all_in=True),
        act("river", 3, "CALL", 0.90),
    ]
    pots = [{"amount": 2.0, "eligible_seats": [0, 3], "winners": [0]}]
    h = hand(actions, pots, {"0": 2.0}, hero_net=1.0)
    equity.annotate([h], Fake({k: [[1.0, 0.0]] for k in ("", "9s4s2h", "9s4s2h5s", "9s4s2h5sKd")}))
    assert h["equity"]["all_in"] == [] and h["equity"]["hero_ev_net"] == 1.0


def test_an_all_in_against_unseen_cards_is_not_valued():
    h = heads_up_flop_all_in(shown={})
    equity.annotate([h], Fake({}))
    assert h["equity"] == {
        "by_street": {},
        "all_in": [],
        "hero_ev_net": -1.0,
        "all_in_skipped": "someone in the pot didn't show their cards",
    }


def test_a_hand_partly_off_screen_is_not_valued():
    h = heads_up_flop_all_in(incomplete=True)
    equity.annotate([h], Fake({k: [[0.5, 0.5]] for k in ("", "9s4s2h", "9s4s2h5s", "9s4s2h5sKd")}))
    assert h["equity"]["all_in"] == [] and h["equity"]["all_in_skipped"] == "part of the hand wasn't on screen"


def test_others_all_in_after_hero_folds_needs_nothing():
    actions = [
        act("preflop", 3, "POST_BB", 0.10),
        act("preflop", 5, "CALL", 0.10),
        act("preflop", 0, "FOLD"),
        act("flop", 3, "BET", 0.90, all_in=True),
        act("flop", 5, "CALL", 0.90),
    ]
    pots = [{"amount": 2.0, "eligible_seats": [3, 5], "winners": [5]}]
    h = hand(actions, pots, {"5": 2.0}, hero_net=0.0, shown={"3": SEAT3, "5": SEAT5})
    fake = Fake({"": [[0.3, 0.3, 0.4]], **{k: [[0.5, 0.5]] for k in ("9s4s2h", "9s4s2h5s", "9s4s2h5sKd")}})
    equity.annotate([h], fake)
    assert "all_in_skipped" not in h["equity"] and h["equity"]["all_in"] == []
    # Preflop is among all three (hero folded then); from the flop, the two left.
    assert list(h["equity"]["by_street"]["preflop"]) == ["0", "3", "5"]
    assert list(h["equity"]["by_street"]["flop"]) == ["3", "5"]


def test_the_session_line_adds_up_hands_with_a_known_result():
    a, b = heads_up_flop_all_in(), heads_up_flop_all_in()
    b["result"]["hero_net"] = None
    equity.annotate([a, b], Fake({k: [[0.7, 0.3]] for k in ("", "9s4s2h", "9s4s2h5s", "9s4s2h5sKd")}))
    assert equity.ev_line([a, b]) == {"hands": 1, "all_in_pots": 1, "hero_net": -1.0, "hero_ev_net": 0.33}


def test_the_engine_answers_and_remembers(tmp_path):
    binary = equity.find_engine()
    if binary is None:
        pytest.skip("plo-engine's equity command isn't built (cargo build --release --bin equity)")
    memo = tmp_path / "equity.jsonl"
    request = {"hands": ["AhKh7c6d2s", "9c9d8s5c3d"], "board": "9s4h2h5s"}
    first = equity.engine(binary, memo)([request, request])
    assert first[0] == first[1] and first[0]["runouts"] == 38
    assert first[0]["shares"][0][0] == pytest.approx(11 / 38)  # the plo-engine test's river count
    again = equity.engine(tmp_path / "missing", memo)([request])  # answered from the memo, not the binary
    assert again == [first[0]]


def test_unseen_opponents_get_a_range_but_never_the_all_in_line():
    """Hero's flop shove is called by an opponent who mucks: equity against
    r50 goes to the replayer, the all-in is left at its result."""
    h = heads_up_flop_all_in(shown={})
    fake = Fake({})
    equity.annotate([h], fake, ranking="2026.11.27/pass1.csv")
    asked = [r for r in fake.requests if "ranged" in r]
    assert [(r["board"], r["ranged"], r["range"]) for r in asked] == [
        ("", 1, 0.5),
        ("9s4s2h", 1, 0.5),
        ("9s4s2h5s", 1, 0.5),
        ("9s4s2h5sKd", 1, 0.5),
    ]
    e = h["equity"]
    assert e["vs_range"]["label"] == "unfiltered preflop range" and e["vs_range"]["range"] == "r50"
    assert e["vs_range"]["by_street"]["flop"] == {"hero": 0.4, "std_error": 0.003, "known": {}, "ranged": 1}
    assert e["all_in"] == [] and e["hero_ev_net"] == -1.0


def test_more_unseen_opponents_than_a_range_deals_are_capped():
    actions = [act("preflop", s, "POST_ANTE", 0.01) for s in range(8)] + [act("preflop", 0, "CHECK")]
    pots = [{"amount": 0.08, "eligible_seats": list(range(8)), "winners": [0]}]
    h = hand(actions, pots, {"0": 0.08}, hero_net=0.07, shown={}, board=[])
    fake = Fake({})
    equity.annotate([h], fake, ranking="2026.11.27/pass1.csv")
    assert fake.requests[0]["ranged"] == 5
    assert h["equity"]["vs_range"]["by_street"]["preflop"]["unseen"] == 7


def test_no_range_equity_without_heros_cards():
    h = heads_up_flop_all_in(shown={})
    h["hero"]["cards"] = [None] * 5
    fake = Fake({})
    equity.annotate([h], fake, ranking="2026.11.27/pass1.csv")
    assert fake.requests == [] and "vs_range" not in h["equity"]


def test_no_ranking_means_no_range_equity():
    h = heads_up_flop_all_in(shown={})
    equity.annotate([h], Fake({}))
    assert "vs_range" not in h["equity"]


def test_the_engine_deals_from_the_trainer_ranking(tmp_path):
    binary, ranking = equity.find_engine(), equity.find_ranking()
    if binary is None or ranking is None:
        pytest.skip("needs plo-engine's equity command and the trainer's pass1.csv")
    request = {"hands": ["AhKh7c6d2s"], "board": "9s4h2h", "ranged": 2, "range": 0.5, "trials": 4000, "seed": 1}
    [answer] = equity.engine(binary, tmp_path / "memo.jsonl", ranking)([request])
    assert answer["trials"] == 4000
    assert answer["known"][0] + answer["ranged"] == pytest.approx(1.0)
    assert 0 < answer["std_error"][0] < 0.02


def _three_way_all_in(fold_street):
    """Seat 5 is all-in preflop; hero and seat 3 call, and seat 3 folds later."""
    actions = [
        act("preflop", 3, "POST_BB", 0.10),
        act("preflop", 5, "RAISE", 1.00, all_in=True),
        act("preflop", 0, "CALL", 1.00),
        act("preflop", 3, "CALL", 0.90),
        act(fold_street, 0, "BET", 2.00),
        act(fold_street, 3, "FOLD"),
    ]
    pots = [{"amount": 3.00, "eligible_seats": [0, 5], "winners": [5]}]
    return hand(actions, pots, {"5": 3.00}, hero_net=-1.0, shown={"5": SEAT5}, uncalled={"0": 2.00})


def test_a_pot_waits_for_the_last_player_who_called_into_it_to_fold():
    h = _three_way_all_in("flop")
    fake = Fake({"": [[0.5, 0.5]], "9s4s2h": [[0.6, 0.4]], "9s4s2h5s": [[0.7, 0.3]], "9s4s2h5sKd": [[1, 0]]})
    equity.annotate([h], fake)
    assert [(p["street"], p["hero_ev"]) for p in h["equity"]["all_in"]] == [("flop", 1.80)]
    # Folding on the river leaves nothing to chance: the pot is what it paid.
    h = _three_way_all_in("river")
    equity.annotate([h], Fake({k: [[1, 0]] for k in ("", "9s4s2h", "9s4s2h5s", "9s4s2h5sKd")}))
    assert h["equity"]["all_in"] == [] and h["equity"]["hero_ev_net"] == -1.0


def test_an_unread_board_card_is_not_skipped_over():
    h = heads_up_flop_all_in(board=["9s", None, "2h", "5s", "Kd"])
    fake = Fake({"": [[0.5, 0.5]]})
    equity.annotate([h], fake)
    assert [r["board"] for r in fake.requests] == [""]
    assert h["equity"]["all_in_skipped"] == "a board card wasn't read"


def test_a_pot_without_a_known_winner_is_not_valued():
    h = heads_up_flop_all_in()
    h["pots"][0]["winners"] = []
    equity.annotate([h], Fake({k: [[0.5, 0.5]] for k in ("", "9s4s2h", "9s4s2h5s", "9s4s2h5sKd")}))
    assert h["equity"]["all_in"] == [] and h["equity"]["all_in_skipped"] == "it isn't known who won each pot"


def test_payouts_that_fit_many_splits_fall_back_to_the_pots_sizes():
    pots = [{"amount": a, "eligible_seats": w, "winners": w} for a, w in ((1.0, [0, 1]), (8.0, [0]), (0.5, [1]))]
    assert equity._paid_by_pot({"pots": pots, "won": {"0": 8.5, "1": 1.0}, "rake": 0}) == [100, 800, 50]


def test_a_cut_off_line_in_the_answers_file_is_passed_over(tmp_path):
    request = {"hands": ["AhKh7c6d2s", "9c9d8s5c3d"], "board": "9s4h2h5s"}
    memo = tmp_path / "equity.jsonl"
    memo.write_text(json.dumps({"key": equity._key(request), "answer": {"runouts": 38}}) + '\n\n{"key": "cut')
    assert equity.engine(tmp_path / "missing", memo)([request]) == [{"runouts": 38}]
