"""Manual corrections and notes: an overlay on the hands `hands` builds.

One JSON file per recording, `<review dir>/corrections/<recording>.json`,
written by the review UI and only ever read here, so rebuilding hands never
loses it:

    {"hands": {"PLO55387@190.06": {
        "hero": ["As", "Ad", "Qs", "Qc", "3c"],   # any of these is optional
        "board": ["2s", "4s", "2c", "Jc", "3s"],
        "showdown": {"3": ["Tc", "Td", "6c", "6d", "2d"]},
        "actions": {"12": {"to_amount": 4.8}},      # by index in the hand's actions
        "won": {"7": 48.9},                         # what each seat was paid
        "checked": true,                            # reviewed: clears the hand's problems
        "note": "misread the 10 on the turn",
    }}}

A hand is keyed by table and start time. Rebuilds can move a start a little,
so an entry applies to the same table's hand starting nearest its time,
within `MATCH_WINDOW`; one that matches nothing is reported, never dropped.

Applied to hands as `hands.to_json` gives them, before the equity pass, so
equity is worked out from the corrected hand. A corrected amount re-derives
what follows from it: the later amounts of that seat on that street, the
pots, rake, hero's result and the end stacks. Each hand records what was
changed in `review.corrected`.
"""

from __future__ import annotations

import json
from pathlib import Path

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
    put: dict[int, int] = {}
    for a in hand["actions"]:
        put[a["seat"]] = put.get(a["seat"], 0) + _cents(a["amount"])
    for s, v in hand["uncalled"].items():
        put[int(s)] = put.get(int(s), 0) - _cents(v)
    return put


def _rebuild_money(hand: dict) -> None:
    """Pots, rake, result and end stacks from the (corrected) bets and payouts."""
    put = _put_in(hand)
    folded = {a["seat"] for a in hand["actions"] if a["type"] == "FOLD"}
    live = {s: v for s, v in put.items() if s not in folded}
    old = hand["pots"]
    pots, below = [], 0
    for level in sorted(set(live.values())):
        amount = sum(min(v, level) - min(v, below) for v in put.values())
        eligible = sorted(s for s, v in live.items() if v >= level)
        below = level
        if amount:
            pots.append({"amount": amount, "eligible_seats": eligible})
    for k, pot in enumerate(pots):
        same = next((p for p in old if sorted(p["eligible_seats"]) == pot["eligible_seats"]), None)
        if same is None and len(old) == len(pots):
            same = old[k]
        winners = same["winners"] if same else []
        pot["winners"] = [w for w in winners if w in pot["eligible_seats"]]
        pot["amount"] = _money(pot["amount"])
    hand["pots"] = pots
    won = {int(s): _cents(v) for s, v in hand["won"].items()}
    hand["rake"] = _money(sum(_cents(p["amount"]) for p in pots) - sum(won.values()))
    hero = hand["hero"]["seat"]
    hand["result"]["hero_net"] = _money(won.get(hero, 0) - put.get(hero, 0))
    for seat in hand["seats"]:
        s = seat["seat"]
        if seat["stack_start"] is not None:
            seat["stack_end"] = _money(_cents(seat["stack_start"]) - put.get(s, 0) + won.get(s, 0))


def _apply_one(hand: dict, fix: dict) -> list[str]:
    changed: list[str] = []
    if "hero" in fix and _valid_cards(fix["hero"], 5) and fix["hero"] != hand["hero"]["cards"]:
        changed.append(f"hero cards {_cards(hand['hero']['cards'])} -> {_cards(fix['hero'])}")
        hand["hero"]["cards"] = fix["hero"]
    if "board" in fix and _valid_cards(fix["board"]) and len(fix["board"]) <= 5 and fix["board"] != hand["board"]:
        changed.append(f"board {_cards(hand['board'])} -> {_cards(fix['board'])}")
        hand["board"] = fix["board"]
    for seat, cards in (fix.get("showdown") or {}).items():
        before = hand["showdown"].get(seat)
        if cards is None and before is not None:
            changed.append(f"seat {seat} shown {_cards(before)} -> none")
            del hand["showdown"][seat]
        elif _valid_cards(cards, 5) and cards != before:
            changed.append(f"seat {seat} shown {_cards(before or [])} -> {_cards(cards)}")
            hand["showdown"][seat] = cards

    money_changed = False
    for i, action_fix in sorted((fix.get("actions") or {}).items(), key=lambda kv: int(kv[0])):
        i = int(i)
        if not 0 <= i < len(hand["actions"]) or "to_amount" not in action_fix:
            continue
        a = hand["actions"][i]
        new = _cents(action_fix["to_amount"])
        if a["type"] in ("FOLD", "CHECK", "POST_ANTE") or new == _cents(a["to_amount"]):
            continue
        changed.append(f"{a['street']} seat {a['seat']} {a['type'].lower()} {a['to_amount']:.2f} -> {new / 100:.2f}")
        a["to_amount"] = _money(new)
        a["inferred"] = False
        money_changed = True
    if money_changed:
        # Each action's amount is what it adds to its seat's total on the street.
        total: dict[tuple[str, int], int] = {}
        for a in hand["actions"]:
            if a["type"] == "POST_ANTE":
                continue
            k = (a["street"], a["seat"])
            if a["type"] not in ("FOLD", "CHECK"):
                a["amount"] = _money(max(0, _cents(a["to_amount"]) - total.get(k, 0)))
                total[k] = _cents(a["to_amount"])
    for seat, v in (fix.get("won") or {}).items():
        if _cents(v) != _cents(hand["won"].get(seat)):
            changed.append(f"seat {seat} paid {hand['won'].get(seat, 0):.2f} -> {float(v):.2f}")
            if _cents(v):
                hand["won"][seat] = _money(_cents(v))
            else:
                hand["won"].pop(seat, None)
            money_changed = True
    if money_changed:
        _rebuild_money(hand)
    return changed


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
        changed = _apply_one(hand, fix)
        review: dict = {"key": k, "corrected": changed}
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
