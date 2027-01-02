"""Manual corrections and notes: an overlay on the hands `hands` builds.

One JSON file per recording, `<review dir>/corrections/<recording>.json`,
written by the review UI and only ever read here, so rebuilding hands never
loses it:

    {"hands": {"PLO55387@190.06": {
        "hero": ["As", "Ad", "Qs", "Qc", "3c"],   # any of these is optional
        "board": ["2s", "4s", "2c", "Jc", "3s"],
        "showdown": {"3": ["Tc", "Td", "6c", "6d", "2d"]},
        "actions": {"12": {"to_amount": 4.8,        # by index in the hand's actions,
                           "street": "turn", "seat": 7, "type": "BET", "was": 48.0}},  # which must be this one
        "won": {"7": 48.9},                         # what each seat was paid
        "checked": true,                            # reviewed: clears the hand's problems
        "note": "misread the 10 on the turn",
    }}}

A hand is keyed by table and start time. Rebuilds can move a start a little,
so an entry applies to the same table's hand starting nearest its time,
within `MATCH_WINDOW`; one that matches nothing is reported, never dropped.
Likewise an action's fix names the action it was made for: an answered read
or a better rebuild can add or remove actions, and a fix whose index now holds
another action is skipped and listed in `review.skipped`, not applied to it.

Applied to hands as `hands.to_json` gives them, before the equity pass, so
equity is worked out from the corrected hand. A corrected amount or payout
re-derives what follows from it: the later amounts of that seat on that
street, its all-ins, the uncalled bet, the pots and who won them, rake, hero's
result and the end stacks. Corrections that leave the hand impossible (a card
in two places, a payout that fits no split of the pots) add to its problems.
Each hand records what was changed in `review.corrected`.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from . import hands as hands_mod

MATCH_WINDOW = 3.0  # seconds between an entry's start and its hand's
CARD = set("23456789TJQKA")
SUIT = set("cdhs")


def key(hand: dict) -> str:
    return f"{hand['table_name']}@{hand['start_ts']:.2f}"


def _split(k: str) -> tuple[str, float]:
    table, _, t = k.rpartition("@")
    return table, float(t)


def path_for(review_dir: Path, recording: str) -> Path:
    return review_dir / "corrections" / f"{recording}.json"


def load(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    return json.loads(path.read_text()).get("hands", {})


def _cents(x: float | None) -> int:
    return round((x or 0) * 100)


def _money(c: float) -> float:
    return round(c / 100, 2)


def _amount(x: object) -> int | None:
    """An amount from the overlay in cents, or None if it isn't one."""
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x < 0:
        return None
    return _cents(x)


def _valid_cards(cards: object, n: int | None = None) -> bool:
    return (
        isinstance(cards, list)
        and (n is None or len(cards) == n)
        and all(c is None or (isinstance(c, str) and len(c) == 2 and c[0] in CARD and c[1] in SUIT) for c in cards)
    )


def _match(hands: list[dict], k: str) -> dict | None:
    table, t = _split(k)
    near = [h for h in hands if h["table_name"] == table and abs(h["start_ts"] - t) <= MATCH_WINDOW]
    return min(near, key=lambda h: abs(h["start_ts"] - t)) if near else None


def _put_in(hand: dict) -> dict[int, int]:
    """Cents each seat put in, an uncalled bet included."""
    put: dict[int, int] = {}
    for a in hand["actions"]:
        put[a["seat"]] = put.get(a["seat"], 0) + _cents(a["amount"])
    return put


