#!/usr/bin/env python3
"""A college football team's season, game by game, from ESPN's site API.

    python3 scripts/ncaaf_team.py halves utah             # 1H/2H margins vs the spread
    python3 scripts/ncaaf_team.py totals "jacksonville state"   # total, 1H and 1Q points vs the O/U
    python3 scripts/ncaaf_team.py players texas-tech       # the team's passing, rushing, receiving
    python3 scripts/ncaaf_team.py players texas-tech --opp # what opponents did against it

A team is an ESPN id (254), abbreviation (UTAH), slug (georgia-tech) or name
(Georgia Tech). `--season` picks a past year.

Dates are ET; ESPN returns UTC, which puts night kickoffs on the next day.
Bowl and CFP games are included. Lines are ESPN's first pickcenter provider
(usually DraftKings, and usually the closing number); ESPN has no 1H or 1Q
lines, and little pickcenter data for past seasons. Box-score rushing counts
sack yardage, so pocket QBs can show negative rushing.
"""
import argparse
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from statistics import median
from zoneinfo import ZoneInfo

import httpx

BASE = "https://site.api.espn.com/apis/site/v2/sports/football/college-football"
ET = ZoneInfo("America/New_York")
REGULAR, POSTSEASON = 2, 3


def get(client, path, **params):
    r = client.get(f"{BASE}/{path}", params=params)
    r.raise_for_status()
    return r.json()


def et_dt(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ET)


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def resolve_team(client, query):
    """Match an id, abbreviation, slug, school name or full name."""
    teams = [t["team"] for t in get(client, "teams", limit=1000)["sports"][0]["leagues"][0]["teams"]]
    q = slug(query)
    for key in ("id", "abbreviation", "slug", "location", "displayName"):
        hits = [t for t in teams if slug(t.get(key, "")) == q]
        if len(hits) == 1:
            return hits[0]
    hits = [t for t in teams if t["slug"].startswith(q + "-") or slug(t["location"]).startswith(q)]
    if len(hits) == 1:
        return hits[0]
    names = ", ".join(sorted(t["displayName"] for t in hits)) or "none"
    sys.exit(f"team {query!r} is ambiguous or unknown (matches: {names})")


class Game:
    """One completed game, seen from `team_id`'s side."""

    def __init__(self, summary, team_id):
        self.summary = summary
        comp = summary["header"]["competitions"][0]
        self.us = next(c for c in comp["competitors"] if c["team"]["id"] == team_id)
        self.them = next(c for c in comp["competitors"] if c is not self.us)
        self.date = et_dt(comp["date"])
        self.neutral = comp.get("neutralSite", False)
        self.opp = ("vs " if self.us["homeAway"] == "home" else "@ ") + self.them["team"]["abbreviation"]
        self.score = f"{self.us.get('score', '')}-{self.them.get('score', '')}"
        q = lambda c: [int(float(l["displayValue"])) for l in c.get("linescores", [])]
        self.uq, self.tq = q(self.us), q(self.them)
        self.pc = (summary.get("pickcenter") or [{}])[0]

    @property
    def has_quarters(self):
        return len(self.uq) >= 4 and len(self.tq) >= 4

    @property
    def line(self):
        """Our full-game spread (negative = favored); pickcenter `spread` is the home team's."""
        if self.pc.get("spread") is None:
            return None
        return self.pc["spread"] if self.us["homeAway"] == "home" else -self.pc["spread"]

    @property
    def total_line(self):
        return self.pc.get("overUnder")

    def box(self, side):
        """{category: [(name, {label: value})]} for 'us' or 'them'."""
        team_id = (self.us if side == "us" else self.them)["team"]["id"]
        block = next((p for p in self.summary.get("boxscore", {}).get("players", []) if p["team"]["id"] == team_id), None)
        out = {}
        for group in (block or {}).get("statistics", []):
            out[group["name"]] = [(a["athlete"]["displayName"], dict(zip(group["labels"], a["stats"]))) for a in group["athletes"]]
        return out


