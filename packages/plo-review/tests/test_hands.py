"""Hand reconstruction from frame-reads cache rows (no video, no OCR)."""

import json
from collections import Counter

import pytest

from plo_review import hands

SEATS = 4
HOLE = ["As", "Kd", "Qh", "7c", "2s"]


class Cache:
    """Writes cache rows the way `reads.build` does: a row per value change."""

    def __init__(self, stacks, ante=0.02, blinds=(0.05, 0.10), button=3):
        self.rows, self.now = [], {}
        self.stack = [round(s * 100) for s in stacks]
        self.ante, self.blinds, self.pot = round(ante * 100), [round(b * 100) for b in blinds], 0
        self.button = button
        self.event(0, "opened", table="PLO1", game="PLO5", blinds=list(blinds), ante=ante)
        self.event(0, "seat map", map="6max")
        self.put(0, f"seat{button}.button", "yes")
        for s in range(len(stacks)):
            self.put(0, f"seat{s}.stack", self.money(self.stack[s]))

    @staticmethod
    def money(c):
        return str(c // 100) if c % 100 == 0 else f"{c / 100:.2f}"

    def event(self, t, kind, **more):
        self.rows.append({"t": t, "track": 1, "event": kind, **more})

    def put(self, t, roi, value):
        if self.now.get(roi) != value:
            self.now[roi] = value
            self.rows.append({"t": t, "since": t, "track": 1, "roi": roi, "value": value, "agreement": 1.0, "reads": 3})

    def chips(self, t, seat, amount, label=None, stack_at=None):
        """`seat` puts in `amount` dollars; the stack may show it late."""
        c = round(amount * 100)
        self.stack[seat] -= c
        self.pot += c
        self.put(t, "pot", self.money(self.pot))
        if label:
            self.put(t, f"seat{seat}.action", label)
        self.put(stack_at or t, f"seat{seat}.stack", self.money(self.stack[seat]))

    def deal(self, t, seats=range(SEATS), sb=True, hero=True):
        """A new hand: button moves, antes, blinds, cards."""
        n = len(self.stack)
        self.put(t, f"seat{self.button}.button", "no")
        self.button = (self.button + 1) % n
        for i in range(5):
            self.put(t, f"board{i}", "none")
            self.put(t, f"hero{i}", "none")
        self.pot = 0
        self.put(t, "pot", "0")
        self.put(t + 0.2, f"seat{self.button}.button", "yes")
        for s in seats:
            self.stack[s] -= self.ante
            self.pot += self.ante
            self.put(t, f"seat{s}.stack", self.money(self.stack[s]))
        left = [s for k in range(1, n + 1) if (s := (self.button + k) % n) in seats]
        for label, blind, s in zip(("SB", "BB"), self.blinds, left, strict=False):
            if label == "BB" or sb:
                self.chips(t + 0.6, s, blind / 100, label)
                self.put(t + 0.7, f"seat{s}.bet", self.money(blind))
        for s in seats:
            if s:
                self.put(t + 1.5, f"seat{s}.backs", "yes")
        for s in left:
            self.put(t + 4, f"seat{s}.action", "none")
        if hero:
            for i, c in enumerate(HOLE):
                self.put(t + 4, f"hero{i}", c)

    def label(self, t, seat, label):
        self.put(t, f"seat{seat}.action", label)
        if label == "FOLD" and seat:
            self.put(t, f"seat{seat}.backs", "no")

    def board(self, t, *cards):
        start = {3: 0, 4: 3, 5: 4}[len(cards) if len(cards) > 2 else 0] if len(cards) == 3 else self._next()
        for s in range(len(self.stack)):
            self.put(t - 0.1, f"seat{s}.action", "none")
        for i, c in enumerate(cards, start):
            self.put(t, f"board{i}", c)

    def _next(self):
        return next(i for i in range(5) if self.now.get(f"board{i}", "none") == "none")

    def pay(self, t, seat, amount):
        self.stack[seat] += round(amount * 100)
        self.put(t, f"seat{seat}.stack", self.money(self.stack[seat]))

    def hands(self):
        return hands.build(sorted(self.rows, key=lambda r: r["t"]))


def _acts(hand, street=None):
    return [
        (a.seat, a.type, a.to_amount / 100)
        for a in hand.actions
        if a.type != "POST_ANTE" and (street is None or a.street == street)
    ]


def _simple(cache):
    """Button seat 0: seat 1 SB, seat 2 BB. Ends with seat 2 betting the flop."""
    cache.deal(10)
    cache.label(16, 3, "FOLD")
    cache.chips(18, 0, 0.35, "RAISE")
    cache.label(20, 1, "FOLD")
    cache.chips(22, 2, 0.25, "CALL")
    cache.board(24, "Ts", "5d", "3c")
    cache.chips(26, 2, 0.80, "BET")


def test_a_whole_hand():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 0.80 + 0.80)  # the uncalled bet, then 0.83 less 0.03 rake
    c.deal(36)
    h = c.hands()[0]
    assert h.problems == [] and not h.incomplete
    assert _acts(h, "preflop") == [
        (1, "POST_SB", 0.05), (2, "POST_BB", 0.10), (3, "FOLD", 0), (0, "RAISE", 0.35), (1, "FOLD", 0.05), (2, "CALL", 0.35),
    ]  # fmt: skip
    assert _acts(h, "flop") == [(2, "BET", 0.80), (0, "FOLD", 0)]
    assert (h.returned, h.won, h.rake, h.hero_net) == ({2: 80}, {2: 80}, 3, -37)
    assert (h.hero_cards, h.board, h.button) == (HOLE, ["Ts", "5d", "3c"], 0)
    assert h.stack_start == {0: 1000, 1: 2000, 2: 3000, 3: 4000}


