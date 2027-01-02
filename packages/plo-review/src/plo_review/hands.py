"""Rebuild hand histories from the frame-reads cache.

Works on one table at a time, from the cache alone (no video). Chips are the
primary evidence: an action that costs chips lowers one stack and raises the pot
by the same amount, so stacks give who and how much, and the displayed pot
checks every running total. Action labels and card backs supply what costs
nothing: checks and folds.

All amounts are whole cents inside this module.

1. `timelines`: the cache's rows per table (a table's tracks joined by name) as
   value changes, plus the gaps when it couldn't be read.
2. `split`: hands start where the client shows "POT: 0" or the button moves.
3. `rebuild`: plays one hand's events through a betting round, then settles it.

Every hand carries `problems`: anything that didn't add up. A hand with none
has all its displayed pots explained and a plausible rake. Checks and folds that
were deduced from the order of play, not seen, are marked `inferred`.
"""

from __future__ import annotations

import copy
import difflib
import itertools
import json
import os
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

HERO = 0  # the bottom seat
NEW_HAND_WINDOW = 3.0  # s; "POT: 0" and the button moving are one hand's start
START_MARGIN = 1.2  # s before the first sign of a new hand that its antes may show
OPENING = 2.7  # s from a hand's first sign to its antes and blinds all showing, if no card backs mark it
READ_LAG = 0.27  # s from a value appearing to its row: 2 still frames and 3 votes at 15 fps
LABEL_LEAD = 1.0  # s an action label can be read before the stack it changed
POT_LEAD = 0.8  # s a pot can be read before the stack whose chips it shows
MAX_RAKE = 0.05  # share of the pot, rounded down; measured on 37 hands (one table took none)
MIN_AGREEMENT = 0.66  # two of three votes (stored rounded); a lone vote among unsure ones isn't evidence
CHIP_LABELS = ("CALL", "BET", "RAISE", "ALL-IN")
STREETS = {0: "preflop", 3: "flop", 4: "turn", 5: "river"}
CARD_TWICE = "the same card twice"
NO_SPLIT = "payouts don't match any split of the pots"
SAME_NAME = 0.8  # difflib ratio from which two name reads are one player
SAME_SHARE = 0.1  # slots whose shares of a card are closer than this read it about equally


@dataclass(frozen=True)
class Change:
    t: float  # when the new value appeared (see `timelines`)
    roi: str
    value: str  # "none" when nothing is shown; the dimmed mark is kept


@dataclass
class Timeline:
    table: str
    blinds: tuple[int, ...]
    ante: int
    size: str  # seat map, "6max" / "8max"
    changes: list[Change] = field(default_factory=list)
    gaps: list[tuple[float, float]] = field(default_factory=list)  # unreadable stretches
    covered: list[tuple[float, float, frozenset[int]]] = field(default_factory=list)  # seats under the HANDS panel

    def covered_at(self, t: float) -> frozenset[int]:
        return frozenset().union(*(seats for a, b, seats in self.covered if a <= t < b))

    def changes_for(self, start: float, end: float, roi: str) -> list[Change]:
        """One region's changes during a stretch, led by the value it started with."""
        held = _value_at(self.changes, roi, start)
        lead = [Change(start, roi, held)] if held else []
        return lead + [c for c in self.changes if c.roi == roi and start <= c.t < end]


@dataclass
class Action:
    street: str
    seat: int
    type: str
    amount: int  # chips added by this action
    to_amount: int  # the seat's total on this street
    t: float
    inferred: bool = False
    all_in: bool = False


@dataclass
class Pot:
    amount: int
    eligible: list[int]
    winners: list[int] = field(default_factory=list)


@dataclass
class Hand:
    table: str
    size: str
    blinds: tuple[int, ...]
    ante: int
    start: float
    end: float
    button: int | None = None
    names: dict[int, str] = field(default_factory=dict)
    stack_start: dict[int, int] = field(default_factory=dict)
    stack_end: dict[int, int] = field(default_factory=dict)
    hero_cards: list[str | None] = field(default_factory=list)
    shown: dict[int, list[str | None]] = field(default_factory=dict)  # opponents' cards at a showdown
    board: list[str | None] = field(default_factory=list)
    rabbit: list[str | None] = field(default_factory=list)  # cards turned after the hand was won, not dealt in it
    actions: list[Action] = field(default_factory=list)
    pots: list[Pot] = field(default_factory=list)
    won: dict[int, int] = field(default_factory=dict)
    returned: dict[int, int] = field(default_factory=dict)  # uncalled bet
    rake: int | None = None
    resolved: list[str] = field(default_factory=list)  # cards changed so none is in two places
    incomplete: bool = False  # part of it wasn't on screen
    covered: bool = False  # some seats were under the HANDS panel; their actions are inferred
    problems: list[str] = field(default_factory=list)

    @property
    def hero_net(self) -> int | None:
        if HERO not in self.stack_start or HERO not in self.stack_end:
            return None
        return self.stack_end[HERO] - self.stack_start[HERO]


def cents(value: str | float | None) -> int | None:
    """"12.86~" -> 1286; None for "none", unknown or unsure."""
    if value is None or value == "none":
        return None
    try:
        return round(float(str(value).rstrip("~")) * 100)
    except ValueError:
        return None


# -- 1. timelines ------------------------------------------------------------------


