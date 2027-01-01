"""The Parquet archiver: what it refuses matters most, since a trim trusts it."""
import base64
import hashlib
import importlib.util
import io
import json
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")
pytest.importorskip("psycopg")
ClientError = pytest.importorskip("botocore.exceptions").ClientError

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "archive_player_props.py"
spec = importlib.util.spec_from_file_location("archive_player_props", SCRIPT)
archiver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(archiver)

DAY = date(2026, 12, 21)
HEADER = "id,game_date,bookmaker_id,selection_id,selection_name,combo_check,line,american_odds,decimal_odds,implied_probability,is_active,provider_timestamp,last_provider_timestamp"


def row(row_id, name='"Bam Adebayo"', decimal_odds="1.704", day=DAY):
    return (f'{row_id},{day},draftkings,sel{row_id},{name},,3.5,-142,{decimal_odds},0.5868,t,'
            f'"2026-12-21 16:37:41.43116+00",')


class FakeSource:
    """rows maps each date to its CSV lines; counts overrides what Postgres claims."""

    def __init__(self, rows, counts=None):
        self.rows = rows if isinstance(rows, dict) else {DAY: rows}
        self.claimed = counts or {day: len(lines) for day, lines in self.rows.items() if lines}
        self.days_read = []

    def has_rows(self):
        return any(self.rows.values())

    def counts(self, since, until):
        return {day: n for day, n in sorted(self.claimed.items()) if (since or day) <= day <= until}

    def save_csv(self, day, path):
        self.days_read.append(day)
        path.write_text("\n".join([HEADER, *self.rows[day]]) + "\n")


class FakeS3:
    """The parts of S3 the archiver leans on: checksums and conditional writes."""

    def __init__(self):
        self.objects = {}

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        body = self.objects[Key]
        return {"Body": io.BytesIO(body), "ETag": etag(body)}

    def put_object(self, Bucket, Key, Body, ChecksumSHA256=None, IfMatch=None, IfNoneMatch=None):
        current = self.objects.get(Key)
        if (IfNoneMatch and current is not None) or (IfMatch and (current is None or etag(current) != IfMatch)):
            raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
        if ChecksumSHA256 and base64.b64decode(ChecksumSHA256) != hashlib.sha256(Body).digest():
            raise ClientError({"Error": {"Code": "BadDigest"}}, "PutObject")
        self.objects[Key] = Body
        return {"ETag": etag(Body)}


def etag(body):
    return hashlib.md5(body).hexdigest()


def folder(out):
    return archiver.Folder(out / "league=nba")


def run(source, out, new=True):
    return archiver.archive(source, folder(out), None, DAY, new)


def files(out):
    return [path for path in out.rglob("*") if path.suffix in (".parquet", ".partial")]


def test_round_trip_keeps_every_row_type_and_null(tmp_path):
    rows = [row(i) for i in range(1, 2502)] + [row(9998, name='"a\\b"'), row(9999, name='"O""Neale, Royce"')]
    assert run(FakeSource(rows), tmp_path) == []
    [path] = files(tmp_path)
    assert path == tmp_path / "league=nba/month=2026-12/2026-12-21.parquet"
    con = duckdb.connect()
    con.execute("set timezone = 'UTC'")
    got = con.execute(
        "select count(*), max(selection_name) filter (where id = 9999), max(selection_name) filter (where id = 9998), count(combo_check), count(last_provider_timestamp), "
        "min(decimal_odds)::varchar, min(provider_timestamp) = timestamptz '2026-12-21 16:37:41.43116+00' "
        f"from read_parquet('{path}')"
    ).fetchone()
    assert got == (2503, 'O"Neale, Royce', "a\\b", 0, 0, "1.704000", True)
    entry = json.loads((tmp_path / "league=nba/manifest.json").read_text())["2026-12-21"]
    assert (entry["rows"], entry["min_id"], entry["max_id"]) == (2503, 1, 9999)


@pytest.mark.parametrize("rows, message", [
    ([row(1), row(1)], "1 distinct ids"),
    ([row(1), row(2, day=date(2026, 12, 20))], "1 on the date"),
    ([row(1, decimal_odds="1.12345678")], "don't fit"),
    ([row(1, decimal_odds="1e15")], "2026-12-21: Conversion Error"),
])
def test_untrustworthy_rows_are_not_archived(tmp_path, rows, message):
    with pytest.raises(archiver.ArchiveError, match=message):
        run(FakeSource(rows), tmp_path)
    assert files(tmp_path) == []
    assert not (tmp_path / "league=nba/manifest.json").exists()


def test_a_missing_row_is_not_archived(tmp_path):
    with pytest.raises(archiver.ArchiveError, match="expected 3 rows, fetched 2"):
        run(FakeSource([row(1), row(2)], counts={DAY: 3}), tmp_path)
    assert files(tmp_path) == []


def test_a_bad_copy_leaves_no_file(tmp_path, monkeypatch):
    monkeypatch.setattr(archiver.shutil, "copyfile", lambda source, target: target.write_bytes(b"cut short"))
    with pytest.raises(archiver.ArchiveError, match="doesn't match"):
        run(FakeSource([row(1)]), tmp_path)
    assert files(tmp_path) == []