def test_ante_hidden_by_an_automatic_top_up():
    """Hero shows 9.98 before and after: refilled to 10.00, then paid 0.02."""
    c = Cache([9.98, 20, 30, 40])
    c.stack[0] = 1000
    _simple(c)
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 1.60)
    c.deal(36)
    h = c.hands()[0]
    assert h.stack_start[0] == 1000 and h.problems == []


def test_ante_first_read_together_with_a_raise():
    """A stack still moving from the ante is first read after the raise."""
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 1.60)
    c.deal(36)
    c.rows = [r for r in c.rows if not (r.get("roi") == "seat0.stack" and r["t"] == 10)]
    c.put(18.3, "seat0.bet", "0.35")
    h = c.hands()[0]
    assert h.stack_start[0] == 1000 and h.problems == []


def test_call_whose_chips_show_after_the_next_card():
    c = Cache([10, 20, 30, 40])
    c.deal(10)
    c.label(16, 3, "FOLD")
    c.chips(18, 0, 0.35, "RAISE")
    c.label(20, 1, "FOLD")
    c.chips(23.9, 2, 0.25, stack_at=24.6)
    c.board(24, "Ts", "5d", "3c")
    c.chips(26, 2, 0.80, "BET")
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 1.60)
    c.deal(36)
    h = c.hands()[0]
    assert _acts(h, "preflop")[-1] == (2, "CALL", 0.35) and _acts(h, "flop")[0] == (2, "BET", 0.80)
    assert h.problems == []


def test_card_backs_hidden_by_a_popup_are_not_a_fold():
    c = Cache([10, 20, 30, 40])
    c.deal(10)
    c.put(16, "seat2.backs", "no")
    c.put(17, "seat2.backs", "yes")
    c.label(16, 3, "FOLD")
    c.chips(18, 0, 0.35, "RAISE")
    c.label(20, 1, "FOLD")
    c.chips(22, 2, 0.25, "CALL")
    c.board(24, "Ts", "5d", "3c")
    c.label(26, 2, "CHECK")
    h_actions = _acts(c.hands()[0], "preflop")
    assert (2, "CALL", 0.35) in h_actions and (2, "FOLD", 0.10) not in h_actions


def test_hand_without_a_small_blind():
    """The small blind left: the player after them still posts only the big blind."""
    c = Cache([10, 20, 30, 40])
    c.deal(10, sb=False)
    c.label(16, 3, "FOLD")
    c.label(18, 0, "FOLD")
    c.label(20, 1, "FOLD")
    c.pay(23, 2, 0.18)
    c.deal(30)
    h = c.hands()[0]
    assert [a for a in _acts(h) if a[1].startswith("POST")] == [(2, "POST_BB", 0.10)]
    assert h.problems == [] and h.won == {2: 18 - 10}


