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
date and records it in `manifest.json`. It is read-only against Supabase. A
date is recorded only if the rows fetched match Supabase's exact count before
and after, ids are unique, and the file read back equals the rows fetched. It
pauses during the props sweeps so its reads don't compete with collection.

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
and the provider timestamps for both. It stores no win/loss; grading compares
a box score with whichever line the view needs.

Usable rows follow the existing close rule: active, not stale, main line,
`combo_check` null or passed, first seen before `starts_at`. The open is the
line on the row first seen earliest. The close is the line on the row *last
confirmed* latest, by `coalesce(last_provider_timestamp, provider_timestamp)`:
a line that moves away and returns extends its original row, so ordering by
`provider_timestamp` gave 175 of 82,918 cells the wrong close. Both prices
come from that line, and a side never seen at it stays null.

Late capture matters: a "close" last seen hours before tip isn't a true
close. Keep the timestamp so views can apply the 90-minute window.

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

## Before the next trim (around 2027-01-06)

These need a new migration, because 20261230000000 is already applied. Nothing
reads `nba_player_prop_lines` yet.

- **Stale opposing price.** `close_seen_at` covers both sides, but one side can
  have been last seen at that line hours earlier. In 1,197 of the 64,227 saved
  rows (1,189 FanDuel), the close is within 90 minutes of tip and one side's
  price is older than that. Add a last-seen time per side, and backfill the
  saved rows from the Parquet files.
- **DraftKings over prices.** From 12-22, some come from a second market id
  with no matching under: 934 of 4,306 closing cells from 12-22 to 12-27 pair
  prices from two markets, against 1 of 31,859 through 12-14. Decide which
  market the closing over should come from. FanDuel uses separate market ids
  for ordinary pairs, so a plain same-market rule would be wrong there.
- **Confirmed after tip.** A run last confirmed after `starts_at` can outrank
  the real pregame close, and `close_seen_at` is then set to `starts_at`. No
  archived row has this yet. Rank such a run by when it was first seen.
- List the columns in the insert into `nba_player_prop_lines`, and add
  `is_main_line` to the observed-close rule in the `provider_timestamp`
  comment.

## Later

- Schedule it: EventBridge, Lambda and S3 in Terraform, with a failure alarm.
  Until then, run steps 1 and 4 by hand every week or two.
- NFL: the exporter supports it; the lines table needs a shape for scorer
  markets, which have no line or side.
- Settlement from box scores, when the player history view is built.
- Lines can be rebuilt for any trimmed date from the Parquet files.
