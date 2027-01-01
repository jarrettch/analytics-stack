#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["boto3[crt]", "duckdb==2.0.1", "psycopg[binary]", "python-dotenv"]
# ///
"""Copy settled player-props history from Postgres to Parquet, one file per date.

Read-only against Postgres: this never deletes anything. A date is in the
archive only once its file has been read back and matched to the rows fetched,
and it appears in manifest.json.

    uv run scripts/archive_player_props.py --league nba
    uv run scripts/archive_player_props.py --league nba --out s3://<bucket>/props
    uv run scripts/archive_player_props.py --league nba --since 2026-12-01 --until 2026-12-10

    uv run scripts/archive_player_props.py --league nba --verify ~/Downloads/props-archive

--verify checks a second copy against the hashes in --out's manifest. Do this
before trimming Postgres.

Layout: <out>/league=nba/month=2026-12/2026-12-21.parquet

Rerunning skips archived dates. If Postgres's count for an archived date has
changed, the run reports it and leaves the file alone: after a trim, the
archive is the only full copy.

DuckDB is pinned because another version may write the same rows as different
bytes, and the manifest's hashes would no longer be comparable.

Design: apps/api/specs/props_parquet_archive.md
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import boto3
import duckdb
import psycopg
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv
from psycopg import sql

REPO_ROOT = Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")
# Yesterday's late games can still be collecting past midnight UTC.
SETTLED_AFTER_DAYS = 2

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


def last_settled(now: datetime) -> date:
    return now.astimezone(ET).date() - timedelta(days=SETTLED_AFTER_DAYS)


class Postgres:
    """Every read comes from one snapshot, so a date's count and rows can't disagree."""

    def __init__(self, connection: psycopg.Connection, table: str):
        connection.read_only = True
        connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        self.connection = connection
        self.table = sql.Identifier("public", table)

    def has_rows(self) -> bool:
        query = sql.SQL("select exists (select from {})").format(self.table)
        return self.connection.execute(query).fetchone()[0]

    def counts(self, since: date | None, until: date) -> dict[date, int]:
        query = sql.SQL(
            "select game_date, count(*) from {} where game_date between %s and %s group by 1 order by 1"
        ).format(self.table)
        return dict(self.connection.execute(query, [since or date(2000, 1, 1), until]).fetchall())

    def save_csv(self, day: date, path: Path) -> None:
        query = sql.SQL("copy (select * from {} where game_date = {}) to stdout (format csv, header)").format(
            self.table, sql.Literal(day)
        )
        with path.open("wb") as file, self.connection.cursor().copy(query) as copy:
            for chunk in copy:
                file.write(chunk)


class Folder:
    def __init__(self, root: Path):
        self.root = root

    def __str__(self) -> str:
        return str(self.root)

    def read_manifest(self) -> dict | None:
        path = self.root / "manifest.json"
        return json.loads(path.read_text()) if path.exists() else None

    def write_manifest(self, manifest: dict) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "manifest.json"
            path.write_bytes(manifest_bytes(manifest))
            self.save(path, "manifest.json", sha256(path))

    def save(self, source: Path, name: str, digest: str) -> None:
        """Copy source in under name, or leave whatever was there untouched."""
        target = self.root / name
        partial = target.with_suffix(".partial")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(source, partial)
            if sha256(partial) != digest:
                raise ArchiveError(f"{name}: the copy in {self} doesn't match")
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)


class S3:
    def __init__(self, client, bucket: str, prefix: str):
        self.client = client
        self.bucket = bucket
        self.prefix = prefix
        self.manifest_etag = None

    def __str__(self) -> str:
        return f"s3://{self.bucket}/{self.prefix}"

    def read_manifest(self) -> dict | None:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=f"{self.prefix}/manifest.json")
        except ClientError as error:
            if error.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise
        self.manifest_etag = response["ETag"]
        return json.loads(response["Body"].read())

    def write_manifest(self, manifest: dict) -> None:
        """Refuses if the manifest isn't the one this run last read or wrote."""
        unchanged = {"IfMatch": self.manifest_etag} if self.manifest_etag else {"IfNoneMatch": "*"}
        try:
            response = self.client.put_object(
                Bucket=self.bucket, Key=f"{self.prefix}/manifest.json", Body=manifest_bytes(manifest), **unchanged
            )
        except ClientError as error:
            if error.response["Error"]["Code"] in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise ArchiveError(f"another run changed the manifest in {self}") from error
            raise
        self.manifest_etag = response["ETag"]

    def save(self, source: Path, name: str, digest: str) -> None:
        # S3 refuses the upload if what arrives doesn't match the checksum.
        self.client.put_object(
            Bucket=self.bucket, Key=f"{self.prefix}/{name}", Body=source.read_bytes(),
            ChecksumSHA256=base64.b64encode(bytes.fromhex(digest)).decode(),
        )


def open_store(out: str, league: str) -> Folder | S3:
    if not out.startswith("s3://"):
        return Folder(Path(out).expanduser() / f"league={league}")
    bucket, _, prefix = out.removeprefix("s3://").strip("/").partition("/")
    return S3(boto3.client("s3"), bucket, f"{prefix}/league={league}".lstrip("/"))