def test_checks_nobody_saw_are_inferred_and_marked():
    c = Cache([10, 20, 30, 40])
    c.deal(10)
    c.label(16, 3, "FOLD")
    c.chips(18, 0, 0.10, "CALL")
    c.chips(20, 1, 0.05, "CALL")
    c.board(24, "Ts", "5d", "3c")  # the big blind's check went by unseen
    h = c.hands()[0]
    (check,) = [a for a in h.actions if a.type == "CHECK" and a.street == "preflop"]
    assert (check.seat, check.inferred) == (2, True)


def _all_in_three_ways(c):
    """Seat 1 has 2.00, seat 2 has 5.00, hero covers: a main and a side pot."""
    c.deal(10)
    c.label(16, 3, "FOLD")
    c.chips(18, 0, 4.98, "RAISE")
    c.chips(20, 1, 1.93, "ALL-IN")
    c.chips(22, 2, 4.88, "ALL-IN")
    c.board(24, "Ts", "5d", "3c")
    c.board(26, "4h")
    c.board(28, "9d")


def test_side_pot_has_its_own_winner():
    c = Cache([10, 2, 5, 40])
    _all_in_three_ways(c)
    c.pay(32, 1, 5.72)  # main pot 6.02, less 0.30
    c.pay(32, 0, 6.00)
    c.deal(40)
    h = c.hands()[0]
    assert [(p.amount, p.eligible, p.winners) for p in h.pots] == [(602, [1, 2, 0], [1]), (600, [2, 0], [0])]
    assert h.rake == 30 and h.problems == []
    assert {a.street for a in h.actions} == {"preflop"}


def test_split_pot_half_seen_only_in_the_next_hand():
    c = Cache([10, 20, 30, 40])
    c.deal(10)
    c.label(16, 3, "FOLD")
    c.label(18, 0, "FOLD")
    c.chips(20, 1, 19.93, "ALL-IN")
    c.chips(22, 2, 19.88, "CALL")
    for t, cards in ((24, ("Ts", "5d", "3c")), (26, ("4h",)), (28, ("9d",))):
        c.board(t, *cards)
    c.pay(32, 2, 20)
    c.stack[1] += 2000  # seat 1's half isn't shown until the next ante
    c.deal(40)
    c.label(50, 3, "FOLD")
    h = c.hands()[0]
    assert h.won == {1: 2000, 2: 2000} and h.pots[0].winners == [1, 2] and h.problems == []


def test_missing_chips_are_reported():
    """The pot says more went in than the stacks show."""
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.put(27, "pot", "2.43")
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 1.60)
    c.deal(36)
    assert c.hands()[0].problems == ["pots shown but not explained: 2.43"]


def test_payout_larger_than_the_pot_is_reported():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 5.00)
    c.deal(36)
    assert any(p.startswith("paid 4.20 from a pot of 0.83") for p in c.hands()[0].problems)


@pytest.mark.parametrize("hidden, incomplete", [((17, 19), True), ((2, 5), False)])
def test_hidden_stretch_marks_only_the_hand_it_falls_in(hidden, incomplete):
    c = Cache([10, 20, 30, 40])
    c.event(hidden[0], "hidden")
    c.event(hidden[1], "visible")
    _simple(c)
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 1.60)
    c.deal(36)
    assert c.hands()[0].incomplete is incomplete


def test_hand_cut_off_by_the_end_of_the_recording_is_incomplete():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    (h,) = c.hands()
    assert h.incomplete


def test_hands_hero_sits_out_are_skipped():
    c = Cache([10, 20, 30, 40])
    c.deal(10, seats=[1, 2, 3], hero=False)
    c.deal(40)
    assert [round(h.start) for h in c.hands()] == [39]


def _walk(bottom_seat):
    """Hero wins the big blind unseen, then is dealt a normal hand. The name at
    the bottom during the walk is `bottom_seat`."""
    c = Cache([10, 20, 30, 40], button=1)  # button seat 2, seat 3 SB, hero BB
    c.put(0, "seat0.name", bottom_seat)
    c.deal(10, hero=False)
    for t, s in ((16, 1), (18, 2), (20, 3)):
        c.label(t, s, "FOLD")
    c.pay(22, 0, 0.23)
    c.put(27, "seat0.name", "Hero")
    c.deal(30)
    return c