def timelines(rows: list[dict]) -> dict[str, Timeline]:
    """Each table's value changes in order, and when it couldn't be read.

    A change is dated by when its value appeared, not by the row's `since`: a
    region that keeps moving (an ante, then a raise before the first could be
    read) starts changing seconds before the value that's finally read. Board
    cards are dated by `since`, as dealing them is what starts the street."""
    tables: dict[str, Timeline] = {}
    track_table: dict[int, str] = {}
    for r in rows:
        if r.get("table"):
            track_table[r["track"]] = r["table"]
            tables.setdefault(
                r["table"],
                Timeline(
                    r["table"],
                    tuple(round(b * 100) for b in r["blinds"]),
                    round((r.get("ante") or 0) * 100),
                    "",
                ),
            )
    last: dict[tuple[str, str], str] = {}
    readable_until: dict[str, float] = {}  # table -> when its last track stopped being read
    hidden: dict[int, float] = {}
    cover: dict[int, tuple[float, frozenset[int]]] = {}
    for r in rows:
        name = track_table.get(r.get("track", -1))
        if name is None:
            continue
        line = tables[name]
        event = r.get("event")
        if event == "seat map":
            line.size = r["map"]
            line.gaps.append((readable_until.get(name, float("-inf")), r["t"]))
        elif event == "hidden":
            hidden[r["track"]] = r["t"]
        elif event == "covered":
            cover[r["track"]] = (r["t"], frozenset(r["seats"]))
        elif event == "uncovered" and r["track"] in cover:
            a, seats = cover.pop(r["track"])
            line.covered.append((a, r["t"], seats))
        elif event in ("visible", "closed"):
            if event == "closed" and r["track"] in cover:
                a, seats = cover.pop(r["track"])
                line.covered.append((a, r["t"], seats))
            if r["track"] in hidden:
                line.gaps.append((hidden.pop(r["track"]), r["t"]))
            if event == "closed":
                readable_until[name] = r["t"]
        elif event == "uncovered" or "roi" not in r or r["value"] is None or r.get("agreement", 1.0) < MIN_AGREEMENT:
            continue
        elif last.get((name, r["roi"])) != r["value"]:
            last[name, r["roi"]] = r["value"]
            t = r["since"] if r["roi"].startswith("board") else max(r["since"], r["t"] - READ_LAG)
            line.changes.append(Change(t, r["roi"], r["value"]))
    for track, (a, seats) in cover.items():
        tables[track_table[track]].covered.append((a, float("inf"), seats))
    for name, line in tables.items():
        line.changes.sort(key=lambda c: c.t)
        line.gaps.append((readable_until.get(name, float("inf")), float("inf")))
    return {name: line for name, line in tables.items() if line.changes}


# -- 2. splitting --------------------------------------------------------------------


def split(line: Timeline) -> list[float]:
    """Start time of every hand seen starting."""
    signs: list[float] = []
    button = None
    for c in line.changes:
        if c.roi.endswith(".button") and c.value == "yes":
            if button is not None and c.roi != button:
                signs.append(c.t)
            button = c.roi
        elif c.roi == "pot" and c.value.rstrip("~") == "0":
            signs.append(c.t)
    starts: list[float] = []
    latest = float("-inf")
    for t in sorted(signs):
        if t - latest > NEW_HAND_WINDOW:
            starts.append(t - START_MARGIN)
        latest = t
    return starts


# -- 3. one hand ---------------------------------------------------------------------


class _Round:
    """Who is in, who still has to act, and what has gone in."""

    def __init__(self, hand: Hand, seats: list[int]):
        self.hand = hand
        self.seats = seats  # dealt in, in order of play from the button's left
        self.live = list(seats)
        self.all_in: set[int] = set()
        self.total = dict.fromkeys(seats, 0)  # all chips in, antes included
        self.street_in = dict.fromkeys(seats, 0)
        self.street = "preflop"
        self.bet = 0
        self.pending: list[int] = list(seats)
        self.last_bettor: int | None = None

    @property
    def over(self) -> bool:
        """No more betting in this hand."""
        return len(self.live) <= 1 or (not self.pending and len([s for s in self.live if s not in self.all_in]) <= 1)

    def owes(self, seat: int) -> int:
        return self.bet - self.street_in[seat]

    def order_after(self, seat: int) -> list[int]:
        i = self.seats.index(seat)
        return self.seats[i + 1 :] + self.seats[:i]

    def add(self, seat: int, kind: str, amount: int, t: float, inferred: bool = False) -> None:
        self.hand.actions.append(
            Action(self.street, seat, kind, amount, self.street_in[seat], t, inferred, seat in self.all_in)
        )

    def post(self, seat: int, kind: str, amount: int, t: float, empty: bool = False) -> None:
        self.total[seat] += amount
        if empty:
            self.all_in.add(seat)
        if kind != "POST_ANTE":
            self.street_in[seat] += amount
            self.bet = max(self.bet, self.street_in[seat])
        self.add(seat, kind, amount, t)

    def start_preflop(self, last_post: int | None) -> None:
        """Play starts left of the last blind, which still has the option."""
        if last_post in self.seats:
            self.pending = self.order_after(last_post) + [last_post]
        self.pending = [s for s in self.pending if s not in self.all_in]

    def _skip_to(self, seat: int, t: float) -> None:
        """Players passed over with nothing to call must have checked. One facing
        a bet folded; the evidence for that usually follows within a second."""
        if seat not in self.pending:
            return
        for s in self.pending[: self.pending.index(seat)]:
            if self.owes(s) == 0:
                self.check(s, t, inferred=True)

    def chips(self, seat: int, amount: int, t: float, empty: bool, inferred: bool = False) -> None:
        self._skip_to(seat, t)
        before = self.bet
        self.total[seat] += amount
        self.street_in[seat] += amount
        if empty:
            self.all_in.add(seat)
        if self.street_in[seat] > before:
            kind = "RAISE" if before else "BET"
            self.bet, self.last_bettor = self.street_in[seat], seat
            self.pending = [s for s in self.order_after(seat) if s in self.live and s not in self.all_in]
        else:
            kind = "CALL"
            if self.street_in[seat] < before and not empty:
                self.hand.problems.append(f"{self.street}: seat {seat} put in {amount / 100:.2f}, short of a call")
            self.pending = [s for s in self.pending if s != seat]
        self.add(seat, kind, amount, t, inferred)

    def check(self, seat: int, t: float, inferred: bool = False) -> None:
        if seat not in self.pending or self.owes(seat) > 0:
            return
        if not inferred:
            self._skip_to(seat, t)
        self.pending.remove(seat)
        self.add(seat, "CHECK", 0, t, inferred)

    def fold(self, seat: int, t: float, inferred: bool = False) -> None:
        if seat not in self.live or len(self.live) == 1:
            return
        if not inferred:
            self._skip_to(seat, t)
        self.live.remove(seat)
        self.pending = [s for s in self.pending if s != seat]
        self.add(seat, "FOLD", 0, t, inferred)

    def settle_pending(self, t: float) -> None:
        """The street is over, so whoever was still to act has acted unseen."""
        for s in list(self.pending):
            if self.owes(s) == 0:
                self.check(s, t, inferred=True)
            else:
                self.fold(s, t, inferred=True)

    def next_street(self, street: str, t: float) -> None:
        self.settle_pending(t)
        self.street, self.bet = street, 0
        self.street_in = dict.fromkeys(self.seats, 0)
        self.pending = [s for s in self.seats if s in self.live and s not in self.all_in]
        if len(self.pending) <= 1:  # everyone else is all in: the board is just run out
            self.pending = []