def test_a_failed_date_keeps_the_dates_before_it(tmp_path):
    before = DAY - timedelta(days=1)
    source = FakeSource({before: [row(1, day=before)], DAY: [row(2), row(2)]})
    with pytest.raises(archiver.ArchiveError, match="distinct ids"):
        run(source, tmp_path)
    assert list(folder(tmp_path).read_manifest()) == [str(before)]
    source.rows[DAY] = [row(2), row(3)]
    assert run(source, tmp_path) == []
    assert list(folder(tmp_path).read_manifest()) == [str(before), str(DAY)]
    assert source.days_read == [before, DAY, DAY]


def test_a_table_with_no_visible_rows_is_an_error(tmp_path):
    with pytest.raises(archiver.ArchiveError, match="can't read its rows"):
        run(FakeSource([]), tmp_path)


def test_no_new_dates_is_not_an_error(tmp_path):
    later = DAY + timedelta(days=1)
    assert run(FakeSource({later: [row(1, day=later)]}), tmp_path) == []


def test_an_archive_is_only_started_on_purpose(tmp_path):
    with pytest.raises(archiver.ArchiveError, match="pass --new"):
        run(FakeSource([row(1)]), tmp_path, new=False)
    assert files(tmp_path) == []


@pytest.mark.parametrize("name", ["na'me", " name"])
def test_a_column_name_that_is_not_plain_is_refused(tmp_path, name):
    rows_csv = tmp_path / "rows.csv"
    rows_csv.write_text(f"{name},id\nx,1\n")
    with pytest.raises(archiver.ArchiveError, match="unexpected column names"):
        archiver.csv_columns(rows_csv)


@pytest.mark.parametrize("left_in_postgres, problems", [(3, 0), (0, 0), (1, 1)])
def test_an_archived_date_is_never_rewritten(tmp_path, left_in_postgres, problems):
    run(FakeSource([row(1), row(2), row(3)]), tmp_path)
    [path] = files(tmp_path)
    before = path.read_bytes()
    # Trimming a date leaves other dates behind, not an empty table.
    tomorrow = DAY + timedelta(days=1)
    later = FakeSource({DAY: [row(i) for i in range(1, left_in_postgres + 1)], tomorrow: [row(9, day=tomorrow)]})
    assert len(run(later, tmp_path)) == problems
    assert later.days_read == []
    assert path.read_bytes() == before


def test_verify_catches_missing_and_changed_files_in_a_copy(tmp_path):
    out, copy = tmp_path / "out", tmp_path / "copy"
    run(FakeSource([row(1)]), out)
    check = lambda: archiver.verify(folder(out), folder(copy))
    assert check() == ["month=2026-12/2026-12-21.parquet: missing"]
    shutil.copytree(out, copy)
    assert check() == []
    [path] = files(copy)
    path.write_bytes(path.read_bytes() + b"x")
    assert check() == ["month=2026-12/2026-12-21.parquet: hash differs"]


def s3(client):
    return archiver.S3(client, "bucket", "props/league=nba")


def test_s3_holds_the_same_archive_as_a_folder(tmp_path):
    client = FakeS3()
    earlier = DAY - timedelta(days=1)
    source = FakeSource({earlier: [row(1, day=earlier)], DAY: [row(2)]})
    assert archiver.archive(source, s3(client), None, DAY, new=True) == []
    run(source, tmp_path)
    [_, path] = sorted(files(tmp_path))
    assert client.objects["props/league=nba/month=2026-12/2026-12-21.parquet"] == path.read_bytes()
    assert archiver.verify(s3(client), folder(tmp_path)) == []
    source.days_read.clear()
    assert archiver.archive(source, s3(client), None, DAY) == []
    assert source.days_read == []


@pytest.mark.parametrize("started", [False, True])
def test_s3_never_overwrites_another_runs_manifest(started):
    client = FakeS3()
    earlier = DAY - timedelta(days=1)
    if started:
        archiver.archive(FakeSource({earlier: [row(1, day=earlier)]}), s3(client), None, DAY, new=True)

    class Overlapping(FakeSource):
        def save_csv(self, day, path):
            super().save_csv(day, path)
            client.objects["props/league=nba/manifest.json"] = b'{"written by": "another run"}'

    with pytest.raises(archiver.ArchiveError, match="another run changed the manifest"):
        archiver.archive(Overlapping([row(2)]), s3(client), None, DAY, new=True)
    assert client.objects["props/league=nba/manifest.json"] == b'{"written by": "another run"}'


def test_s3_access_denied_is_not_mistaken_for_a_missing_manifest():
    class Denied(FakeS3):
        def get_object(self, Bucket, Key):
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject")

    with pytest.raises(ClientError, match="AccessDenied"):
        archiver.archive(FakeSource([row(1)]), s3(Denied()), None, DAY, new=True)


@pytest.mark.parametrize("utc, settled", [
    (datetime(2026, 12, 31, 4, 59, tzinfo=UTC), date(2026, 12, 28)),  # 23:59 ET on the 30th
    (datetime(2026, 12, 31, 9, 30, tzinfo=UTC), date(2026, 12, 29)),
])
def test_dates_settle_by_the_eastern_calendar(utc, settled):
    assert archiver.last_settled(utc) == settled