def test_hands_at_a_table_hero_only_watches_are_skipped():
    assert [round(h.start) for h in _walk("Livingsign").hands()] == [29]


def test_walk_in_the_blinds_is_kept_though_heros_cards_never_showed():
    c = _walk("Hero")
    h = c.hands()[0]
    assert h.problems == ["hero cards missing"] and h.hero_net == 11


def test_win_animation_tint_does_not_change_a_card():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.put(29, "hero0", "Ad")  # As under the blue wash
    c.put(31, "hero0", "As")
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 1.60)
    c.deal(36)
    assert c.hands()[0].hero_cards == HOLE


def test_names_a_character_apart_are_one_player():
    one, two = (hands.Hand("PLO1", "6max", (5, 10), 2, t, t + 1) for t in (0, 1))
    three = hands.Hand("PLO1", "6max", (5, 10), 2, 2, 3)
    one.names, two.names, three.names = {1: "Chucklzzz"}, {1: "Chucklzzz", 2: "Hitman"}, {1: "Chuckizzz"}
    hands.canonical_names([one, two, three])
    assert three.names == {1: "Chucklzzz"} and two.names[2] == "Hitman"


def test_json_is_in_dollars(tmp_path):
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 1.60)
    c.deal(36)
    hands.write(c.hands()[:1], "2026-12-14 23-49-01.mp4", tmp_path / "h.jsonl")
    d = json.loads((tmp_path / "h.jsonl").read_text())
    assert (d["session_id"], d["table_name"], d["result"]["hero_net"], d["rake"]) == ("2026-12-14 23-49-01", "PLO1", -0.37, 0.03)
    assert d["flags"] == {"incomplete": False, "covered": False, "cards_resolved": [], "low_confidence": False, "problems": []}


# -- from the Milestone 6 review --


def _finish(c, t=36):
    c.deal(t)
    return c.hands()[0]


def test_a_lone_vote_is_not_evidence():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.rows.append(
        {"t": 27, "since": 27, "track": 1, "roi": "seat0.stack", "value": "3.63", "agreement": 0.33, "reads": 3}
    )
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 1.60)
    h = _finish(c)
    assert h.problems == [] and h.hero_net == -37


def test_hero_folds_when_their_cards_dim():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    for i, card in enumerate(HOLE):
        c.put(28, f"hero{i}", card + "~")
    c.pay(30, 2, 1.60)
    h = _finish(c)
    fold = h.actions[-1]
    assert (fold.seat, fold.type, fold.inferred, fold.t) == (0, "FOLD", False, 28) and h.problems == []


def test_cards_dimmed_for_a_while_by_a_popup_are_not_a_fold():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.put(27, "hero0", "As~")
    c.put(28, "hero0", "As")
    c.chips(29, 0, 0.80, "CALL")
    c.board(31, "4h")
    h = c.hands()[0]
    assert (0, "CALL", 0.80) in _acts(h, "flop") and not any(a[:2] == (0, "FOLD") for a in _acts(h))


def test_payout_read_before_the_last_fold():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.pay(28, 2, 1.60)
    c.label(28.1, 0, "FOLD")
    c.stack[2] += 500  # topped up, so the next hand's stack can't show the payout
    h = _finish(c)
    assert h.won == {2: 80} and h.problems == []


def test_cards_turned_over_before_the_last_call_is_read():
    c = Cache([10, 20, 30, 40])
    c.deal(10)
    c.label(16, 3, "FOLD")
    c.chips(18, 0, 0.35, "RAISE")
    c.label(20, 1, "FOLD")
    c.chips(22, 2, 0.25, "CALL")
    for t, cards in ((24, ("Ts", "5d", "3c")), (30, ("4h",)), (36, ("9d",))):
        c.board(t, *cards)
        c.label(t + 1, 2, "CHECK")
        if t < 36:
            c.label(t + 2, 0, "CHECK")
    c.chips(38, 0, 0.80, "BET")
    c.put(40, "seat2.backs", "no")
    c.chips(40.1, 2, 0.80)
    c.pay(44, 0, 2.32)  # 2.43 less 0.11
    h = _finish(c, 50)
    assert _acts(h, "river")[-1] == (2, "CALL", 0.80) and h.problems == []