def _later(changes: list[Change], roi: str, t: float, *values: str) -> bool:
    return any(c.roi == roi and c.t > t and c.value in values for c in changes)


def _puts_in_later(during: list[Change], seat: int, t: float, stack: int) -> bool:
    """Whether a seat still acts with chips after `t`, so it hasn't folded."""
    return _later(during, f"seat{seat}.action", t, *CHIP_LABELS) or any(
        c.t > t and c.roi == f"seat{seat}.stack" and (v := cents(c.value)) is not None and v < stack for c in during
    )


def _called_unseen(play: _Round, during: list[Change], t: float) -> list[int]:
    """Players still owing chips as the next card comes, who turn out to be in
    the hand afterwards: they called, and their stack shows it only later."""
    out = []
    for s in play.pending:
        if play.owes(s) <= 0:
            continue
        acts = [c for c in during if c.t > t - 1 and c.roi == f"seat{s}.action" and c.value not in ("none", "FOLD")]
        # Folding changes no stack, and the pot is paid out only after betting.
        stacks = [v for c in during if c.t > t - 0.5 and c.roi == f"seat{s}.stack" and (v := cents(c.value)) is not None]
        folded = any(c.roi == f"seat{s}.action" and c.value == "FOLD" and c.t < t + 1 for c in during)
        if not folded and (stacks or [c for c in acts if c.t > t]):
            out.append(s)
    return out


def _value_at(changes: list[Change], roi: str, t: float) -> str | None:
    value = None
    for c in changes:
        if c.t >= t:
            break
        if c.roi == roi and c.value != "none":
            value = c.value
    return value


def _last(changes: list[Change], roi: str, t: float) -> str | None:
    """What a region showed just before `t`, "none" included."""
    return next((c.value for c in reversed(changes) if c.roi == roi and c.t < t), None)


def _held(changes: list[Change], roi: str, end: float) -> Counter[str]:
    """How long each value was shown in a region (dimmed marks dropped)."""
    held: Counter[str] = Counter()
    own = [c for c in changes if c.roi == roi and c.t < end]
    for i, c in enumerate(own):
        if c.value != "none":
            held[c.value.rstrip("~")] += (own[i + 1].t if i + 1 < len(own) else end) - c.t
    return held


def _longest(changes: list[Change], roi: str, end: float) -> str | None:
    """The value shown longest in a region, so a brief wrong read (the win
    animation's tint) doesn't count."""
    held = _held(changes, roi, end)
    return held.most_common(1)[0][0] if held else None


def _shown_held(during: list[Change], seat: int, end: float) -> list[Counter[str]]:
    """How long each card was read in each of a seat's five showdown slots, so
    a slot unread in one frame is filled from another."""
    own = [c for c in during if c.roi == f"seat{seat}.shown"]
    held: list[Counter[str]] = [Counter() for _ in range(5)]
    for i, c in enumerate(own):
        if c.value == "none":
            continue
        span = (own[i + 1].t if i + 1 < len(own) else end) - c.t
        for slot, card in enumerate(c.value.split()[:5]):
            if card != "??":
                held[slot][card] += span
    return held


def _one_deck(slots: dict[tuple, Counter[str]]) -> tuple[dict[tuple, str | None], list[str]]:
    """Each slot's card, with no card in two slots: one deck per hand.

    Each slot takes the card read there longest. Where slots have the same
    card, it stays with the one where it was read for most of the time; a slot
    that read it for clearly less (SAME_SHARE) takes its next-longest read
    that's still free, or none (2026-12-12 18-06-26 at 315 s: a dimmed 10s read
    as the 10d another player showed). Slots that read it about equally all
    keep it, and the hand is flagged: a moment's other read (the win
    animation's tint) doesn't say which one is wrong.
    Returns the cards and what was changed."""
    ranked = {k: [c for c, _ in held.most_common()] for k, held in slots.items()}
    share = {k: {c: v / (sum(held.values()) or 1) for c, v in held.items()} for k, held in slots.items()}
    chosen = {k: (r[0] if r else None) for k, r in ranked.items()}
    changed: list[str] = []
    undecided: set[str] = set()
    for _ in range(len(slots)):
        by_card: dict[str, list[tuple]] = defaultdict(list)
        for k, c in chosen.items():
            if c:
                by_card[c].append(k)
        clash = next(((c, ks) for c, ks in by_card.items() if len(ks) > 1 and c not in undecided), None)
        if clash is None:
            break
        card, keys = clash
        keys.sort(key=lambda k: -share[k][card])
        keeper = keys[0]
        less = [k for k in keys if share[k][card] <= share[keeper][card] - SAME_SHARE]
        if len(keys) - len(less) > 1:
            undecided.add(card)
        for k in less:
            taken = {c for kk, c in chosen.items() if kk != k and c}
            chosen[k] = next((c for c in ranked[k] if c != card and c not in taken), None)
            changed.append(f"{_slot_name(k)}: {card} -> {chosen[k] or 'unread'} ({card} kept by {_slot_name(keeper)})")
    return chosen, changed


def _slot_name(key: tuple) -> str:
    return f"hero card {key[1] + 1}" if key[0] == "hero" else f"board card {key[1] + 1}" if key[0] == "board" else f"seat {key[1]} card {key[2] + 1}"


