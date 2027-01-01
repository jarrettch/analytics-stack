"""Nightly Lambda: copy newly settled NBA props dates from Postgres to S3.

Any exception fails the run, which triggers the alarm email. See
apps/api/specs/props_archive_automation.md.
"""
import os
from datetime import datetime, timezone

import boto3
import psycopg

from archive_player_props import ArchiveError, Postgres, archive, last_settled, open_store


def handler(event, context):
    password = boto3.client("ssm").get_parameter(
        Name=os.environ["DB_PASSWORD_PARAMETER"], WithDecryption=True
    )["Parameter"]["Value"]
    store = open_store(f"s3://{os.environ['BUCKET']}/props", "nba")
    with psycopg.connect(
        host=os.environ["DB_HOST"], port=5432, dbname="postgres", user=os.environ["DB_USER"],
        password=password, sslmode="require", connect_timeout=15,
    ) as connection:
        source = Postgres(connection, "nba_player_prop_odds")
        problems = archive(source, store, since=None, until=last_settled(datetime.now(timezone.utc)))
    if problems:
        raise ArchiveError("; ".join(problems))