def season(client, team, year):
    """(completed games, upcoming events) for the regular season plus postseason."""
    params = {"season": year} if year else {}
    events = []
    for seasontype in (REGULAR, POSTSEASON):
        events += get(client, f"teams/{team['id']}/schedule", seasontype=seasontype, **params).get("events", [])
    events.sort(key=lambda e: e["date"])
    done, upcoming = [], []
    for ev in events:
        status = ev["competitions"][0]["status"]["type"]
        if status["completed"]:
            done.append(ev)
        elif status.get("state") == "pre" and status.get("name") != "STATUS_POSTPONED":
            upcoming.append(ev)
    with ThreadPoolExecutor(max_workers=8) as pool:
        summaries = list(pool.map(lambda ev: get(client, "summary", event=ev["id"]), done + upcoming[:1]))
    games = [Game(s, team["id"]) for s in summaries[: len(done)]]
    nxt = Game(summaries[-1], team["id"]) if upcoming else None
    return games, nxt


def print_next(nxt):
    if not nxt:
        return
    where = "neutral" if nxt.neutral else ("home" if nxt.us["homeAway"] == "home" else "away")
    print(f"\nnext: {nxt.date:%a %m/%d %I:%M %p} ET {nxt.opp} ({where}) | "
          f"{nxt.pc.get('details', 'no line')} O/U {nxt.total_line or '-'}")


def signed(n):
    return f"{n:+d}"


# --- halves ----------------------------------------------------------------


def cmd_halves(games, nxt, args):
    print(f"{'date':5} {'opp':9} {'score':7} {'Team Q':14} {'Opp Q':14} {'1H':>4} {'2H':>4} {'OT':>3} {'Fin':>4} {'Line':>6} {'ATS':>3} {'1H-½L':>6}")
    rows = []
    for g in games:
        if not g.has_quarters:
            continue
        h1 = sum(g.uq[:2]) - sum(g.tq[:2])
        h2 = sum(g.uq[2:4]) - sum(g.tq[2:4])
        ot = sum(g.uq[4:]) - sum(g.tq[4:])
        fin = sum(g.uq) - sum(g.tq)
        line = g.line
        ats = "" if line is None else "W" if fin + line > 0 else "L" if fin + line < 0 else "P"
        half = "" if line is None else f"{h1 + line / 2:+.1f}"
        rows.append((h1, h2, fin, line))
        print(f"{g.date:%m/%d} {g.opp:9} {g.score:7} {'-'.join(map(str, g.uq)):14} {'-'.join(map(str, g.tq)):14} "
              f"{signed(h1):>4} {signed(h2):>4} {(signed(ot) if len(g.uq) > 4 else ''):>3} {signed(fin):>4} "
              f"{'' if line is None else line:>6} {ats:>3} {half:>6}")
    if rows:
        n = len(rows)
        lined = [r for r in rows if r[3] is not None]
        print(f"\n1H won {sum(r[0] > 0 for r in rows)}, lost {sum(r[0] < 0 for r in rows)}, tied {sum(r[0] == 0 for r in rows)} | "
              f"avg 1H {sum(r[0] for r in rows) / n:+.1f}, avg 2H {sum(r[1] for r in rows) / n:+.1f}")
        if lined:
            print(f"1H beat half the full-game line in {sum(r[0] + r[3] / 2 > 0 for r in lined)} of {len(lined)} "
                  "(proxy, not real 1H lines)")
        total_fin = sum(r[2] for r in rows)
        if total_fin > 0:
            print(f"share of season margin built in the 1H: {sum(r[0] for r in rows) / total_fin:.0%}")
    print_next(nxt)


# --- totals ----------------------------------------------------------------


def over_count(values, line):
    return f"{sum(v > line for v in values)}/{len(values)} over, {sum(v < line for v in values)} under"