def _opening_stack(line: Timeline, seat: int, start: float, opened: float, end: float, blind: int) -> int | None:
    """What a seat had before its ante and blind.

    Read from what's left once they're paid, not from the last hand: stacks are
    topped up between hands, and an automatic top-up can hide an ante entirely
    (9.98 refilled to 10.00, less 0.02, shows 9.98 again)."""
    changes = line.changes_for(start, end, f"seat{seat}.stack")
    amounts = [(c.t, v) for c in changes if (v := cents(c.value)) is not None]
    if not amounts:
        return None
    paid = line.ante + blind
    prior = amounts[0][1]
    opening = [v for t, v in amounts if t < opened]
    if not opening:
        return amounts[0][1] + paid
    if len(opening) > 1 or amounts[0][0] > start:
        return opening[-1] + paid
    # No change seen yet. Either a top-up hid it, or the stack changed again
    # (a raise) before the ante could be read; the bet then shown tells which.
    later = [v for _, v in amounts[1:]]
    bets = {v for c in line.changes if c.roi == f"seat{seat}.bet" and opened <= c.t < end and (v := cents(c.value))}
    if later and prior - paid - later[0] + blind in bets:
        return prior
    return prior + paid


def _seat(roi: str) -> int:
    return int(roi[4 : roi.index(".")])


def _blinds(
    line: Timeline, order: list[int], start: float, opened: float, unseen: frozenset[int] = frozenset()
) -> dict[int, tuple[str, int]]:
    """What each seat posted besides its ante, in order: the blinds, then new
    players posting to come in.

    From the labels, else from the chips in front of each seat or what its stack
    lost: a blind can be missing altogether (its player left), so position alone
    isn't enough. A blind can be short when its player is all in for less. A seat
    under the HANDS panel shows nothing, so where it's next in line it's taken
    to have posted."""
    names = ("SB", "BB", "STRADDLE")[: len(line.blinds)]
    during = [c for c in line.changes if start <= c.t < opened + 0.8]
    labels = [(_seat(c.roi), c.value) for c in during if c.roi.endswith(".action") and c.t < opened]
    posts = {label: s for s, label in labels if label in names and s in order}
    entering = [s for s, label in labels if label == "POST" and s in order and s not in posts.values()]
    bets: dict[int, int] = {}
    for c in during:
        if c.roi.endswith(".bet") and (v := cents(c.value)):
            bets.setdefault(_seat(c.roi), v)

    def lost(seat: int) -> int:
        shown = [v for c in line.changes_for(start, opened, f"seat{seat}.stack") if (v := cents(c.value)) is not None]
        return shown[0] - shown[-1] if shown else 0

    def broke(seat: int) -> bool:
        shown = line.changes_for(start, opened, f"seat{seat}.stack")
        return bool(shown) and cents(shown[-1].value) == 0

    positions = order if len(order) > 2 else order[::-1]  # heads-up the button is the small blind
    for label, blind in zip(names, line.blinds, strict=True):
        if label in posts:
            continue
        free = [s for s in positions if s not in posts.values() and s not in entering]
        seat = next(
            (
                s
                for s in free
                if bets.get(s) == blind
                or (s not in bets and lost(s) == line.ante + blind)
                or (0 < bets.get(s, 0) < blind and broke(s))
            ),
            None,
        )
        if seat is None and (
            (not bets and not any(lost(s) > line.ante for s in free)) or (free and free[0] in unseen)
        ):
            seat = next(iter(free), None)  # nothing was read: go by position
        if seat is not None:
            posts[label] = seat

    if len(line.blinds) > 2:  # an unlabeled post to come in: the straddle amount, unread label
        taken = set(posts.values()) | set(entering)
        entering += [s for s in order if s not in taken and (bets.get(s) == line.blinds[-1] or lost(s) == line.ante + line.blinds[-1])]

    def amount(seat: int, full: int) -> int:
        return bets[seat] if seat in bets and bets[seat] < full and broke(seat) else full

    blinds = dict(zip(names, line.blinds, strict=True))
    out = {}
    for label in names:
        if label in posts:
            seat = posts[label]
            out[seat] = (label if label == "STRADDLE" else f"POST_{label}", amount(seat, blinds[label]))
    for seat in entering:  # the chips shown, else the last blind (the straddle on three-blind tables, 2026-12-25)
        out[seat] = ("POST", bets.get(seat) or line.blinds[-1])
    return out


def _chips_with_labels(during: list[Change]) -> list[Change]:
    """Date a stack's drop by its action label when that was read first.

    The stack counts down for up to half a second after the label shows, long
    enough for the next player's fold to be read in between."""
    out: list[Change] = []
    labeled: dict[int, float] = {}  # seat -> when its last unused chip label appeared
    stack: dict[int, int] = {}
    for c in during:
        if c.roi.endswith(".action") and c.value in CHIP_LABELS:
            labeled[_seat(c.roi)] = c.t
        elif c.roi.endswith(".stack") and (v := cents(c.value)) is not None:
            s = _seat(c.roi)
            if s in stack and v < stack[s] and c.t - labeled.get(s, float("-inf")) <= LABEL_LEAD:
                c = Change(labeled.pop(s), c.roi, c.value)
            stack[s] = v
        out.append(c)
    # At the same moment chips come first: they can't follow from the others.
    return sorted(out, key=lambda c: (c.t, not c.roi.endswith(".stack")))


def _opened(during: list[Change], start: float) -> float:
    """When the antes and blinds are in and play can begin.

    The deal marks it: card backs appearing, or hero's cards if sooner. Backs
    still up from the last hand leave no mark, so the first action also does.
    A table coming back into view shows everything at once, as the hand's first
    sign does (2026-12-25 14-11-22 at 655.9 s), so that moment counts."""
    fresh = [c for c in during if c.t >= start + START_MARGIN]
    marks = [start + START_MARGIN + OPENING]
    marks += [c.t + 0.1 for c in fresh if c.roi.endswith(".backs") and c.value == "yes"]
    marks += [c.t for c in fresh if c.roi.startswith("hero") and c.value != "none"]
    acted = ("CHECK", "FOLD", *CHIP_LABELS)
    marks += [c.t - READ_LAG for c in fresh if c.roi.endswith(".action") and c.value in acted]
    return min(marks)


