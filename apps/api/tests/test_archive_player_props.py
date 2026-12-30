"""The Parquet archiver: what it refuses matters most, since a trim trusts it."""
import importlib.util
import json
import shutil
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

duckdb = pytest.importorskip("duckdb")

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
    def __init__(self, rows, counts=None):
        self.rows = rows
        self.counts = list(counts or [])
        self.pages_read = 0

    def count(self, day):
        return self.counts.pop(0) if self.counts else len(self.rows)

    def page(self, day, offset):
        self.pages_read += 1
        return "\n".join([HEADER, *self.rows[offset:offset + archiver.PAGE_SIZE]])


def run(source, out):
    return archiver.archive(source, "nba", out, DAY, DAY)


def files(out):
    return list(out.rglob("*.parquet"))


def test_round_trip_keeps_every_row_type_and_null(tmp_path):
    rows = [row(i) for i in range(1, 2502)] + [row(9999, name='"O""Neale, Royce"')]
    assert run(FakeSource(rows), tmp_path) == []
    [path] = files(tmp_path)
    assert path == tmp_path / "league=nba/month=2026-12/2026-12-21.parquet"
    con = duckdb.connect()
    con.execute("set timezone = 'UTC'")
    got = con.execute(
        "select count(*), max(selection_name), count(combo_check), count(last_provider_timestamp), "
        "min(decimal_odds)::varchar, min(provider_timestamp) = timestamptz '2026-12-21 16:37:41.43116+00' "
        f"from read_parquet('{path}')"
    ).fetchone()
    assert got == (2502, 'O"Neale, Royce', 0, 0, "1.704000", True)
    entry = json.loads((tmp_path / "league=nba/manifest.json").read_text())["2026-12-21"]
    assert (entry["rows"], entry["min_id"], entry["max_id"]) == (2502, 1, 9999)


@pytest.mark.parametrize("rows, message", [
    ([row(1), row(1)], "1 distinct ids"),
    ([row(1), row(2, day=date(2026, 12, 20))], "1 on the date"),
    ([row(1, decimal_odds="1.12345678")], "don't fit"),
    ([row(1, name='"a\\\\b"')], "backslash"),
])
def test_untrustworthy_rows_are_not_archived(tmp_path, rows, message):
    with pytest.raises(archiver.ArchiveError, match=message):
        run(FakeSource(rows), tmp_path)
    assert files(tmp_path) == []
    assert not (tmp_path / "league=nba/manifest.json").exists()


def test_a_missing_row_is_not_archived(tmp_path):
    with pytest.raises(archiver.ArchiveError, match="expected 3 rows, fetched 2"):
        run(FakeSource([row(1), row(2)], counts=[3]), tmp_path)
    assert files(tmp_path) == []


def test_a_count_that_changes_mid_export_is_not_archived(tmp_path):
    with pytest.raises(archiver.ArchiveError, match="changed during"):
        run(FakeSource([row(1), row(2)], counts=[2, 3]), tmp_path)
    assert files(tmp_path) == []


@pytest.mark.parametrize("left_in_supabase, problems", [(3, 0), (0, 0), (1, 1)])
def test_an_archived_date_is_never_rewritten(tmp_path, left_in_supabase, problems):
    run(FakeSource([row(1), row(2), row(3)]), tmp_path)
    [path] = files(tmp_path)
    before = path.read_bytes()
    later = FakeSource([row(i) for i in range(1, left_in_supabase + 1)])
    assert len(run(later, tmp_path)) == problems
    assert later.pages_read == 0
    assert path.read_bytes() == before


def test_verify_catches_missing_and_changed_files_in_a_copy(tmp_path):
    out, copy = tmp_path / "out", tmp_path / "copy"
    run(FakeSource([row(1)]), out)
    assert archiver.verify("nba", out, copy) == ["month=2026-12/2026-12-21.parquet: missing"]
    shutil.copytree(out, copy)
    assert archiver.verify("nba", out, copy) == []
    [path] = files(copy)
    path.write_bytes(path.read_bytes() + b"x")
    assert archiver.verify("nba", out, copy) == ["month=2026-12/2026-12-21.parquet: hash differs"]


@pytest.mark.parametrize("clock, wait", [
    ("20:05:59", 0), ("20:06:00", 720), ("20:37:00", 660), ("20:48:00", 0), ("23:10:00", 0), ("07:40:00", 0),
])
def test_reads_pause_during_props_sweeps(clock, wait):
    now = datetime.fromisoformat(f"2026-12-29T{clock}").replace(tzinfo=ZoneInfo("America/New_York"))
    assert archiver.seconds_until_quiet(now) == wait