def _rebuild_bets(hand: dict, fixed: set[int]) -> list[str]:
    """Each action's amount from its seat's total on the street, and the
    all-ins of the seats `fixed`; what doesn't fit, if anything."""
    problems: list[str] = []
    stack = {x["seat"]: _cents(x["stack_start"]) for x in hand["seats"] if x["stack_start"] is not None}
    put: dict[int, int] = {}
    total: dict[int, int] = {}
    street, bet = "", 0
    for a in hand["actions"]:
        seat, kind = a["seat"], a["type"]
        if a["street"] != street:
            street, bet, total = a["street"], 0, {}
        if kind not in ("FOLD", "CHECK", "POST_ANTE"):
            to = max(_cents(a["to_amount"]), total.get(seat, 0))
            a["amount"] = _money(to - total.get(seat, 0))
            total[seat] = to
        put[seat] = put.get(seat, 0) + _cents(a["amount"])
        if seat in fixed and seat in stack and _cents(a["amount"]):
            a["all_in"] = put[seat] >= stack[seat]
        if (kind == "CALL" and total[seat] != bet and not (a["all_in"] and total[seat] < bet)) or (
            kind in ("BET", "RAISE") and total[seat] <= bet
        ):
            problems.append(f"{street}: seat {seat}'s {kind.lower()} to {total[seat] / 100:.2f} doesn't fit a bet of {bet / 100:.2f}")
        bet = max(bet, total.get(seat, 0))
    for seat in sorted(fixed):
        if seat in stack and put.get(seat, 0) > stack[seat]:
            problems.append(f"seat {seat} put in {put[seat] / 100:.2f} from a stack of {stack[seat] / 100:.2f}")
    return problems


def _rebuild_money(hand: dict) -> list[str]:
    """Uncalled bet, pots and their winners, rake, result and end stacks from
    the (corrected) bets and payouts, as `hands` works them out; what doesn't
    add up, if anything."""
    problems: list[str] = []
    put = _put_in(hand)
    folded = {a["seat"] for a in hand["actions"] if a["type"] == "FOLD"}
    was = {s: i for i, s in enumerate(hand["pots"][0]["eligible_seats"])} if hand["pots"] else {}
    live = sorted((s for s in put if s not in folded), key=lambda s: (was.get(s, len(was)), s))
    won = {int(s): _cents(v) for s, v in hand["won"].items()}
    returned, pots = hands_mod.pots_from(put, live)
    if won and (not hands_mod.assign_winners(pots, won) or not all(p.winners for p in pots)):
        problems.append(hands_mod.NO_SPLIT)
    pot = sum(p.amount for p in pots)
    if sum(put.values()) - sum(returned.values()) != pot:
        problems.append("a player who folded put in more than anyone still in")
    hand["uncalled"] = {str(s): _money(v) for s, v in returned.items()}
    hand["pots"] = [{"amount": _money(p.amount), "eligible_seats": p.eligible, "winners": p.winners} for p in pots]
    hand["rake"] = None
    if won:
        rake = pot - sum(won.values())
        hand["rake"] = _money(rake)
        if not 0 <= rake <= hands_mod.MAX_RAKE * pot:
            problems.append(f"paid {sum(won.values()) / 100:.2f} from a pot of {pot / 100:.2f}")
    net = {s: won.get(s, 0) + returned.get(s, 0) - v for s, v in put.items()}
    hero = hand["hero"]["seat"]
    if hand["result"]["hero_net"] is not None:
        hand["result"]["hero_net"] = _money(net.get(hero, 0))
    for seat in hand["seats"]:
        if seat["stack_start"] is not None:
            seat["stack_end"] = _money(_cents(seat["stack_start"]) + net.get(seat["seat"], 0))
    return problems


def _same_action(a: dict, fix: dict) -> bool:
    """Whether `a` is the action a fix was made for."""
    same = all(a[k] == fix.get(k) for k in ("street", "seat", "type"))
    return same and _amount(fix.get("was")) == _cents(a["to_amount"])