def test_board_card_missing_from_the_middle_is_reported():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.chips(28, 0, 0.80, "CALL")
    c.board(30, "4h")
    c.rows = [r for r in c.rows if r.get("roi") != "board1"]
    h = c.hands()[0]
    assert h.board == ["Ts", None, "3c", "4h"] and "board card missing" in h.problems


def _three_blinds(stacks=(10, 20, 30, 40, 50)):
    """Button seat 0: seat 1 SB, seat 2 BB, seat 3 straddle."""
    c = Cache(stacks, ante=0.05, blinds=(0.05, 0.10, 0.20), button=4)
    c.deal(10, seats=range(5))
    return c


def test_straddle_acts_last_and_a_new_player_posts_the_straddle():
    c = _three_blinds()
    c.chips(10.6, 3, 0.20, "STRADDLE")
    c.chips(10.6, 4, 0.20, "POST")
    c.rows = [r for r in c.rows if r.get("roi") != "seat4.bet"]  # the amount comes from the blinds
    c.label(18, 0, "FOLD")
    c.label(20, 1, "FOLD")
    c.label(22, 2, "FOLD")
    c.label(24, 3, "CHECK")
    h = c.hands()[0]
    assert _acts(h) == [
        (1, "POST_SB", 0.05), (2, "POST_BB", 0.10), (3, "STRADDLE", 0.20), (4, "POST", 0.20),
        (4, "CHECK", 0.20), (0, "FOLD", 0), (1, "FOLD", 0.05), (2, "FOLD", 0.10), (3, "CHECK", 0.20),
    ]  # fmt: skip


def _unlabeled(c, *rois):
    """Without the blinds' labels, and without `rois`."""
    c.rows = [r for r in c.rows if r.get("value") not in ("SB", "BB") and r.get("roi") not in rois]


def test_big_blind_all_in_for_less_without_a_label():
    c = Cache([10, 20, 0.08, 40])
    c.blinds[1] = 6  # all seat 2 has left after the ante
    c.deal(10)
    _unlabeled(c)
    h = c.hands()[0]
    (bb,) = [a for a in h.actions if a.type == "POST_BB"]
    assert (bb.seat, bb.amount, bb.all_in, h.stack_start[2]) == (2, 6, True, 8)


def test_blind_whose_chips_and_label_went_unread():
    c = Cache([10, 20, 30, 40])
    c.deal(10)
    _unlabeled(c, "seat2.bet")
    h = c.hands()[0]
    assert [a for a in _acts(h) if a[1].startswith("POST")] == [(1, "POST_SB", 0.05), (2, "POST_BB", 0.10)]


def test_quick_fold_when_the_deal_left_no_mark():
    """The backs never cleared since the last hand, so only the fold itself
    says that play has begun."""
    c = Cache([10, 20, 30, 40])
    for s in (1, 2, 3):
        c.put(0, f"seat{s}.backs", "yes")
    c.deal(10)
    c.label(12.5, 3, "FOLD")
    h = c.hands()[0]
    fold = next(a for a in h.actions if a.type == "FOLD")
    assert (fold.seat, fold.t, fold.inferred) == (3, 12.5, False)


# -- from the 8-max recording (2026-12-12 17-50-07) --


def test_a_busted_players_rebuy_is_not_a_payout():
    c = Cache([10, 2, 5, 40])
    _all_in_three_ways(c)
    c.pay(32, 0, 11.42)  # hero wins both pots: 12.02 less 0.60
    c.pay(32.5, 1, 4)
    c.pay(33, 2, 4)
    h = _finish(c, 40)
    assert h.won == {0: 1142} and h.stack_end[1] == h.stack_end[2] == 0
    assert [p.winners for p in h.pots] == [[0], [0]] and h.problems == []


