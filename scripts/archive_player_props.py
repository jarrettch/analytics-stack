#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb>=1.1", "httpx", "python-dotenv"]
# ///
"""Copy settled player-props history from Supabase to Parquet, one file per date.

Read-only against Supabase: this never deletes anything. A date is in the
archive only once its file has been read back and matched to the rows fetched,
and it appears in manifest.json.

    uv run scripts/archive_player_props.py --league nba
    uv run scripts/archive_player_props.py --league nba --since 2026-12-01 --until 2026-12-10

    uv run scripts/archive_player_props.py --league nba --verify ~/Downloads/props-archive

--verify checks a downloaded copy against the local manifest's hashes. Do this
on the second copy before trimming Supabase.

Layout: <out>/league=nba/month=2026-12/2026-12-21.parquet

Rerunning skips archived dates. If Supabase's count for an archived date has
changed, the run reports it and leaves the file alone: after a trim, the
archive is the only full copy.

Design: apps/api/specs/props_parquet_archive.md
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import httpx
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")
PAGE_SIZE = 1000  # PostgREST's row cap on Supabase
# Yesterday's late games can still be collecting past midnight UTC.
SETTLED_AFTER_DAYS = 2
# Follows the (game_date, matchup_key, market_type, captured_at) index. Ordering
# by id alone makes Postgres walk the primary key and hit the 8s timeout.
PAGE_ORDER = "matchup_key,market_type,captured_at,id"

DECIMALS = {"line": "DECIMAL(9,3)", "decimal_odds": "DECIMAL(18,6)", "implied_probability": "DECIMAL(18,6)"}
OTHER_TYPES = {
    "id": "BIGINT",
    "american_odds": "INTEGER",
    "game_date": "DATE",
    **dict.fromkeys(
        ["is_main_line", "is_alternate_line", "is_active", "is_stale_pregame_price"], "BOOLEAN"
    ),
    **dict.fromkeys(
        ["captured_at", "starts_at", "provider_timestamp", "created_at",
         "last_captured_at", "last_provider_timestamp"],
        "TIMESTAMPTZ",
    ),
}
TYPES = {**OTHER_TYPES, **DECIMALS}


class ArchiveError(Exception):
    pass


def seconds_until_quiet(now: datetime) -> int:
    """Seconds to wait so reads don't compete with a props sweep.

    Sweeps start at :07 and :37, 08:07-22:37 ET, and time out after 8 minutes.
    """
    local = now.astimezone(ET)
    if not 8 <= local.hour <= 22:
        return 0
    into_half_hour = (local.minute % 30) * 60 + local.second
    start, end = 6 * 60, 18 * 60
    return end - into_half_hour if start <= into_half_hour < end else 0


class Supabase:
    def __init__(self, client: httpx.Client, table: str):
        self.client = client
        self.table = table

    def _get(self, params: dict, headers: dict | None = None) -> httpx.Response:
        for attempt in range(4):
            wait = seconds_until_quiet(datetime.now(timezone.utc))
            if wait:
                print(f"  pausing {wait}s for the props sweep", flush=True)
                time.sleep(wait)
            try:
                response = self.client.get(f"/rest/v1/{self.table}", params=params, headers=headers)
                if response.status_code < 500:
                    response.raise_for_status()
                    return response
                problem = f"HTTP {response.status_code}: {response.text[:200]}"
            except httpx.TransportError as error:
                problem = repr(error)
            if attempt < 3:
                time.sleep(5 * (attempt + 1))
        raise ArchiveError(f"Supabase read failed four times: {problem}")

    def first_date(self) -> date | None:
        rows = self._get({"select": "game_date", "order": "game_date.asc", "limit": 1}).json()
        return date.fromisoformat(rows[0]["game_date"]) if rows else None

    def count(self, day: date) -> int:
        response = self._get(
            {"select": "id", "game_date": f"eq.{day}"},
            {"Prefer": "count=exact", "Range": "0-0"},
        )
        return int(response.headers["content-range"].split("/")[1])

    def page(self, day: date, offset: int) -> str:
        return self._get(
            {"select": "*", "game_date": f"eq.{day}", "order": PAGE_ORDER,
             "limit": PAGE_SIZE, "offset": offset},
            {"Accept": "text/csv"},
        ).text


def fetch_day(source, day: date, expected: int, folder: Path) -> list[Path]:
    pages = []
    for offset in range(0, expected, PAGE_SIZE):
        text = source.page(day, offset)
        # PostgREST writes Postgres record text, which doubles backslashes; no
        # current column has any, so stop rather than guess at unescaping.
        if "\\" in text:
            raise ArchiveError(f"{day}: a value contains a backslash; the CSV can't be trusted")
        path = folder / f"{offset:07d}.csv"
        path.write_text(text, encoding="utf-8", newline="")
        pages.append(path)
    return pages


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sql_string(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def write_verified(pages: list[Path], day: date, expected: int, target: Path) -> dict:
    """Write target from CSV pages, and move it into place only if it matches them."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".partial")
    try:
        with duckdb.connect() as con:
            con.execute("set timezone = 'UTC'")
            # Everything arrives as text, so a cast that would lose data fails below
            # instead of being sniffed into a different type. An unquoted empty field
            # is null; a quoted one is an empty string.
            con.execute(
                "create table raw as select * from read_csv(?, header=true, all_varchar=true, "
                "delim=',', quote='\"', escape='\"', nullstr='', allow_quoted_nulls=false, "
                "auto_detect=false, columns=" + csv_columns(pages[0]) + ")",
                [[str(p) for p in pages]],
            )
            columns = [row[0] for row in con.execute("describe raw").fetchall()]
            typed = ", ".join(f'cast("{c}" as {TYPES.get(c, "VARCHAR")}) as "{c}"' for c in columns)

            rows, ids, dates = con.execute(
                "select count(*), count(distinct id), count(*) filter (where cast(game_date as date) = ?) from raw",
                [day],
            ).fetchone()
            if not rows == ids == dates == expected:
                raise ArchiveError(
                    f"{day}: expected {expected} rows, fetched {rows} ({ids} distinct ids, {dates} on the date)"
                )
            for column in DECIMALS:
                rounded = con.execute(
                    f'select count(*) from raw where cast("{column}" as double) '
                    f'is distinct from cast(cast("{column}" as {DECIMALS[column]}) as double)'
                ).fetchone()[0]
                if rounded:
                    raise ArchiveError(f"{day}: {rounded} {column} values don't fit {DECIMALS[column]}")

            # Repeated values next to each other compress best.
            con.execute(
                f"copy (select {typed} from raw order by bookmaker_id, selection_id, provider_timestamp, id) "
                f"to {sql_string(partial)} (format parquet, compression zstd, compression_level 9)"
            )
            archived = f"read_parquet({sql_string(partial)}, hive_partitioning=false)"
            different = con.execute(
                f"select (select count(*) from (select {typed} from raw except all select * from {archived}))"
                f" + (select count(*) from (select * from {archived} except all select {typed} from raw))"
            ).fetchone()[0]
            if different:
                raise ArchiveError(f"{day}: {different} rows differ after reading the Parquet back")
            min_id, max_id = con.execute(f"select min(id), max(id) from {archived}").fetchone()
            partial.replace(target)
    except duckdb.Error as error:
        raise ArchiveError(f"{day}: {error}") from error
    finally:
        partial.unlink(missing_ok=True)
    return {
        "rows": rows,
        "min_id": min_id,
        "max_id": max_id,
        "bytes": target.stat().st_size,
        "sha256": sha256(target),
        "archived_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def csv_columns(page: Path) -> str:
    with page.open(encoding="utf-8") as handle:
        names = handle.readline().strip().split(",")
    # These go into SQL as they are.
    odd = [name for name in names if not re.fullmatch(r"[a-z_][a-z0-9_]*", name)]
    if odd:
        raise ArchiveError(f"unexpected column names: {odd}")
    return "{" + ", ".join(f"'{name}': 'VARCHAR'" for name in names) + "}"


def archive(source, league: str, out: Path, since: date, until: date) -> list[str]:
    """Archive each date in the range. Returns problems with archived dates."""
    root = out / f"league={league}"
    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    problems = []
    day = since
    while day <= until:
        key = day.isoformat()
        count = source.count(day)
        if key in manifest:
            if count not in (0, manifest[key]["rows"]):
                problems.append(f"{key}: archived {manifest[key]['rows']} rows, Supabase now has {count}")
        elif count:
            relative = Path(f"month={key[:7]}") / f"{key}.parquet"
            with tempfile.TemporaryDirectory() as folder:
                pages = fetch_day(source, day, count, Path(folder))
                # Before the file is written, so a failure here leaves nothing behind.
                if source.count(day) != count:
                    raise ArchiveError(f"{key}: Supabase's row count changed during the export")
                entry = write_verified(pages, day, count, root / relative)
            manifest[key] = {"file": str(relative), **entry}
            partial = manifest_path.with_suffix(".partial")
            partial.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
            partial.replace(manifest_path)
            print(f"{key}: {count:,} rows, {entry['bytes'] / 1024:,.0f} KB", flush=True)
        day += timedelta(days=1)
    total = sum(entry["rows"] for entry in manifest.values())
    size = sum(entry["bytes"] for entry in manifest.values())
    print(f"Archive holds {len(manifest)} dates, {total:,} rows, {size / 1024 / 1024:.1f} MB in {root}")
    return problems


def verify(league: str, out: Path, copy: Path) -> list[str]:
    """Problems with a copy of the archive, checked against out's manifest."""
    manifest = json.loads((out / f"league={league}" / "manifest.json").read_text())
    if not manifest:
        return ["the manifest lists no files"]
    problems = []
    for entry in manifest.values():
        path = copy / f"league={league}" / entry["file"]
        if not path.is_file():
            problems.append(f"{entry['file']}: missing")
        elif sha256(path) != entry["sha256"]:
            problems.append(f"{entry['file']}: hash differs")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--league", choices=["nba", "nfl"], required=True)
    parser.add_argument("--since", type=date.fromisoformat, help="default: the table's first date")
    parser.add_argument("--until", type=date.fromisoformat, help="default: two days ago, ET")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "apps/api/data/props-archive")
    parser.add_argument("--env-file", type=Path, default=REPO_ROOT / "apps/api/.env")
    parser.add_argument("--verify", type=Path, metavar="COPY", help="check a copy's hashes and exit")
    args = parser.parse_args()

    if args.verify:
        if args.verify.resolve() == args.out.resolve():
            parser.error("--verify needs a second copy, not the archive itself")
        problems = verify(args.league, args.out, args.verify)
        print("\n".join(problems) or f"Every file in {args.verify} matches the manifest.")
        return 1 if problems else 0

    load_dotenv(args.env_file)
    url, key = os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_KEY")
    if not url or not key:
        parser.error(f"SUPABASE_URL and SUPABASE_KEY must be set, in the environment or {args.env_file}")

    settled = datetime.now(ET).date() - timedelta(days=SETTLED_AFTER_DAYS)
    until = args.until or settled
    if until > settled:
        parser.error(f"--until can't be after {settled}: later dates may still be collecting")

    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    with httpx.Client(base_url=url, headers=headers, timeout=60) as client:
        source = Supabase(client, f"{args.league}_player_prop_odds")
        try:
            since = args.since or source.first_date()
            if since is None:
                print("Nothing to archive.")
                return 0
            problems = archive(source, args.league, args.out, since, until)
        except (ArchiveError, httpx.HTTPStatusError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
    for problem in problems:
        print(f"mismatch: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
