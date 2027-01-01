"""The nightly export's Lambda: infra/props-archive/handler.py."""
from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("psycopg")
pytest.importorskip("boto3")

REPO_ROOT = Path(__file__).resolve().parents[3]
INFRA = REPO_ROOT / "infra/props-archive"


@pytest.fixture
def lambda_module(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    monkeypatch.syspath_prepend(str(INFRA))
    monkeypatch.delitem(sys.modules, "handler", raising=False)
    import handler

    for name, value in {
        "BUCKET": "archive", "DB_HOST": "pooler", "DB_USER": "props_archiver.ref",
        "DB_PASSWORD_PARAMETER": "/props-archive/db-password",
    }.items():
        monkeypatch.setenv(name, value)
    client = MagicMock()
    client.get_parameter.return_value = {"Parameter": {"Value": "secret"}}
    monkeypatch.setattr(handler.boto3, "client", lambda service: client)
    monkeypatch.setattr(handler.psycopg, "connect", MagicMock())
    return handler


def test_exports_nba_to_the_archive_with_the_stored_password(lambda_module, monkeypatch):
    archive = MagicMock(return_value=[])
    monkeypatch.setattr(lambda_module, "archive", archive)
    monkeypatch.setattr(lambda_module, "last_settled", lambda now: date(2026, 12, 30))

    lambda_module.handler({}, None)

    lambda_module.boto3.client("ssm").get_parameter.assert_called_once_with(
        Name="/props-archive/db-password", WithDecryption=True)
    connection = lambda_module.psycopg.connect.call_args.kwargs
    assert (connection["user"], connection["password"], connection["sslmode"]) == (
        "props_archiver.ref", "secret", "require")
    source, store = archive.call_args.args
    assert source.table.as_string() == '"public"."nba_player_prop_odds"'
    assert str(store) == "s3://archive/props/league=nba"
    assert archive.call_args.kwargs["until"] == date(2026, 12, 30), "unsettled dates must be left out"
    # Never starts a new archive: a missing manifest has to fail.
    assert "new" not in archive.call_args.kwargs


def test_a_date_that_no_longer_matches_the_archive_fails_the_run(lambda_module, monkeypatch):
    monkeypatch.setattr(lambda_module, "archive", lambda *args, **kwargs: ["2026-12-20: archived 5 rows"])

    with pytest.raises(lambda_module.ArchiveError, match="2026-12-20"):
        lambda_module.handler({}, None)


def test_the_lambda_and_the_script_write_parquet_with_the_same_duckdb():
    script = (REPO_ROOT / "scripts/archive_player_props.py").read_text()
    pins = {re.search(r"duckdb==[\d.]+", text)[0] for text in (script, (INFRA / "requirements.txt").read_text())}

    assert len(pins) == 1