def test_label_read_before_the_chips_keeps_the_order_of_play():
    """Hero's ALL-IN label, then the next player's fold, then hero's stack."""
    c = Cache([10, 20, 30, 40], button=2)  # button seat 3, hero SB, seat 1 BB
    c.deal(10)
    c.label(16, 2, "FOLD")
    c.label(18, 3, "FOLD")
    c.chips(20, 0, 0.05, "CALL")
    c.label(22, 1, "CHECK")
    c.board(24, "Ts", "5d", "3c")
    c.chips(26, 0, 9.88, "ALL-IN", stack_at=26.5)
    c.label(26.2, 1, "FOLD")
    c.pay(30, 0, 10.15)  # the bet back, and 0.28 less 0.01
    h = _finish(c)
    assert _acts(h, "flop") == [(0, "BET", 9.88), (1, "FOLD", 0)] and h.problems == []


def test_blind_handed_back_before_the_deal():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.put(10.9, "pot", "0.28")
    c.put(11, "pot", "0.23")
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 1.60)
    assert _finish(c).problems == []


def test_table_open_too_briefly_to_see_a_hand_start():
    c = Cache([10, 20, 30, 40])
    c.put(5, "seat1.stack", "19.50")
    assert c.hands() == []


def test_seat_sitting_out_with_its_card_backs_up_is_not_dealt_in():
    c = Cache([10, 20, 30, 40, 50])
    c.put(0, "seat4.backs", "yes")  # left over, and never changes
    c.deal(10, seats=range(4))
    h = c.hands()[0]
    assert 4 not in h.stack_start


def test_seat_whose_backs_were_never_read_is_dealt_in_by_its_ante():
    c = Cache([10, 20, 30, 40])
    c.deal(10)
    c.rows = [r for r in c.rows if r.get("roi") != "seat3.backs"]
    c.chips(16, 0, 0.10, "CALL")
    h = c.hands()[0]
    assert 3 in h.stack_start and (3, "FOLD", 0) in _acts(h)


def test_split_pot_with_a_rebuy_and_the_other_half_seen_late():
    """Seat 1 busts and rebuys for 4.00; seat 2 and hero split. Hero's half
    shows only in the next hand."""
    c = Cache([10, 2, 5, 40])
    _all_in_three_ways(c)
    c.pay(32, 2, 6.01)
    c.pay(32.5, 1, 4)
    c.stack[0] += 601
    c.deal(40)
    c.label(50, 3, "FOLD")
    h = c.hands()[0]
    assert h.won == {2: 601, 0: 601} and h.stack_end[1] == 0 and h.problems == []


def test_new_player_posting_without_a_readable_label():
    c = _three_blinds()
    c.chips(10.6, 3, 0.20, "STRADDLE")
    c.chips(10.6, 4, 0.20)  # the POST label wasn't read
    c.chips(16, 4, 0.40, "RAISE")
    h = c.hands()[0]
    assert (4, "POST", 0.20) in _acts(h) and (4, "RAISE", 0.60) in _acts(h) and h.problems[:1] != ["preflop"]


def _unseen(cache, seat, amount):
    """Chips a hidden seat puts in: the pot shows them, its stack doesn't."""
    cache.stack[seat] -= round(amount * 100)
    cache.pot += round(amount * 100)


def test_actions_of_seats_under_the_hands_panel_come_from_the_pot():
    """2026-12-25 14-11-22 at 1520 s: the panel covered the left seats while one bet the flop."""
    c = Cache([10, 20, 30, 40])
    c.deal(10)
    c.label(16, 3, "FOLD")
    c.chips(18, 0, 0.35, "RAISE")
    c.event(19, "covered", seats=[1, 2])
    _unseen(c, 2, 0.25)  # seat 1 folds, seat 2 calls
    c.put(22, "pot", c.money(c.pot))
    c.board(24, "Ts", "5d", "3c")
    _unseen(c, 2, 0.80)
    c.put(26, "pot", c.money(c.pot))
    c.label(28, 0, "FOLD")
    c.event(29, "uncovered")
    c.pay(30, 2, 1.60)
    c.deal(36)
    h = c.hands()[0]
    assert h.covered and not h.incomplete and h.problems == []
    assert _acts(h, "preflop")[-2:] == [(1, "FOLD", 0.05), (2, "CALL", 0.35)]
    assert _acts(h, "flop") == [(2, "BET", 0.80), (0, "FOLD", 0)]
    assert all(a.inferred for a in h.actions if a.seat in (1, 2) and a.type in ("FOLD", "CALL", "BET"))
    assert (h.won, h.rake, h.hero_net) == ({2: 80}, 3, -37)