def rebuild(line: Timeline, start: float, end: float, after: dict[int, int] | None = None) -> Hand | None:
    """The hand between two starts, or None if hero wasn't dealt in. `after`:
    what each seat started the next hand with, for a payout that wasn't seen."""
    before = [c for c in line.changes if c.t < start]
    during = _chips_with_labels([c for c in line.changes if start <= c.t < end])
    hand = Hand(line.table, line.size, line.blinds, line.ante, start, end)
    hand.incomplete = any(a < end and b > start for a, b in line.gaps)

    buttons = [c for c in during if c.roi.endswith(".button") and c.value == "yes"]
    if buttons:
        hand.button = _seat(buttons[0].roi)
    else:
        held = [c for c in before if c.roi.endswith(".button") and c.value == "yes"]
        hand.button = _seat(held[-1].roi) if held else None

    # Hero's cards show only as the action nears, so a walk in the blinds (or a
    # recording that ends first) can finish without them.
    cards_seen = any(c.roi.startswith("hero") and c.value != "none" for c in during)
    in_blinds = any(c.roi == f"seat{HERO}.action" and c.value in ("SB", "BB", "STRADDLE", "POST") for c in during)
    if not cards_seen and not in_blinds:
        return None
    seats = {_seat(c.roi) for c in during if c.roi.endswith(".backs") and c.value == "yes"} | {HERO}
    # Backs that never cleared since the last hand have no new row.
    settled_by = start + START_MARGIN + OPENING
    shown = {c.roi for c in line.changes if c.roi.endswith(".backs")}
    stale = {_seat(roi) for roi in shown if _value_at(line.changes, roi, min(settled_by, end)) == "yes"}
    # A player sitting out can keep them too; one dealt in shows it somewhere.
    seats |= {s for s in stale if any(c.roi.startswith(f"seat{s}.") and not c.roi.endswith((".name", ".button")) for c in during)}
    # Nor do backs that were never read; the ante shows the seat was dealt in.
    if line.ante:
        for roi in {c.roi for c in during if c.roi.endswith(".stack")}:
            shown = [v for c in line.changes_for(start, settled_by, roi) if (v := cents(c.value)) is not None]
            if any(a - b == line.ante for a, b in itertools.pairwise(shown)):
                seats.add(_seat(roi))
    # Nor does a player who then folds at once, but the label shows they were in.
    acted = [c for c in during if c.t > start + START_MARGIN and c.roi.endswith(".action")]
    seats |= {_seat(c.roi) for c in acted if c.value in ("CHECK", "FOLD", *CHIP_LABELS)}
    count = int(line.size.removesuffix("max") or 6)
    first = ((hand.button if hand.button is not None else -1) + 1) % count
    opened = _opened(during, start)
    # A table back in view as the hand begins shows it already dealt: what's on
    # it then is where things stand, not play (2026-12-25 14-11-22 at 655.9 s).
    back = [b for a, b in line.gaps if a < start + START_MARGIN and start <= b < start + START_MARGIN + OPENING]
    if back:
        opened = max(opened, max(back) + READ_LAG)
    # Seats under the HANDS panel at the deal show nothing: any seated player
    # may be in, and the first pot shown says how many antes went in.
    unseen = line.covered_at(opened)
    seated = {s for s in unseen - seats if (cents(_value_at(line.changes, f"seat{s}.stack", start)) or 0) > 0}
    seats |= seated
    order = sorted(seats, key=lambda s: (s - first) % count)
    posted = _blinds(line, order, start, opened, unseen)
    if seated and line.ante:
        first_pot = next((v for c in during if c.roi == "pot" and c.t >= opened and (v := cents(c.value))), None)
        extra = (line.ante * len(order) + sum(a for _, a in posted.values()) - (first_pot or 0)) // line.ante
        if first_pot and extra > 0:
            for s in sorted(s for s in seated if s not in posted)[-extra:]:
                order.remove(s)
    hand.covered = any(a < end and b > start for a, b, _ in line.covered)

    play = _Round(hand, order)
    stack = {
        s: cents(_value_at(line.changes, f"seat{s}.stack", start)) if s in unseen else  # a guess; see below
        _opening_stack(line, s, start, opened, end, posted.get(s, ("", 0))[1])
        for s in order
    }
    for s in [s for s in order if stack[s] is None]:
        hand.problems.append(f"seat {s}: no stack seen")
        stack[s] = 0
    hand.stack_start = dict(stack)

    if line.ante:
        for s in order:
            play.post(s, "POST_ANTE", min(line.ante, stack[s]), start, empty=stack[s] <= line.ante)
    for s, (kind, amount) in posted.items():
        left = stack[s] - play.total[s]
        if left > 0:
            play.post(s, kind, min(amount, left), start, empty=amount >= left)
    play.start_preflop(next((s for s in reversed(posted) if posted[s][0] != "POST"), None))

    now = {s: stack[s] - play.total[s] for s in order}  # stack each seat should show
    totals = [sum(play.total.values())]
    settled: dict[int, int] = {}  # stacks once betting is over
    recalibrated: set[int] = set()
    pots_shown: list[tuple[float, int]] = []
    board_seen = 0
    dealt = 0  # board cards dealt while two or more were in
    if back:  # the board was already out when the table came back into view
        out = [i for i in range(5) if _last(during, f"board{i}", opened) not in (None, "none")]
        dealt = max(out[-1] + 1, 3) if out else 0
    for c in during:
        kind = c.roi.split(".")[-1]
        if c.t < opened and c.roi != "pot":
            continue  # the last hand clearing, antes and blinds
        if c.roi == "pot":
            # Before the deal, a blind can be taken and handed back.
            if c.t >= opened and (v := cents(c.value)) is not None:
                pots_shown.append((c.t, v))
                actor, amount = _covered_actor(line, play, during, now, c.t, v)
                if actor is not None:
                    now[actor] -= amount
                    play.chips(actor, amount, c.t, empty=amount < play.owes(actor), inferred=True)
                    totals.append(sum(play.total.values()))
        elif c.roi.startswith("board"):
            i = int(c.roi[5:])
            count_now = i + 1 if i >= 3 else 3
            if c.value != "none" and count_now > board_seen:
                board_seen = count_now
                for s in _called_unseen(play, during, c.t):
                    amount = min(play.owes(s), now[s])
                    now[s] -= amount
                    play.chips(s, amount, c.t, empty=now[s] == 0)
                    totals.append(sum(play.total.values()))
                # Anyone else still owing folded, perhaps unseen. If that ended
                # the hand, this card was turned afterwards (a rabbit hunt).
                play.settle_pending(c.t)
                if len(play.live) > 1:
                    dealt = count_now
                    play.next_street(STREETS[count_now], c.t)
        elif c.roi.startswith("hero"):
            # Dimmed for good while hero still has to act: folded.
            lit = any(x.t > c.t and x.roi.startswith("hero") and x.value != "none" and x.value[-1] != "~" for x in during)
            if c.value.endswith("~") and HERO in play.pending and not lit and not _puts_in_later(during, HERO, c.t, now[HERO]):
                play.fold(HERO, c.t)
        elif _seat(c.roi) not in play.live:
            continue
        elif kind == "stack" and (v := cents(c.value)) is not None:
            s = _seat(c.roi)
            if s in unseen and s not in recalibrated and not play.over:
                # First sight of a seat that was under the panel at the deal:
                # what it put in since is known from the pot, so this fixes its start.
                recalibrated.add(s)
                stack[s] += v - now[s]
                hand.stack_start[s] = stack[s]
                now[s] = v
            elif v < now[s] and not play.over:
                play.chips(s, now[s] - v, c.t, empty=v == 0)
                totals.append(sum(play.total.values()))
                now[s] = v
            elif v > now[s]:
                # Only a payout raises a stack mid-hand, even if the fold that
                # ended the hand hasn't been read yet.
                settled[s] = v
            elif v == now[s]:
                settled.pop(s, None)  # the rise was a misread
        elif kind == "action":
            s = _seat(c.roi)
            if c.value == "CHECK":
                play.check(s, c.t)
            elif c.value == "FOLD":
                play.fold(s, c.t)
        elif (
            kind == "backs"
            and c.value == "no"
            and (s := _seat(c.roi)) in play.pending
            and not _later(during, c.roi, c.t, "yes")
            and not _puts_in_later(during, s, c.t, now[s])
        ):
            # Cards gone for good while still to act: folded. (A popup hides them
            # for a while. At showdown they go to be turned over, which can be
            # read before the last call's chips are.)
            play.fold(s, c.t)
    if hand.incomplete and after:
        _calls_while_away(hand, play, now, settled, after, end)
    play.settle_pending(end)
    _settle(hand, play, now, settled, after or {})
    for s in unseen - recalibrated:  # never seen during the hand: start from the next hand's stack
        if s in play.seats and s in after and s not in hand.won:
            hand.stack_start[s] = after[s] + play.total[s] - hand.returned.get(s, 0)
            hand.stack_end[s] = after[s]

    # Cards are turned over as the hand ends, which can be after the next hand's
    # start (placed START_MARGIN before its first sign): 2026-12-25 14-11-22 at
    # 564.9 s, every hand revealed after the pot was paid.
    shown_during = [c for c in line.changes if opened <= c.t < end + START_MARGIN and c.roi.endswith(".shown")]
    slots: dict[tuple, Counter[str]] = {("hero", i): _held(during, f"hero{i}", end) for i in range(5)}
    slots |= {("board", i): _held(during, f"board{i}", end) for i in range(5)}
    for s in order:
        if s != HERO:
            slots |= {("shown", s, i): h for i, h in enumerate(_shown_held(shown_during, s, end + START_MARGIN))}
    chosen, hand.resolved = _one_deck(slots)
    hand.hero_cards = [chosen["hero", i] for i in range(5)]
    board = [chosen["board", i] for i in range(5)]
    while len(board) > dealt and board[-1] is None:  # a dealt card left unread stays, and is flagged
        board.pop()
    # A player can pay to see the cards that would have come after everyone else
    # folded (2026-12-25 14-11-22 at 563 s). They're shown faded on the board.
    hand.board, hand.rabbit = board[:dealt], board[dealt:]
    hand.shown = {s: cs for s in order if s != HERO and any(cs := [chosen["shown", s, i] for i in range(5)])}
    hand.names = {s: n for s in order if (n := _longest(line.changes_for(start, end, f"seat{s}.name"), f"seat{s}.name", end))}
    _check(hand, pots_shown, totals)
    return hand


