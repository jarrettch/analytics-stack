"""Equity pass: exact equity from plo-engine for hands whose cards are known.

Two things per hand, both from hands as `hands.to_json` writes them:

- **Equity by street**, for the replayer: on each street where everyone
  still in has known cards (hero's, and the ones shown at the end), each
  player's share of the pot over every runout.
- **All-in EV**, for the session line: a pot that stopped growing because a
  player in it was all-in before the river is valued at hero's equity when
  its last chips went in, instead of at what the runout paid. Where someone
  who had called into the pot folds on a later street, it's valued on that
  street: until then they could still have won it. Only when everyone else
  left in that pot showed their cards; never from a range. Each pot (main and
  side) on its own street, net of its share of the rake; uncalled bets never
  count.

- **Equity against a range**, for the replayer only: on each street where
  hero is still in and an opponent's cards weren't shown, hero's equity
  with those opponents dealt from the top half of hands by the trainer's
  pass-1 ranking (at most 5 of them). That's an unfiltered preflop range,
  not what they'd hold after the betting, and it never goes into all-in EV.

The engine is `plo-engine`'s `equity` binary (JSON lines). Answers are kept in
a file beside the caches, so rebuilding hands doesn't redo them.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

HERO = 0
RANGE = 0.5  # opponents whose cards weren't shown hold the top half of hands
RANGE_LABEL = "unfiltered preflop range"
MAX_RANGED = 5  # plo-engine deals at most this many from a range
RANGE_TRIALS = 20_000
STREETS = ("preflop", "flop", "turn", "river")
BOARD_AT = {"preflop": 0, "flop": 3, "turn": 4, "river": 5}

Engine = Callable[[list[dict]], list[dict]]


def _cents(x: float | None) -> int:
    return round((x or 0) * 100)


def _money(cents: float) -> float:
    return round(cents / 100, 2)


@dataclass
class _Job:
    kind: str  # "street", "range" or "all_in"
    request: dict
    street: str
    seats: list[int]  # the request's hands, in order
    pots: list[int] | None = None  # for all_in: indexes into the hand's pots
    unseen: int = 0  # for range: opponents still in whose cards weren't shown


def _cards(hand: dict, seat: int) -> list[str] | None:
    cards = hand["hero"]["cards"] if seat == HERO else hand["showdown"].get(str(seat))
    return cards if cards and len(cards) == 5 and all(cards) else None


def _folded(hand: dict) -> dict[int, int]:
    """The street index each seat folded on."""
    return {a["seat"]: STREETS.index(a["street"]) for a in hand["actions"] if a["type"] == "FOLD"}


def _put_in(hand: dict) -> dict[int, int]:
    """Cents each seat put in the pots, uncalled bets taken back."""
    put: dict[int, int] = {}
    for a in hand["actions"]:
        put[a["seat"]] = put.get(a["seat"], 0) + _cents(a["amount"])
    for s, v in hand["uncalled"].items():
        put[int(s)] -= _cents(v)
    return put


def _all_in(hand: dict) -> dict[int, int]:
    """The street index each seat went all-in on."""
    went: dict[int, int] = {}
    for a in hand["actions"]:
        if a["all_in"]:
            went.setdefault(a["seat"], STREETS.index(a["street"]))
    return went


def _levels(hand: dict) -> list[tuple[int, list[int]]] | None:
    """Each pot's level (what every player in it put in up to it) and its
    players, main pot first, or None when that doesn't give the hand's pots."""
    put, folded = _put_in(hand), _folded(hand)
    live = {s: v for s, v in put.items() if s not in folded}
    levels, pots, below = sorted(set(live.values())), [], 0
    for level in levels:
        amount = sum(min(v, level) - min(v, below) for v in put.values())
        pots.append((level, amount, sorted(s for s, v in live.items() if v >= level)))
        below = level
    shown = [(_cents(p["amount"]), sorted(p["eligible_seats"])) for p in hand["pots"]]
    if [(a, e) for _, a, e in pots] != shown:
        return None
    return [(level, e) for level, _, e in pots]


def _jobs(hand: dict, ranking: str | None = None) -> tuple[list[_Job], str | None]:
    """The engine requests a hand needs, and why its all-in pots can't be
    valued (None when they can, or it has none). `ranking` names the ranges'
    source; without it there's no equity against a range."""
    jobs: list[_Job] = []
    # Cut at the first unread card: a later card mustn't stand in for it.
    board = hand["board"]
    known_board = board[: board.index(None)] if None in board else board
    folded = _folded(hand)
    dealt = sorted({a["seat"] for a in hand["actions"]})
    for i, street in enumerate(STREETS):
        if len(known_board) < BOARD_AT[street]:
            break
        live = [s for s in dealt if folded.get(s, 9) >= i]
        cards = [_cards(hand, s) for s in live]
        if len(live) >= 2 and all(cards):
            request = {"hands": ["".join(c) for c in cards], "board": "".join(board[: BOARD_AT[street]])}
            jobs.append(_Job("street", request, street, live))
        elif ranking and HERO in live and _cards(hand, HERO) and len(live) >= 2:
            known = [s for s, c in zip(live, cards) if c]
            unseen = len(live) - len(known)
            request = {
                "hands": ["".join(c) for c in cards if c],
                "board": "".join(board[: BOARD_AT[street]]),
                "ranged": min(unseen, MAX_RANGED),
                "range": RANGE,
                "trials": RANGE_TRIALS,
                "seed": 1,
                "ranking": ranking,
            }
            jobs.append(_Job("range", request, street, known, unseen=unseen))

    went = _all_in(hand)
    if not went or HERO in folded or HERO not in dealt:
        return jobs, None
    if hand["flags"]["incomplete"]:
        return jobs, "part of the hand wasn't on screen"
    if hand["flags"]["problems"]:
        return jobs, "the hand doesn't reconcile"
    levels = _levels(hand)
    if levels is None:
        return jobs, "its pots can't be rebuilt from the bets"
    put = _put_in(hand)
    frozen: dict[int, list[int]] = {}  # street index -> pots settled by the runout from then
    below = 0
    for k, (level, players) in enumerate(levels):
        capped = [went[s] for s in players if s in went and put[s] == level]
        left = [i for s, i in folded.items() if put.get(s, 0) > below]  # when those who paid into it and folded did
        below = level
        if len(players) < 2 or HERO not in players or not capped:
            continue
        street = max(capped + left)
        if street < STREETS.index("river"):
            frozen.setdefault(street, []).append(k)
    if not frozen:
        return jobs, None
    if len(board) < 5:
        return jobs, "the board didn't run out"
    if any(not hand["pots"][k]["winners"] for ks in frozen.values() for k in ks):
        return jobs, "it isn't known who won each pot"
    for i, ks in sorted(frozen.items()):
        if len(known_board) < BOARD_AT[STREETS[i]]:
            return jobs, "a board card wasn't read"
        seats = sorted({s for k in ks for s in levels[k][1]})
        cards = [_cards(hand, s) for s in seats]
        if not all(cards):
            return jobs, "someone in the pot didn't show their cards"
        street = STREETS[i]
        request = {
            "hands": ["".join(c) for c in cards],
            "board": "".join(board[: BOARD_AT[street]]),
            "pots": [[seats.index(s) for s in levels[k][1]] for k in ks],
        }
        jobs.append(_Job("all_in", request, street, seats, ks))
    return jobs, None