def cmd_totals(games, nxt, args):
    print(f"{'date':5} {'opp':9} {'score':7} {'1Q':>3} {'1H':>3} {'2H':>3} {'Tot':>4} {'O/U':>5} {'res':>3}")
    q1s, h1s, tots, results = [], [], [], []
    for g in games:
        if not g.has_quarters:
            continue
        q1 = g.uq[0] + g.tq[0]
        h1 = sum(g.uq[:2]) + sum(g.tq[:2])
        tot = sum(g.uq) + sum(g.tq)
        ou = g.total_line
        res = "" if ou is None else "O" if tot > ou else "U" if tot < ou else "P"
        q1s.append(q1), h1s.append(h1), tots.append(tot)
        if res:
            results.append(res)
        print(f"{g.date:%m/%d} {g.opp:9} {g.score:7} {q1:>3} {h1:>3} {tot - h1:>3} {tot:>4} {ou or '':>5} {res:>3}")
    if tots:
        print(f"\nvs ESPN O/U: {results.count('O')}-{results.count('U')}-{results.count('P')} | "
              f"median total {median(tots):g}, 1H {median(h1s):g}, 1Q {median(q1s):g}")
        for label, values, line in (("game", tots, args.total), ("1H", h1s, args.h1), ("1Q", q1s, args.q1)):
            if line is not None:
                print(f"{label} {line}: {over_count(values, line)}")
    print_next(nxt)


# --- players ---------------------------------------------------------------


def cmd_players(games, nxt, args):
    side = "them" if args.opp else "us"
    for g in games:
        box = g.box(side)
        passing = [f"{n} {p.get('C/ATT', '')} {p.get('YDS', '')}y {p.get('TD', '0')}TD {p.get('INT', '0')}INT"
                   for n, p in box.get("passing", []) if p.get("C/ATT", "0/0").split("/")[-1] not in ("0", "1", "2")]
        rushing = [f"{n} {r.get('CAR')}-{r.get('YDS')} {r.get('TD', '0')}TD" for n, r in box.get("rushing", [])[: args.top]]
        receiving = [f"{n} {r.get('REC')}-{r.get('YDS')} {r.get('TD', '0')}TD" for n, r in box.get("receiving", [])[: args.top]]
        print(f"{g.date:%m/%d} {g.opp:9} {g.score:7}")
        print(f"   pass: {'; '.join(passing) or '-'}")
        print(f"   rush: {'; '.join(rushing) or '-'}")
        if args.receiving:
            print(f"   rec:  {'; '.join(receiving) or '-'}")
    print_next(nxt)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("team", help="ESPN id, abbreviation, slug or name")
    common.add_argument("--season", type=int, help="season year (default: ESPN's current)")
    sub.add_parser("halves", parents=[common], help="1H/2H/OT margins vs the full-game spread")
    t = sub.add_parser("totals", parents=[common], help="total, 1H and 1Q points vs the O/U")
    t.add_argument("--total", type=float, help="count games over/under this full-game total")
    t.add_argument("--h1", type=float, help="count games over/under this 1H total")
    t.add_argument("--q1", type=float, help="count games over/under this 1Q total")
    p = sub.add_parser("players", parents=[common], help="passing, rushing (and receiving) by game")
    p.add_argument("--opp", action="store_true", help="show opponents' players against this team")
    p.add_argument("--top", type=int, default=4, help="rushers/receivers per game (default 4)")
    p.add_argument("--receiving", action="store_true", help="also show receivers")
    args = ap.parse_args()

    with httpx.Client(timeout=20, follow_redirects=True) as client:
        team = resolve_team(client, args.team)
        games, nxt = season(client, team, args.season)
    print(f"{team['displayName']} ({team['abbreviation']}, ESPN id {team['id']})"
          + (" — opponents' players" if getattr(args, "opp", False) else "") + "\n")
    if not games:
        print("no completed games")
    {"halves": cmd_halves, "totals": cmd_totals, "players": cmd_players}[args.cmd](games, nxt, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