def test_call_made_while_the_table_was_off_screen():
    """2026-12-25 14-11-22 at 636 s: a river bet, then another window in front
    until the next hand. The winner's next stack shows the bet was called."""
    c = Cache([10, 20, 30, 40])
    c.deal(10)
    c.chips(16, 3, 0.10, "CALL")
    c.label(18, 0, "FOLD")
    c.label(20, 1, "FOLD")
    c.label(22, 2, "CHECK")
    c.board(24, "Ts", "5d", "3c")
    c.chips(26, 2, 0.40, "BET")
    c.event(27, "hidden")
    _unseen(c, 3, 0.40)
    c.stack[2] += c.pot - 5  # 1.13 less 0.05 rake
    c.event(40, "visible")
    c.deal(40.5)
    h = c.hands()[0]
    assert h.incomplete and h.problems == []
    assert _acts(h, "flop") == [(2, "BET", 0.40), (3, "CALL", 0.40)] and h.actions[-1].inferred
    assert (h.won, h.rake) == ({2: 108}, 5)


def test_cards_shown_at_showdown_fill_in_from_each_read():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.chips(28, 0, 0.80, "CALL")
    c.board(30, "9h")
    c.board(32, "2c")
    c.put(34, "seat2.shown", "Ah ?? Qd Jc 4s")  # one slot unread at first
    c.put(34.6, "seat2.shown", "Ah Kh Qd Jc 4s")
    c.pay(36, 2, 3.27)
    c.put(37, "seat2.shown", "none")
    c.deal(40)
    h = c.hands()[0]
    assert h.shown == {2: ["Ah", "Kh", "Qd", "Jc", "4s"]}
    assert hands.to_json(h, "x.mov")["showdown"] == {"2": ["Ah", "Kh", "Qd", "Jc", "4s"]}


def test_rabbit_hunt_cards_are_not_the_board():
    """2026-12-25 14-11-22 at 561 s: everyone folds to a flop bet, then the turn
    and river are shown faded for whoever pays to see them."""
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 1.60)
    c.board(32, "9h~")
    c.board(32.1, "2c~")
    c.deal(36)
    h = c.hands()[0]
    assert (h.board, h.rabbit, h.problems) == (["Ts", "5d", "3c"], ["9h", "2c"], [])


def _showdown(c, seat2, seat2_more=None):
    """Seat 2 bets the flop, hero calls, the turn and river check through, seat 2 shows."""
    _simple(c)
    c.chips(28, 0, 0.80, "CALL")
    c.board(30, "9h")
    c.board(32, "Td")
    c.put(34, "seat2.shown", seat2)
    if seat2_more:
        c.put(35, "seat2.shown", seat2_more)
    c.pay(38, 2, 3.27)
    c.put(39, "seat2.shown", "none")
    c.deal(42)
    return c.hands()[0]


def test_a_card_read_twice_goes_to_the_slot_that_read_it_longer():
    """2026-12-12 18-06-26 at 315 s: a dimmed 10s read as the 10d, first read right."""
    h = _showdown(Cache([10, 20, 30, 40]), "Ah Kh Qd Tc 4s", "Ah Kh Qd Td 4s")
    assert h.board[-1] == "Td" and h.shown[2] == ["Ah", "Kh", "Qd", "Tc", "4s"]
    assert "the same card twice" not in h.problems
    assert h.resolved == ["seat 2 card 4: Td -> Tc (Td kept by board card 5)"]


def test_a_card_read_twice_whose_other_read_is_taken_is_left_unread():
    """Seat 2's fourth card reads Td, and briefly 9h, which is on the board."""
    h = _showdown(Cache([10, 20, 30, 40]), "Ah Kh Qd 9h 4s", "Ah Kh Qd Td 4s")
    assert h.board[-2:] == ["9h", "Td"] and h.shown[2][3] is None
    assert "the same card twice" not in h.problems and len(h.resolved) == 1


def test_a_card_read_twice_equally_stays_flagged():
    h = _showdown(Cache([10, 20, 30, 40]), "Ah Kh Qd Td 4s")
    assert h.board[-1] == "Td" and h.shown[2][3] == "Td"
    assert "the same card twice" in h.problems and not h.resolved