def manifest_bytes(manifest: dict) -> bytes:
    return (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sql_string(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"


def write_verified(rows_csv: Path, day: date, expected: int, target: Path) -> dict:
    """Write target from the CSV, and raise unless it reads back as the same rows."""
    try:
        with duckdb.connect() as con:
            con.execute("set timezone = 'UTC'")
            # Everything arrives as text, so a cast that would lose data fails below
            # instead of being sniffed into a different type. An unquoted empty field
            # is null; a quoted one is an empty string.
            con.execute(
                "create table raw as select * from read_csv(?, header=true, all_varchar=true, "
                "delim=',', quote='\"', escape='\"', nullstr='', allow_quoted_nulls=false, "
                "auto_detect=false, columns=" + csv_columns(rows_csv) + ")",
                [str(rows_csv)],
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
                f"to {sql_string(target)} (format parquet, compression zstd, compression_level 9)"
            )
            archived = f"read_parquet({sql_string(target)}, hive_partitioning=false)"
            different = con.execute(
                f"select (select count(*) from (select {typed} from raw except all select * from {archived}))"
                f" + (select count(*) from (select * from {archived} except all select {typed} from raw))"
            ).fetchone()[0]
            if different:
                raise ArchiveError(f"{day}: {different} rows differ after reading the Parquet back")
            min_id, max_id = con.execute(f"select min(id), max(id) from {archived}").fetchone()
    except duckdb.Error as error:
        raise ArchiveError(f"{day}: {error}") from error
    return {
        "rows": rows,
        "min_id": min_id,
        "max_id": max_id,
        "bytes": target.stat().st_size,
        "sha256": sha256(target),
        "archived_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def csv_columns(rows_csv: Path) -> str:
    with rows_csv.open(encoding="utf-8") as handle:
        names = handle.readline().rstrip("\r\n").split(",")
    # These go into SQL as they are.
    odd = [name for name in names if not re.fullmatch(r"[a-z_][a-z0-9_]*", name)]
    if odd:
        raise ArchiveError(f"unexpected column names: {odd}")
    return "{" + ", ".join(f"'{name}': 'VARCHAR'" for name in names) + "}"


def archive(source, store, since: date | None, until: date, new: bool = False) -> list[str]:
    """Archive each date in the range. Returns problems with archived dates."""
    manifest = store.read_manifest()
    if manifest is None:
        if not new:
            raise ArchiveError(f"no manifest.json in {store}; pass --new to start an archive there")
        manifest = {}
    counts = source.counts(since, until)
    # Row-level security hides rows without an error, so a login that lost its
    # access looks the same as a table with nothing in it.
    if not counts and not source.has_rows():
        raise ArchiveError("the table is empty, or this login can't read its rows")
    problems = []
    for day, count in counts.items():
        key = day.isoformat()
        if key in manifest:
            if count != manifest[key]["rows"]:
                problems.append(f"{key}: archived {manifest[key]['rows']} rows, Postgres now has {count}")
            continue
        name = f"month={key[:7]}/{key}.parquet"
        with tempfile.TemporaryDirectory() as folder:
            rows_csv, parquet = Path(folder) / "rows.csv", Path(folder) / "rows.parquet"
            source.save_csv(day, rows_csv)
            entry = write_verified(rows_csv, day, count, parquet)
            store.save(parquet, name, entry["sha256"])
        manifest[key] = {"file": name, **entry}
        store.write_manifest(manifest)
        print(f"{key}: {count:,} rows, {entry['bytes'] / 1024:,.0f} KB", flush=True)
    total = sum(entry["rows"] for entry in manifest.values())
    size = sum(entry["bytes"] for entry in manifest.values())
    print(f"Archive holds {len(manifest)} dates, {total:,} rows, {size / 1024 / 1024:.1f} MB in {store}")
    return problems


def verify(store, copy: Folder) -> list[str]:
    """Problems with a copy of the archive, checked against the store's manifest."""
    manifest = store.read_manifest()
    if not manifest:
        return [f"no archived dates in {store}"]
    problems = []
    for entry in manifest.values():
        path = copy.root / entry["file"]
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
    parser.add_argument("--out", default=str(REPO_ROOT / "apps/api/data/props-archive"), help="a folder or s3://bucket/prefix")
    parser.add_argument("--new", action="store_true", help="start an archive if --out has none")
    parser.add_argument("--env-file", type=Path, default=REPO_ROOT / "apps/api/.env")
    parser.add_argument("--verify", type=Path, metavar="COPY", help="check a copy's hashes and exit")
    args = parser.parse_args()

    try:
        store = open_store(args.out, args.league)
        if args.verify:
            copy = Folder(args.verify.expanduser() / f"league={args.league}")
            if isinstance(store, Folder) and copy.root.resolve() == store.root.resolve():
                parser.error("--verify needs a second copy, not the archive itself")
            problems = verify(store, copy)
            print("\n".join(problems) or f"Every file in {args.verify} matches the manifest.")
            return 1 if problems else 0

        load_dotenv(args.env_file)
        url = os.environ.get("DATABASE_URL")
        if not url:
            parser.error(f"DATABASE_URL must be set, in the environment or {args.env_file}")
        settled = last_settled(datetime.now(timezone.utc))
        until = args.until or settled
        if until > settled:
            parser.error(f"--until can't be after {settled}: later dates may still be collecting")
        with psycopg.connect(url) as connection:
            source = Postgres(connection, f"{args.league}_player_prop_odds")
            problems = archive(source, store, args.since, until, args.new)
    except (ArchiveError, BotoCoreError, ClientError, psycopg.Error) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for problem in problems:
        print(f"mismatch: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