def _paid_by_pot(hand: dict) -> list[float]:
    """What each pot paid out after rake, in cents.

    The client doesn't say which pot the rake comes from, and it isn't always
    the same one: all from the main pot at 2026-12-25 14-11-22 190 s, from each
    pot by size at 2026-12-12 17-50-07 352 s. So it's solved from what each
    player was paid: pots with the same winners are taken together, and only
    those are split by size. Where the payouts don't settle it, every pot
    pays the rake by its size."""
    pots = hand["pots"]
    amounts = [_cents(p["amount"]) for p in pots]
    groups: dict[frozenset[int], list[int]] = {}
    for k, p in enumerate(pots):
        groups.setdefault(frozenset(p["winners"]), []).append(k)
    won = {int(s): _cents(v) for s, v in hand["won"].items()}
    seats = sorted({s for g in groups for s in g})
    order = list(groups)
    a = np.array([[1 / len(g) if s in g else 0 for g in order] for s in seats])
    b = np.array([won.get(s, 0) for s in seats], float)
    fits = False
    if len(seats) and len(order):
        paid, _, rank, _ = np.linalg.lstsq(a, b, rcond=None)
        sizes = np.array([sum(amounts[k] for k in groups[g]) for g in order], float)
        fits = (
            rank == len(order)  # otherwise many splits fit, and this is just one of them
            and bool(np.all(np.abs(a @ paid - b) <= 1.01))
            and bool(np.all((paid >= -1.01) & (paid <= sizes + 1.01)))
        )
    out = [float(x) for x in amounts]
    if not fits:  # fall back to the rake by size
        rake, total = _cents(hand["rake"]), sum(amounts)
        return [x - rake * x / total if total else x for x in out]
    for g, total_paid in zip(order, paid):
        ks, size = groups[g], sum(amounts[k] for k in groups[g])
        for k in ks:
            out[k] = total_paid * amounts[k] / size if size else 0.0
    return out