def test_a_moment_of_another_read_does_not_give_up_a_card():
    """The river reads Td but for a flicker; seat 2's card only ever reads Td.
    Nothing says which is wrong, so neither changes and the hand is flagged."""
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.chips(28, 0, 0.80, "CALL")
    c.board(30, "9h")
    c.board(32, "Td")
    c.put(33, "board4", "Jd")
    c.put(33.2, "board4", "Td")
    c.put(34, "seat2.shown", "Ah Kh Qd Td 4s")
    c.pay(38, 2, 3.27)
    c.put(39, "seat2.shown", "none")
    c.deal(42)
    h = c.hands()[0]
    assert h.board[-1] == "Td" and h.shown[2][3] == "Td"
    assert "the same card twice" in h.problems and not h.resolved


def test_one_deck_settles_only_the_slots_that_read_a_card_less():
    a, b, c = ("shown", 1, 0), ("shown", 2, 0), ("shown", 3, 0)
    chosen, changed = hands._one_deck({a: Counter(Td=5), b: Counter(Td=5), c: Counter(Td=3, Tc=2)})
    assert chosen == {a: "Td", b: "Td", c: "Tc"} and len(changed) == 1
    assert hands._one_deck({a: Counter(Td=0.0)}) == ({a: "Td"}, [])  # read for no time at all


def test_a_dealt_card_left_unread_is_flagged():
    """The river gives its card up to seat 2 and has no other read left."""
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.chips(28, 0, 0.80, "CALL")
    c.board(30, "9h")
    c.board(32, "Ah")
    c.put(34, "board4", "9h")
    c.put(36, "board4", "Ah")
    c.put(36.5, "seat2.shown", "Ah Kh Qd Jc 4s")
    c.pay(38, 2, 3.27)
    c.put(39, "seat2.shown", "none")
    c.deal(42)
    h = c.hands()[0]
    assert h.board == ["Ts", "5d", "3c", "9h", None] and "board card missing" in h.problems


def test_rabbit_hunt_after_a_last_fold_that_was_not_seen():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.pay(30, 2, 1.60)  # hero's fold never read
    c.board(32, "9h~")
    c.board(32.1, "2c~")
    c.deal(36)
    h = c.hands()[0]
    assert (h.board, h.rabbit, h.problems) == (["Ts", "5d", "3c"], ["9h", "2c"], [])
    assert _acts(h, "flop")[-1] == (0, "FOLD", 0) and h.actions[-1].inferred


def test_a_board_already_out_when_the_table_comes_back_is_the_board():
    c = Cache([10, 20, 30, 40])
    _simple(c)
    c.label(28, 0, "FOLD")
    c.pay(30, 2, 1.60)
    c.event(33, "hidden")
    c.event(60, "visible")
    for i, card in enumerate(HOLE):
        c.put(60, f"hero{i}", "none")
        c.put(60.1, f"hero{i}", card)
    for i, card in enumerate(["9h", "8d", "2c"]):
        c.put(60.05, f"board{i}", card)
    c.put(60.05, "seat0.button", "no")
    c.put(60.05, "seat1.button", "yes")
    c.put(60.05, "pot", "0")
    c.pot = 88
    c.put(60.1, "pot", "0.88")
    c.chips(68, 2, 0.50, "BET")
    c.label(70, 0, "FOLD")
    c.pay(74, 2, 1.30)
    c.deal(85)
    h = next(h for h in c.hands() if 55 < h.start < 65)
    assert h.incomplete and (h.board, h.rabbit) == (["9h", "8d", "2c"], [])


def test_writing_hands_leaves_no_half_file(tmp_path):
    c = Cache([10, 20, 30, 40])
    _simple(c)
    path = tmp_path / "h.jsonl"
    path.write_text("old\n")

    def fails(rows):
        raise RuntimeError("the engine stopped")

    with pytest.raises(RuntimeError):
        hands.write(c.hands(), "x.mov", path, fails)
    assert path.read_text() == "old\n"
    with path.open() as reader:  # opened before the write: it still reads the whole old file
        hands.write(c.hands(), "x.mov", path)
        assert reader.read() == "old\n"
    assert [p.name for p in tmp_path.iterdir()] == ["h.jsonl"] and len(path.read_text().splitlines()) == 1