def _covered_actor(
    line: Timeline, play: _Round, during: list[Change], now: dict[int, int], t: float, pot: int
) -> tuple[int | None, int]:
    """Who put in the chips a pot shows but no stack does: a seat under the
    HANDS panel, the first of them still to act. Chips a visible stack is about
    to show (its read can trail the pot's) don't count."""
    covered = line.covered_at(t)
    if play.over or not covered:
        return None, 0
    coming = 0
    for s in play.live:
        if s in covered:
            continue
        soon = [v for c in during if c.roi == f"seat{s}.stack" and t - 0.1 < c.t <= t + POT_LEAD and (v := cents(c.value)) is not None]
        if soon and soon[-1] < now[s]:
            coming += now[s] - soon[-1]
    gap = pot - sum(play.total.values()) - coming
    if gap <= 0:
        return None, 0
    # The first that the amount fits: a call, a raise or all in. One that owes
    # more than that and comes first has folded.
    hidden = [s for s in play.pending if s in covered]
    fits = [s for s in hidden if gap >= play.owes(s) or gap == now[s]]
    actor = fits[0] if fits else next(iter(hidden), None)
    if actor is not None:
        for s in hidden[: hidden.index(actor)]:
            if play.owes(s) > 0:
                play.fold(s, t, inferred=True)
    return actor, gap


def _calls_while_away(
    hand: Hand, play: _Round, now: dict[int, int], settled: dict[int, int], after: dict[int, int], end: float
) -> None:
    """Players facing a bet when the table went off screen: the fewest of them
    calling that makes the payout fit the pot (2026-12-25 14-11-22 at 636 s,
    a river call made while another window was in front)."""
    facing = [s for s in play.pending if play.owes(s) > 0 and now[s] > 0]
    for n in range(len(facing) + 1):
        for callers in itertools.combinations(facing, n):
            trial_hand, trial_play, trial_now = copy.deepcopy((hand, play, now))
            for s in callers:
                amount = min(trial_play.owes(s), trial_now[s])
                trial_now[s] -= amount
                trial_play.chips(s, amount, end, empty=trial_now[s] == 0, inferred=True)
            trial_play.settle_pending(end)
            _settle(trial_hand, trial_play, trial_now, dict(settled), after)
            if trial_hand.won and len(trial_hand.problems) == len(hand.problems):
                for s in callers:
                    amount = min(play.owes(s), now[s])
                    now[s] -= amount
                    play.chips(s, amount, end, empty=now[s] == 0, inferred=True)
                return