def _assemble(hand: dict, done: list[tuple[_Job, dict]], skipped: str | None) -> dict:
    by_street: dict[str, dict[str, float]] = {}
    vs_range: dict[str, dict] = {}
    all_in: list[dict] = []
    errors = [f"{job.street}: {a['error']}" for job, a in done if "error" in a]
    paid_by_pot = _paid_by_pot(hand) if any(job.kind == "all_in" for job, _ in done) else []
    net = hand["result"]["hero_net"]
    ev = None if net is None else _cents(net)
    for job, answer in done:
        if "error" in answer:
            if job.kind == "all_in":
                ev = None
            continue
        if job.kind == "range":
            unseen = job.unseen
            vs_range[job.street] = {
                "hero": round(answer["known"][0], 4),
                "std_error": round(answer["std_error"][0], 4),
                "known": {str(s): round(v, 4) for s, v in zip(job.seats[1:], answer["known"][1:])},
                "ranged": job.request["ranged"],
                **({"unseen": unseen} if unseen > job.request["ranged"] else {}),
            }
            continue
        if job.kind == "street":
            by_street[job.street] = {str(s): round(v, 4) for s, v in zip(job.seats, answer["shares"][0])}
            continue
        for k, shares in zip(job.pots or [], answer["shares"]):
            pot = hand["pots"][k]
            paid = paid_by_pot[k]
            equity = shares[job.seats.index(HERO)]
            won = paid / len(pot["winners"]) if HERO in pot["winners"] else 0
            all_in.append(
                {
                    "street": job.street,
                    "pot": pot["amount"],
                    "equity": {str(s): round(shares[i], 4) for i, s in enumerate(job.seats) if s in pot["eligible_seats"]},
                    "hero_won": _money(won),
                    "hero_ev": _money(equity * paid),
                }
            )
            if ev is not None:
                ev += equity * paid - won
    out: dict = {"by_street": by_street, "all_in": all_in, "hero_ev_net": None if ev is None else _money(ev)}
    if vs_range:
        out["vs_range"] = {"range": f"r{round(RANGE * 100)}", "label": RANGE_LABEL, "by_street": vs_range}
    if skipped:
        out["all_in_skipped"] = skipped
    if errors:
        out["errors"] = errors
    return out


def annotate(hands: list[dict], engine: Engine, ranking: str | None = None) -> None:
    """Adds `equity` to each hand (a dict as `hands.to_json` gives it).
    `ranking` names the ranges' source (see `engine`); without it, no equity
    against a range."""
    planned = [(h, *_jobs(h, ranking)) for h in hands]
    answers = iter(engine([j.request for _, jobs, _ in planned for j in jobs]))
    for hand, jobs, skipped in planned:
        hand["equity"] = _assemble(hand, [(j, next(answers)) for j in jobs], skipped)


def ev_line(hands: list[dict]) -> dict:
    """The session's actual result beside its all-in EV, over hands whose
    result is known."""
    known = [h for h in hands if h["result"]["hero_net"] is not None and h.get("equity") and h["equity"]["hero_ev_net"] is not None]
    pots = [p for h in known for p in h["equity"]["all_in"]]
    return {
        "hands": len(known),
        "all_in_pots": len(pots),
        "hero_net": _money(sum(_cents(h["result"]["hero_net"]) for h in known)),
        "hero_ev_net": _money(sum(_cents(h["equity"]["hero_ev_net"]) for h in known)),
    }


# -- the engine ---------------------------------------------------------------


def find_engine() -> Path | None:
    """`$PLO_ENGINE`, or the release build in this repo's plo-engine."""
    if env := os.environ.get("PLO_ENGINE"):
        built = Path(env).expanduser()
        return built if built.exists() else None
    built = Path(__file__).resolve().parents[3] / "plo-engine" / "target" / "release" / "equity"
    return built if built.exists() else None


def find_ranking() -> Path | None:
    """`$PLO_RANKING`, or the newest trainer dataset's pass-1 CSV."""
    if env := os.environ.get("PLO_RANKING"):
        named = Path(env).expanduser()
        return named if named.exists() else None
    found = sorted(Path.home().glob("plo5-data/*/pass1.csv"))
    return found[-1] if found else None


def ranking_name(path: Path) -> str:
    """What the answers from a ranking are remembered under: its dataset folder and name."""
    return f"{path.parent.name}/{path.name}"


def _key(request: dict) -> str:
    return json.dumps(request, sort_keys=True, separators=(",", ":"))


def engine(binary: Path, memo: Path | None = None, ranking: Path | None = None) -> Engine:
    """Runs `binary` once per batch, skipping requests already answered in
    `memo` (a JSON-lines file it adds to). `ranking` is the pass-1 CSV that
    range requests are cut from."""
    known: dict[str, dict] = {}
    if memo and memo.exists():
        for line in memo.read_text().splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:  # a run stopped while writing: that answer is worked out again
                continue
            known[row["key"]] = row["answer"]

    def run(requests: list[dict]) -> list[dict]:
        todo = list(dict.fromkeys(k for r in requests if (k := _key(r)) not in known))
        if todo:
            lines = "".join(json.dumps({"id": i, **json.loads(k)}) + "\n" for i, k in enumerate(todo))
            args = [str(binary), *(["--ranking", str(ranking)] if ranking else [])]
            done = subprocess.run(args, input=lines, capture_output=True, text=True, check=True)
            answers = [json.loads(line) for line in done.stdout.splitlines()]
            if len(answers) != len(todo):
                raise RuntimeError(f"{binary}: {len(todo)} requests, {len(answers)} answers\n{done.stderr}")
            fresh = {}
            for k, a in zip(todo, answers):
                a.pop("id", None)
                known[k] = fresh[k] = a
            if memo:
                memo.parent.mkdir(parents=True, exist_ok=True)
                with memo.open("a") as f:
                    for k, a in fresh.items():
                        if "error" not in a:
                            f.write(json.dumps({"key": k, "answer": a}) + "\n")
        return [known[_key(r)] for r in requests]

    return run
