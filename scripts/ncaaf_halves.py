#!/usr/bin/env python3
"""Print a college football team's season split by half, from ESPN.

For each completed game: quarter scoring, 1H / 2H / OT margin, final margin,
and the full-game line ESPN shows (its first pickcenter provider, usually
DraftKings, and usually the closing number). Dates are ET, and bowl and
CFP games are included.

ESPN carries no 1H lines, so the "1H vs half line" column compares the 1H
margin with half the full-game spread. It is a rough proxy, not a graded
1H ATS record.

    python3 scripts/ncaaf_halves.py utah
    python3 scripts/ncaaf_halves.py 254 --season 2025
"""
import argparse
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

BASE = "https://site.api.espn.com/apis/site/v2/sports/football/college-football"
ET = ZoneInfo("America/New_York")
REGULAR, POSTSEASON = 2, 3


def get(client, path, **params):
    r = client.get(f"{BASE}/{path}", params=params)
    r.raise_for_status()
    return r.json()


def et_date(iso):
    """ESPN dates are UTC; night kickoffs belong to the previous ET day."""
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ET).date().isoformat()


def team_line(pickcenter, team_side):
    """The team's full-game spread (negative = favored), or None.

    ESPN's pickcenter `spread` is the home team's line.
    """
    pc = (pickcenter or [{}])[0]
    if pc.get("spread") is None:
        return None
    return pc["spread"] if team_side == "home" else -pc["spread"]


def game_row(summary, team_id):
    comp = summary["header"]["competitions"][0]
    if not comp["status"]["type"]["completed"]:
        return None
    # Key by team id, never list position (ESPN lists home first).
    us = next(c for c in comp["competitors"] if c["team"]["id"] == team_id)
    them = next(c for c in comp["competitors"] if c is not us)
    uq = [int(float(l["displayValue"])) for l in us.get("linescores", [])]
    tq = [int(float(l["displayValue"])) for l in them.get("linescores", [])]
    if len(uq) < 4 or len(tq) < 4:
        return None
    line = team_line(summary.get("pickcenter"), us["homeAway"])
    final = int(us["score"]) - int(them["score"])
    return {
        "date": et_date(comp["date"]),
        "opp": ("vs " if us["homeAway"] == "home" else "@ ") + them["team"]["abbreviation"],
        "uq": uq,
        "tq": tq,
        "h1": sum(uq[:2]) - sum(tq[:2]),
        "h2": sum(uq[2:4]) - sum(tq[2:4]),
        "ot": sum(uq[4:]) - sum(tq[4:]),
        "final": final,
        "line": line,
        "total": ((summary.get("pickcenter") or [{}])[0]).get("overUnder"),
        "h1_pts": sum(uq[:2]) + sum(tq[:2]),
        "pts": int(us["score"]) + int(them["score"]),
    }


def ats(margin, line):
    if line is None:
        return ""
    x = margin + line
    return "W" if x > 0 else "L" if x < 0 else "P"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("team", help="ESPN team id or slug, e.g. 254 or utah")
    ap.add_argument("--season", type=int, help="season year (default: ESPN's current)")
    args = ap.parse_args()

    with httpx.Client(timeout=20, follow_redirects=True) as client:
        team = get(client, f"teams/{args.team}")["team"]
        params = {"season": args.season} if args.season else {}
        # The schedule defaults to the regular season; bowls and the CFP are
        # season type 3. Conference title games are in type 2.
        events = []
        for seasontype in (REGULAR, POSTSEASON):
            sched = get(client, f"teams/{team['id']}/schedule", seasontype=seasontype, **params)
            events += sched.get("events", [])
        rows, upcoming = [], []
        for ev in sorted(events, key=lambda e: e["date"]):
            status = ev["competitions"][0]["status"]["type"]
            if not status["completed"]:
                if status.get("state") == "pre" and status.get("name") != "STATUS_POSTPONED":
                    upcoming.append(ev)
                continue
            row = game_row(get(client, "summary", event=ev["id"]), team["id"])
            if row:
                rows.append(row)

    rows.sort(key=lambda r: r["date"])
    print(f"{team['displayName']} — by half\n")
    hdr = f"{'date':10} {'opp':9} {'Team Q':14} {'Opp Q':14} {'1H':>4} {'2H':>4} {'OT':>3} {'Fin':>4} {'Line':>6} {'ATS':>3} {'1H-½L':>6} {'1Hpts':>5} {'Pts':>4} {'O/U':>5}"
    print(hdr)
    for r in rows:
        half = "" if r["line"] is None else f"{r['h1'] + r['line'] / 2:+.1f}"
        print(
            f"{r['date']} {r['opp']:9} {'-'.join(map(str, r['uq'])):14} {'-'.join(map(str, r['tq'])):14} "
            f"{r['h1']:+4d} {r['h2']:+4d} {r['ot'] if len(r['uq']) > 4 else '':>3} {r['final']:+4d} "
            f"{'' if r['line'] is None else r['line']:>6} {ats(r['final'], r['line']):>3} {half:>6} "
            f"{r['h1_pts']:>5} {r['pts']:>4} {r['total'] or '':>5}"
        )
    if not rows:
        print("no completed games")
        return 0

    n = len(rows)
    w = sum(r["h1"] > 0 for r in rows)
    l = sum(r["h1"] < 0 for r in rows)
    lined = [r for r in rows if r["line"] is not None]
    beat = sum(r["h1"] + r["line"] / 2 > 0 for r in lined)
    print(
        f"\n1H won {w}, lost {l}, tied {n - w - l} | avg 1H margin {sum(r['h1'] for r in rows) / n:+.1f}, "
        f"avg 2H {sum(r['h2'] for r in rows) / n:+.1f}"
    )
    if lined:
        print(f"1H margin beat half the full-game line in {beat} of {len(lined)} (proxy, not real 1H lines)")
    for ev in upcoming[:1]:
        print(f"next: {et_date(ev['date'])} ET  {ev['name']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