def pots_from(put: dict[int, int], live: list[int]) -> tuple[dict[int, int], list[Pot]]:
    """The uncalled bet by seat, and the pots, main pot first, from what each
    seat `put` in and who is still in (`live`)."""
    total, returned = dict(put), {}
    ranked = sorted(total.items(), key=lambda kv: -kv[1])
    if len(ranked) > 1 and ranked[0][1] > ranked[1][1] and ranked[0][0] in live:
        seat, extra = ranked[0][0], ranked[0][1] - ranked[1][1]
        returned = {seat: extra}
        total[seat] -= extra
    pots: list[Pot] = []
    below = 0
    for level in sorted({total[s] for s in live}):
        amount = sum(min(v, level) - min(v, below) for v in total.values())
        eligible = [s for s in live if total[s] >= level]
        if amount and pots and pots[-1].eligible == eligible:
            pots[-1].amount += amount
        elif amount:
            pots.append(Pot(amount, eligible))
        below = level
    return returned, pots


def _settle(
    hand: Hand, play: _Round, now: dict[int, int], settled: dict[int, int], after: dict[int, int]
) -> None:
    """Return the uncalled bet, build the pots and see who was paid."""
    hand.returned, hand.pots = pots_from(play.total, play.live)
    for s, extra in hand.returned.items():
        now[s] += extra
    hand.stack_end = {s: now[s] for s in play.seats}
    for s in play.live:
        if settled.get(s, now[s]) > now[s]:
            hand.won[s] = settled[s] - now[s]
            hand.stack_end[s] = settled[s]
    pot = sum(p.amount for p in hand.pots)
    _reconcile_payouts(hand, play.live, now, after, pot)
    if not hand.won and len(play.live) == 1:
        hand.problems.append("no payout seen")
    elif not hand.won:
        hand.problems.append("showdown without a payout seen")
    else:
        hand.rake = pot - sum(hand.won.values())
        if not 0 <= hand.rake <= MAX_RAKE * pot:
            hand.problems.append(f"paid {sum(hand.won.values()) / 100:.2f} from a pot of {pot / 100:.2f}")
    _assign_pots(hand)


def _reconcile_payouts(hand: Hand, live: list[int], now: dict[int, int], after: dict[int, int], pot: int) -> None:
    """Make the payouts fit the pot when what was seen doesn't.

    Two things get in the way. A busted player can buy back in before the table
    clears, which looks like a payout (0 -> 4.00 with the pot still on the
    table, 2026-12-12 17-50-07 at 625 s). And a payout, or a split pot's other
    half, can show only in the next hand's stacks (2026-12-25 14-11-22 at
    1027 s). So: leave out the fewest busted seats, then fill unpaid shares from
    the next hand's stacks, and keep the first result with a plausible rake. A
    top-up looks like a payout too, so a share must fit what's unpaid."""

    def fits(won: dict[int, int]) -> bool:
        return (1 - MAX_RAKE) * pot - 1 <= sum(won.values()) <= pot

    if hand.won and fits(hand.won):
        return
    busted = [s for s in hand.won if now[s] == 0]
    for n in range(len(busted) + 1):
        for out in itertools.combinations(busted, n):
            kept = {s: v for s, v in hand.won.items() if s not in out}
            gains = {s: g for s in live if s not in kept and s not in out and 0 < (g := after.get(s, 0) - now[s]) <= pot}
            for k in range(len(gains) + 1):  # the fewest late payouts that fit
                won = next(
                    (w for late in itertools.combinations(gains, k) if fits(w := kept | {s: gains[s] for s in late})),
                    None,
                )
                if won is not None:
                    for s in out:
                        hand.stack_end[s] = 0
                    for s in won.keys() - hand.won.keys():
                        hand.stack_end[s] = after[s]
                    hand.won = won
                    return


def _assign_pots(hand: Hand) -> None:
    if not assign_winners(hand.pots, hand.won):
        hand.problems.append(NO_SPLIT)


def assign_winners(pots: list[Pot], won: dict[int, int]) -> bool:
    """Which of the paid players won which pot: the assignment with the fewest
    winners whose shares match what each was paid, give or take the rake.
    False if players were paid and no assignment matches."""
    paid = set(won)
    options = []
    for p in pots:
        able = [s for s in p.eligible if s in paid]
        options.append([c for n in range(1, len(able) + 1) for c in itertools.combinations(able, n)])
    if not paid or not all(options):
        return True
    slack = MAX_RAKE * sum(p.amount for p in pots) + len(pots)
    for chosen in sorted(itertools.product(*options), key=lambda c: sum(map(len, c))):
        share = dict.fromkeys(paid, 0.0)
        for p, winners in zip(pots, chosen, strict=True):
            for s in winners:
                share[s] += p.amount / len(winners)
        if all(-1 <= share[s] - won[s] <= slack for s in paid):
            for p, winners in zip(pots, chosen, strict=True):
                p.winners = list(winners)
            return True
    return False


def _check(hand: Hand, pots_shown: list[tuple[float, int]], totals: list[int]) -> None:
    """Every pot displayed should be one of the hand's running totals."""
    known = set(totals)
    if hand.returned:
        known.add(totals[-1] - sum(hand.returned.values()))
    blinds_in = totals[0]
    odd = [v for _, v in pots_shown if v > blinds_in and v not in known]  # smaller ones: antes still going in
    if odd:
        hand.problems.append("pots shown but not explained: " + ", ".join(f"{v / 100:.2f}" for v in odd))
    if len([c for c in hand.hero_cards if c]) < 5:
        hand.problems.append("hero cards missing")
    if None in hand.board:
        hand.problems.append("board card missing")
    if len(hand.board) not in STREETS:
        hand.problems.append(f"{len(hand.board)} board cards")
    cards = [c for c in hand.hero_cards + hand.board + hand.rabbit + [c for cs in hand.shown.values() for c in cs] if c]
    if len(set(cards)) < len(cards):
        hand.problems.append(CARD_TWICE)