def _apply_one(hand: dict, fix: dict) -> tuple[list[str], list[str]]:
    """Applies one entry to its hand: what changed, and what couldn't be applied."""
    changed: list[str] = []
    skipped: list[str] = []
    for name, n in (("hero", 5), ("board", None)):
        if fix.get(name) is None:
            continue
        cards = fix[name]
        if not _valid_cards(cards, n) or len(cards) > 5:
            skipped.append(f"{name} cards: not cards")
            continue
        before = hand["hero"]["cards"] if name == "hero" else hand["board"]
        if cards != before:
            changed.append(f"{'hero cards' if name == 'hero' else 'board'} {_cards(before)} -> {_cards(cards)}")
            if name == "hero":
                hand["hero"]["cards"] = cards
            else:
                hand["board"] = cards
    for seat, cards in (fix.get("showdown") or {}).items():
        before = hand["showdown"].get(seat)
        if cards is None:
            if before is not None:
                changed.append(f"seat {seat} shown {_cards(before)} -> none")
                del hand["showdown"][seat]
        elif not _valid_cards(cards, 5):
            skipped.append(f"seat {seat}'s cards: not five cards")
        elif cards != before:
            changed.append(f"seat {seat} shown {_cards(before or [])} -> {_cards(cards)}")
            hand["showdown"][seat] = cards

    fixed: set[int] = set()
    for i, action_fix in (fix.get("actions") or {}).items():
        new = _amount(action_fix.get("to_amount")) if isinstance(action_fix, dict) else None
        if new is None or not str(i).isdigit():
            skipped.append(f"action {i}: not an amount")
            continue
        meant = f"{action_fix.get('street')} seat {action_fix.get('seat')} {str(action_fix.get('type')).lower()}"
        a = hand["actions"][int(i)] if int(i) < len(hand["actions"]) else None
        if a is None or a["type"] in ("FOLD", "CHECK", "POST_ANTE") or not _same_action(a, action_fix):
            skipped.append(f"{meant} -> {new / 100:.2f}: the hand's actions have changed since, so make the fix again")
            continue
        if new == _cents(a["to_amount"]):
            continue
        changed.append(f"{a['street']} seat {a['seat']} {a['type'].lower()} {a['to_amount']:.2f} -> {new / 100:.2f}")
        a["to_amount"] = _money(new)
        a["inferred"] = False
        fixed.add(a["seat"])
    problems = _rebuild_bets(hand, fixed) if fixed else []
    paid = False
    for seat, v in (fix.get("won") or {}).items():
        new = _amount(v)
        if new is None or not str(seat).isdigit():
            skipped.append(f"seat {seat}'s payout: not an amount")
            continue
        if new == _cents(hand["won"].get(seat)):
            continue
        changed.append(f"seat {seat} paid {hand['won'].get(seat, 0):.2f} -> {new / 100:.2f}")
        if new:
            hand["won"][seat] = _money(new)
        else:
            hand["won"].pop(seat, None)
        paid = True
    if fixed or paid:
        problems += _rebuild_money(hand)
    if changed:
        out = [*hand["hero"]["cards"], *hand["board"], *hand.get("rabbit_hunt", [])]
        out = [c for c in out + [c for cs in hand["showdown"].values() for c in cs] if c]
        if len(set(out)) < len(out):
            problems.append(hands_mod.CARD_TWICE)
    flags = hand["flags"]
    flags["problems"] = flags["problems"] + [p for p in problems if p not in flags["problems"]]
    flags["low_confidence"] = flags["low_confidence"] or bool(flags["problems"])
    return changed, skipped


def _cards(cards: list) -> str:
    return " ".join(c or "??" for c in cards) or "-"


def apply(hands: list[dict], overlay: dict[str, dict]) -> list[str]:
    """Applies the overlay to `hands` in place; returns the keys that matched no hand."""
    orphans: list[str] = []
    for k, fix in overlay.items():
        hand = _match(hands, k)
        if hand is None:
            orphans.append(k)
            continue
        changed, skipped = _apply_one(hand, fix)
        review: dict = {"key": k, "corrected": changed}
        if skipped:
            review["skipped"] = skipped
        if fix.get("note"):
            review["note"] = fix["note"]
        if fix.get("checked"):
            review["checked"] = True
            if hand["flags"]["problems"]:
                review["cleared"] = hand["flags"]["problems"]
            hand["flags"]["problems"] = []
            hand["flags"]["low_confidence"] = False
        hand["review"] = review
    return orphans
