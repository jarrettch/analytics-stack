# Player props: Parquet archive, opening/closing lines, two-week trim

_Created: 2026-12-29. Status: live for NBA. First trim ran 2026-12-30: 677,380
rows through 2026-12-14 removed, database 524 MB to 275 MB._

## Problem

The Supabase free plan caps the database at 500 MB per project. On 2026-12-29
the project was at 523 MB: `nba_player_prop_odds` held about 902k rows and was growing about 22k a day.
Nothing in the site or API reads the history yet; `props-check.py` in the
sports repo reads one current date at a time.

Keep the full history in Parquet, keep a small opening/closing lines table in
Postgres, and hold only two weeks of raw rows in Postgres.

## 1. Export (built)

`scripts/archive_player_props.py --league nba|nfl` writes one file per game
date and records it in `manifest.json`, in a local folder or directly in S3
(`--out s3://<bucket>/props`). It only reads Postgres, through `DATABASE_URL`.
Counts and rows come from one snapshot, and a date is recorded only if they
match, ids are unique, and the file read back equals the rows fetched. In S3, a
run can't overwrite a manifest that another run has changed.

NBA run on 2026-12-29: 59 dates (2026-10-26 to 2026-12-27), 867,351 rows,
10 MB.

## 2. Durable storage

Private S3 bucket in us-east-2 with public access blocked and versioning on,
under `props/league=nba/`. Its name is not recorded here because the repo is
public. Never a GitHub Release: this is paid provider data.

Before each trim, sync the archive up, download it to a new folder, and run
`archive_player_props.py --league nba --verify <folder>`.

## 3. Opening and closing lines table

`nba_player_prop_lines`, one row per game date, matchup, player, market and
book: opening line with over/under odds, closing line with over/under odds,
and when each was seen, including the closing over and under separately. It
stores no win/loss; grading compares
a box score with whichever line the view needs.

Usable rows follow the existing close rule: active, not stale, main line,
`combo_check` null or passed, first seen before `starts_at`. The open is the
line on the row first seen earliest. The close is the line on the row *last
confirmed* latest before tip: a line that moves away and returns extends its
original row, so ordering by `provider_timestamp` gave 175 of 82,918 cells the
wrong close. A row confirmed at or after tip counts from when it was first
seen, because its last pregame confirmation is lost. Both prices come from the
closing line, and a side never seen at it stays null: 3,318 of 82,918 closes
have no under and 128 have no over.

Late capture matters: a "close" last seen hours before tip isn't a true
close, and one side can be much older than the other. In 1,197 of the first
64,227 saved lines (1,189 FanDuel), the close is within 90 minutes of tip but
one side's price is older than that. Views should apply the 90-minute window
to `close_over_seen_at` and `close_under_seen_at` before pairing the prices.

DraftKings prices are paired across market ids on purpose. From about 12-19 it
lists a second, over-only market, and a sweep usually returns the over from
one market or the other while the under stays put. Of 935 closes from 12-19 to
12-27 that pair two markets, 889 had both sides last seen in the same sweep,
and their implied odds add up to about 106.5%, against 106.8% for same-market
pairs. Requiring one market would swap 790 of those overs for older ones,
typically by an hour, and drop 145 unders.

Measured on the archive: about 83k rows for 59 dates.

## 4. Trim

`ops.trim_nba_player_props` takes the manifest and works through its dates,
oldest first. It skips dates inside the last 14 days and dates already
trimmed. The cutoff moves at midnight ET, so to trim an exact range, pass a
manifest holding only those dates. For each date, in one transaction,
`ops.trim_nba_player_props_on`:

1. refuses dates inside the last 14 days
2. refuses if the live count or id range differs from the manifest
3. writes that date's opening/closing rows, and refuses if there are none
4. disables the append-only trigger, deletes the date, re-enables it

A refusal stops the run. Earlier dates stay trimmed, and the bad date needs a
look before anything newer is deleted.

It commits per date, like `ops.collapse_player_prop_repeats`. Then
`vacuum full public.nba_player_prop_odds`, because deletes alone don't lower
the reported size. Run from psql over the session pooler, never the SQL
editor, between 23:00 and 08:00 ET.

Rehearsed on local PostgreSQL 16 with the full archive: trimming through
2026-12-14 removed 677,380 rows, took the table from 328 MB to 71 MB after the
vacuum, and added 16 MB of lines (64,227 rows). Net, about 240 MB.

After that, NBA should level off: a rolling two weeks of raw rows, plus the
lines table.

## Later

- Schedule it: EventBridge, Lambda and S3 in Terraform, with a failure alarm.
  Until then, run steps 1 and 4 by hand every week or two.
- NFL: the exporter supports it; the lines table needs a shape for scorer
  markets, which have no line or side.
- Settlement from box scores, when the player history view is built.
- Lines can be rebuilt for any trimmed date from the Parquet files.
