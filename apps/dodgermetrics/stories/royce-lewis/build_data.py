#!/usr/bin/env python3
"""Freeze the data behind the Royce Lewis story.

Reads files downloaded by hand from Baseball Savant and writes data.json next to
this script. The story reads only data.json, so rerunning this is a deliberate
step, not part of the build.

    python3 build_data.py <folder>

The folder holds 2023.csv through 2026.csv, one per season, from
  https://baseballsavant.mlb.com/statcast_search/csv?all=true&hfSea=YEAR%7C&player_type=batter&batters_lookup%5B%5D=668904&type=details
and parks.json, from
  https://baseballsavant.mlb.com/leaderboard/home-runs?type=details&player_id=668904&year=2026&player_type=Batter&cat=xhr
"""
import csv
import json
import math
import sys
from pathlib import Path

SWINGS = {
    "swinging_strike", "swinging_strike_blocked", "foul", "foul_tip", "hit_into_play",
}
MISSES = {"swinging_strike", "swinging_strike_blocked", "foul_tip"}
FASTBALLS = {"FF", "SI", "FC"}
BREAKING = {"SL", "ST", "CU", "KC", "SV", "CS"}
CONTACT_POINT = "intercept_ball_minus_batter_pos_y_inches"

# label, first date, last date
PERIODS = [
    ("2023", "2023-01-01", "2023-12-31"),
    ("2024", "2024-01-01", "2024-12-31"),
    ("2025, first half", "2025-01-01", "2025-07-14"),
    ("2025, second half", "2025-07-15", "2025-12-31"),
    ("2026, before the demotion", "2026-01-01", "2026-05-19"),
    ("2026, after the recall", "2026-06-06", "2026-12-31"),
]


def season(path):
    with path.open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r["game_type"] == "R"]
    return sorted(rows, key=lambda r: (
        r["game_date"], int(r["at_bat_number"]), int(r["pitch_number"])
    ))


def group(row):
    if row["pitch_type"] in FASTBALLS:
        return "fastball"
    return "breaking" if row["pitch_type"] in BREAKING else "offspeed"


def mean(values):
    return sum(values) / len(values)


def swing_periods(pitches):
    periods = []
    for label, first, last in PERIODS:
        swings = [
            p for p in pitches
            if first <= p["game_date"] <= last and p["description"] in SWINGS
        ]
        # Below 50 mph is a check swing, not a real attempt.
        tracked = [
            p for p in swings
            if p[CONTACT_POINT] and p["bat_speed"] and float(p["bat_speed"]) >= 50
        ]
        breaking = [p for p in swings if group(p) == "breaking"]
        periods.append({
            "label": label,
            "contactPoint": round(mean([float(p[CONTACT_POINT]) for p in tracked]), 1),
            "batSpeed": round(mean([float(p["bat_speed"]) for p in tracked]), 1),
            "breakingSwings": len(breaking),
            "breakingMissRate": round(
                mean([p["description"] in MISSES for p in breaking]), 3
            ),
            # [contact point in inches, pitch group, missed]
            "swings": [
                [round(float(p[CONTACT_POINT]), 1), group(p)[0], int(p["description"] in MISSES)]
                for p in tracked
            ],
        })
    return periods


def batted_balls(pitches, park_calls):
    parks = {}
    for ball in park_calls:
        parks.setdefault((ball["game_pk"], ball["launch_angle"]), []).append(ball)

    balls = []
    matched = 0
    for p in pitches:
        if p["type"] != "X":
            continue
        angle = math.degrees(
            math.atan2(float(p["hc_x"]) - 125.42, 198.27 - float(p["hc_y"]))
        )
        calls = [
            b for b in parks.get((p["game_pk"], p["launch_angle"]), [])
            if abs(float(b["exit_velocity"]) - float(p["launch_speed"])) <= 1
        ]
        assert len(calls) <= 1, calls
        call = calls[0] if calls else None
        matched += bool(call)
        # The pitch data stops at the wall or the glove. The park feed has the
        # full carry, which is the distance that matters for a home run.
        distance = call["hr_distance"] if call else p["hit_distance_sc"]
        balls.append({
            "date": p["game_date"],
            "result": p["events"],
            "angle": round(angle, 1),
            "distance": int(distance or 0),
            "homeRun": p["events"] == "home_run",
            "targetField": bool(call and call["min"] == "1"),
            "dodgerStadium": bool(call and call["lad"] == "1"),
            "parks": int(call["ct"]) if call else 0,
        })
    assert matched == sum(map(len, parks.values())), "unmatched park calls"
    return balls


def main():
    raw = Path(sys.argv[1])
    seasons = {year: season(raw / f"{year}.csv") for year in (2023, 2024, 2025, 2026)}
    data = {
        "periods": swing_periods([p for rows in seasons.values() for p in rows]),
        "balls": batted_balls(
            seasons[2026], json.loads((raw / "parks.json").read_text())
        ),
    }
    out = Path(__file__).with_name("data.json")
    out.write_text(json.dumps(data, separators=(",", ":")) + "\n")
    for p in data["periods"]:
        print(p["label"], p["batSpeed"], p["contactPoint"], p["breakingMissRate"],
              p["breakingSwings"], len(p["swings"]))
    b = data["balls"]
    print(len(b), "balls", *(f"{k}={sum(x[k] for x in b)}"
                             for k in ("homeRun", "targetField", "dodgerStadium")))
    print([x for x in b if x["dodgerStadium"] and not x["homeRun"]])


if __name__ == "__main__":
    main()