def canonical_names(hands: list[Hand]) -> None:
    """One spelling per player: reads a character apart are the same name, and
    the spelling seen in most hands wins."""
    seen = Counter(n for h in hands for n in h.names.values())
    chosen: dict[str, str] = {}
    for name, _ in seen.most_common():
        match = next((k for k in chosen.values() if difflib.SequenceMatcher(None, k, name).ratio() >= SAME_NAME), None)
        chosen[name] = match or name
    for h in hands:
        h.names = {s: chosen[n] for s, n in h.names.items()}


def _heros_own(hands: list[Hand]) -> list[Hand]:
    """Only hands hero played. At a table hero is just watching, another player
    has the bottom seat, so it's told by name: the one whose cards are usually
    readable there. (A watched player's show only at a showdown.)"""
    shown = [h for h in hands if len([c for c in h.hero_cards if c]) == 5]
    names = Counter(h.names[HERO] for h in shown if HERO in h.names)
    hero = names.most_common(1)[0][0] if names else None
    return [h for h in hands if (h.names[HERO] == hero if hero and HERO in h.names else h in shown)]


def build(rows: list[dict]) -> list[Hand]:
    """Every hand hero was dealt, in order of start."""
    out: list[Hand] = []
    for line in timelines(rows).values():
        starts = split(line)
        if not starts:  # open too briefly to see a hand begin
            continue
        last = max(c.t for c in line.changes)
        after: dict[int, int] = {}  # worked backwards, so the next hand's stacks are known
        for start, end in reversed(list(zip(starts, [*starts[1:], last + 0.001], strict=True))):
            hand = rebuild(line, start, end, after)
            after = hand.stack_start if hand else {}
            if hand:
                hand.incomplete |= end > last  # still being played when the recording or table ended
                out.append(hand)
    canonical_names(out)
    return sorted(_heros_own(out), key=lambda h: h.start)


# -- output --------------------------------------------------------------------------


def to_json(hand: Hand, video: str) -> dict:
    money = lambda v: None if v is None else v / 100
    return {
        "session_id": Path(video).stem,
        "table_name": hand.table,
        "table_size": hand.size,
        "game_type": "PLO5",
        "start_ts": round(hand.start, 3),
        "end_ts": round(hand.end, 3),
        "video_file": video,
        "stakes": [money(b) for b in hand.blinds],
        "ante": money(hand.ante),
        "button_seat": hand.button,
        "seats": [
            {
                "seat": s,
                "name": hand.names.get(s),
                "stack_start": money(v),
                "stack_end": money(hand.stack_end.get(s)),
            }
            for s, v in sorted(hand.stack_start.items())
        ],
        "hero": {"seat": HERO, "cards": hand.hero_cards},
        "showdown": {str(s): cs for s, cs in hand.shown.items()},
        "board": hand.board,
        "rabbit_hunt": hand.rabbit,
        "actions": [
            {
                "street": a.street,
                "seat": a.seat,
                "type": a.type,
                "amount": money(a.amount),
                "to_amount": money(a.to_amount),
                "all_in": a.all_in,
                "ts": round(a.t, 3),
                "inferred": a.inferred,
            }
            for a in hand.actions
        ],
        "pots": [{"amount": money(p.amount), "eligible_seats": p.eligible, "winners": p.winners} for p in hand.pots],
        "won": {str(s): money(v) for s, v in hand.won.items()},
        "uncalled": {str(s): money(v) for s, v in hand.returned.items()},
        "rake": money(hand.rake),
        "result": {"hero_net": money(hand.hero_net)},
        "flags": {"incomplete": hand.incomplete, "covered": hand.covered, "cards_resolved": hand.resolved, "low_confidence": bool(hand.problems), "problems": hand.problems},
    }


def write(hands: list[Hand], video: str, path: Path, annotate: Callable[[list[dict]], None] | None = None) -> list[dict]:
    """Writes the hands as JSON lines, after `annotate` (the equity pass)
    adds to them, and returns what was written. Written aside and swapped in,
    so the review page never reads half a file."""
    rows = [to_json(h, video) for h in hands]
    if annotate:
        annotate(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"{path.name}.{os.getpid()}.part")
    part.write_text("".join(json.dumps(row) + "\n" for row in rows))
    part.replace(path)
    return rows


def summary(hand: Hand) -> str:
    """One hand as readable text."""
    by_street: dict[str, list[str]] = defaultdict(list)
    for a in hand.actions:
        if a.type == "POST_ANTE":
            continue
        who = "Hero" if a.seat == HERO else hand.names.get(a.seat, f"seat {a.seat}")
        text = f"{who} {a.type.lower()}"
        if a.amount:
            text += f" {a.to_amount / 100:.2f}"
        by_street[a.street].append(text + (" all-in" if a.all_in and a.amount else "") + ("?" if a.inferred else ""))
    net = "?" if hand.hero_net is None else f"{hand.hero_net / 100:+.2f}"
    head = f"{int(hand.start // 60)}:{hand.start % 60:04.1f} {hand.table} {' '.join(c or '??' for c in hand.hero_cards)}"
    lines = [f"{head} | board {' '.join(c or '??' for c in hand.board) or '-'} | hero {net}" + (" | incomplete" if hand.incomplete else "") + (" | seats covered" if hand.covered else "")]
    lines += [f"  {street}: {', '.join(acts)}" for street, acts in by_street.items()]
    for s, cs in hand.shown.items():
        lines.append(f"  shows: {hand.names.get(s, f'seat {s}')} {' '.join(c or '??' for c in cs)}")
    paid = ", ".join(f"{'Hero' if s == HERO else hand.names.get(s, s)} {v / 100:.2f}" for s, v in hand.won.items())
    lines.append(f"  paid: {paid or '-'}" + (f", rake {hand.rake / 100:.2f}" if hand.rake is not None else ""))
    lines += [f"  ! {p}" for p in hand.problems]
    return "\n".join(lines)
