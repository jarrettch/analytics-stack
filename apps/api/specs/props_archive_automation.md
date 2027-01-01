# Nightly NBA props export to S3

_Created: 2026-12-31. Status: live, with the schedule on since 2027-01-01._

Follows `props_parquet_archive.md`, which covers the archive, the closing-lines
table and the trim. Today a person has to export, sync to S3, verify and trim
every two weeks. This automates everything up to the trim. It deletes nothing.

## What runs each night

| When (ET) | Where | What |
|---|---|---|
| 04:00 | Supabase `pg_cron` | Save yesterday's opening and closing lines |
| 04:30 | AWS Lambda | Copy newly settled dates to S3 |

Both are clear of the props sweeps (08:07 to 22:45).

**Closing lines stay in Supabase.** `ops.save_nba_player_prop_lines` already
does the work, so a cron job is enough and the Lambda needs no write access.
Saving nightly means grading won't run two weeks behind. The trim saves the
same lines again before deleting, which changes nothing. The job uses the
existing UTC pattern (`0 8,9 * * *` with `ops.in_et_hours`), and the schedule
test covers it. At launch, run it once for each date since 2026-12-15.

## The export

EventBridge Scheduler (in `America/New_York`, so daylight saving needs no
edits) starts the Lambda, which:

1. reads `manifest.json` from S3
2. lists dates in Postgres that are at least two days old and not in it
3. for each date, reads the rows with one `COPY`, writes the Parquet file and
   checks it against the rows, using the exporter's existing checks
4. uploads the file with its SHA-256, which S3 checks on arrival
5. adds that date to the manifest, then moves to the next date

Each manifest write goes through only if nobody else changed it since this run
last read or wrote it. If a run dies partway, finished dates stay recorded and
the next run picks up from there. If nights are missed, the next run catches up.

A night with no new dates counts as a success. An empty table or a missing
manifest doesn't: either one fails the run. Without that, a permissions mistake
would look like a quiet night forever, because row-level security returns zero
rows rather than an error. The table really will be empty in the offseason, so
turn off the schedule and the 26-hour alarm after the last trim in the summer
(one setting, `schedule_enabled`).

**`COPY` replaces the paged REST reads**, in the script as well as the Lambda.
The count and rows come from one read-only snapshot, so the recount, retry,
backslash and sweep-pause code goes away. On the laptop, the script now needs
`DATABASE_URL` instead of the Supabase API key. Tested 2026-12-31 on 12-18 and
12-27: files identical to the archived ones, in 4 and 6 seconds.

S3 becomes the main copy. The laptop pulls it down with `aws s3 sync` and stays
the second one.

## Access

- **Postgres:** a new role, `props_archiver`, that can read
  `nba_player_prop_odds` and none of our other tables. It needs a select grant and its own row-level security
  policy on that table; today's only policy is for `service_role`. It connects
  as `props_archiver.<project ref>` through the session pooler, because the
  direct connection needs IPv6. The migration creates it without a password;
  that is set by hand. One exception: Supabase lets every login reach `pg_net`'s
  tables, which hold the GitHub dispatch token for a moment each time a collector
  is started, and that can't be revoked. The token can only run Actions on this
  repo. Treat this password as equally private.
- **Password:** an encrypted Parameter Store value, also set by hand, so it
  never reaches git or Terraform's state.
- **Lambda:** can read that one value, read and write under `props/`, and write
  its logs. It can't delete anything, and the bucket keeps old versions.
- **Repo:** it's public, so the bucket name and alert email go in gitignored
  files.

## Alerts

Two CloudWatch alarms send email:

- **The Lambda failed.** Fires within minutes of a crash or timeout, and again
  each night it fails.
- **No success for 26 hours.** Counts runs minus failures, which AWS already
  records for every Lambda. This catches what the first can't, such as a schedule that never starts. It is
  26 one-hour periods, with missing data counted as a failure.

A failure loses nothing: raw rows stay in Postgres for at least two weeks, and
the trim refuses any date that isn't in the archive.

## Terraform

In `infra/props-archive/`: the Lambda and its role, the schedule, the alarms and
email topic, log retention (30 days), a $1 budget alert, and the existing
bucket, imported rather than recreated and set to `prevent_destroy`. State is
kept in the same bucket, with S3 locking, under a prefix the Lambda can't
reach. Applied by hand from the laptop.

The Lambda is Python 3.13 on arm64 with 1 GB of memory and a five-minute
timeout. If it fails, Lambda tries twice more. The package is about 27 MB
zipped, under the 50 MB limit for a direct upload, so it needs no container
image. Build it for `manylinux_2_28`: `manylinux2014` silently installs DuckDB
1.2 instead of 2.0. Pin DuckDB to the same version in the Lambda and the
script, or the same rows may not produce identical files.

## Cost

Under $0.05 a month: about 10 MB of S3 storage, and one short run a night
against Lambda's free 400,000 GB-seconds a month. Parameter Store, the
schedule, the alarms and the emails stay inside their free allowances. Secrets
Manager ($0.40 a month per secret) and anything always-on are avoided.

**The AWS account is on the free plan, which ends 2027-06-30.** The account
then closes, and AWS erases it 90 days later. Upgrading is free and usage-based.
Upgrade by 2027-06-01, or accept that the laptop has the only copy.

## Build order

1. Done 2026-12-31: the exporter uses `COPY` and reads and writes S3. All 12
   dates in both Postgres and the archive came out identical.
2. Done 2026-12-31: the read-only role and the nightly lines job are in
   production, and lines are saved through December 30.
3. Done 2027-01-01: Terraform, then one run by hand. It added December 28–30 in
   5 seconds, using 331 MB of memory, and the files were identical to a local
   export of the same dates.
4. Done 2027-01-01: pointed the Lambda at a password that doesn't exist. It
   failed, retried twice, and the email arrived. AWS's emails can land in spam.
5. Done 2027-01-01: the schedule and the 26-hour alarm are on.

## Not included

- **Automatic trim.** Its own change, after about a week of clean exports.
  Until then, trim by hand from the S3 manifest.
- **NFL.** The same export would work, but nothing is trimmed there yet.
- **Deploying from GitHub Actions.**
