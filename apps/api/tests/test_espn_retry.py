"""ESPN's CDN intermittently answers Render's shared egress with 403 (specs/espn_403s.md).

These replace only httpx's network transports, so the shared client, the
props schedule and espn_feeds run as in production.
"""
import asyncio
from datetime import date

import httpx
import pytest

from routers import espn_feeds, utils
from routers import nba_player_props as props

SCOREBOARD = {"events": []}


@pytest.fixture(autouse=True)
def fresh_client(monkeypatch):
    # get_http_client builds lazily; start each test from a new one.
    monkeypatch.setattr(utils, "_http_client", None)


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    try:
        from routers import espn_retry
    except ImportError:
        return  # before the fix there is no retry to speed up
    monkeypatch.setattr(espn_retry, "RETRY_DELAYS", (0.0, 0.0))


class Network:
    """Answers each request with the next scripted status or exception."""

    def __init__(self, *script):
        self.script = list(script)
        self.requests: list[httpx.Request] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.script.pop(0) if self.script else 200
        if isinstance(step, Exception):
            raise step
        return httpx.Response(step, json=SCOREBOARD if step == 200 else {}, request=request)

    def install(self, monkeypatch):
        async def handle_async(_transport, request):
            return self.answer(request)

        def handle_sync(_transport, request):
            return self.answer(request)

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_sync)
        return self


def test_one_refused_scoreboard_fetch_no_longer_fails_the_props_schedule(monkeypatch):
    # 2026-12-14 23:39 UTC: a fresh instance's scoreboard fetch got one 403,
    # and every row of that close sweep was rejected.
    network = Network(403).install(monkeypatch)
    games = asyncio.run(props.NBASchedule().day(date(2026, 12, 13)))
    assert games == []
    assert len(network.requests) == 2


def test_espn_feeds_retries_a_refused_request(monkeypatch):
    network = Network(403, 503).install(monkeypatch)
    assert espn_feeds._get(espn_feeds.SCOREBOARD_URL.format(sport="nba")) == SCOREBOARD
    assert len(network.requests) == 3


def test_a_refusal_that_outlasts_the_retries_still_fails(monkeypatch):
    network = Network(403, 403, 403).install(monkeypatch)
    payload, ok = asyncio.run(props._scoreboard_for_date_with_status(date(2026, 12, 13)))
    assert (payload, ok) == ({}, False)
    assert len(network.requests) == 3


def test_a_failed_connection_is_retried(monkeypatch):
    network = Network(httpx.ConnectError("reset")).install(monkeypatch)
    payload, ok = asyncio.run(props._scoreboard_for_date_with_status(date(2026, 12, 13)))
    assert ok and payload == SCOREBOARD
    assert len(network.requests) == 2


def test_a_read_timeout_is_not_retried(monkeypatch):
    # Three 15-second waits would overrun the props sweep's guard window.
    network = Network(httpx.ReadTimeout("slow")).install(monkeypatch)
    payload, ok = asyncio.run(props._scoreboard_for_date_with_status(date(2026, 12, 13)))
    assert (payload, ok) == ({}, False)
    assert len(network.requests) == 1


def test_a_success_is_not_retried(monkeypatch):
    network = Network(200).install(monkeypatch)
    assert espn_feeds._get(espn_feeds.SCOREBOARD_URL.format(sport="nba")) == SCOREBOARD
    assert len(network.requests) == 1


def test_other_hosts_are_not_retried(monkeypatch):
    network = Network(403).install(monkeypatch)

    async def fetch():
        return await utils.get_http_client().get("https://api.sharpapi.io/api/v1/odds")

    assert asyncio.run(fetch()).status_code == 403
    assert len(network.requests) == 1


def test_a_client_error_that_is_not_a_refusal_is_not_retried(monkeypatch):
    network = Network(404).install(monkeypatch)
    payload, ok = asyncio.run(props._scoreboard_for_date_with_status(date(2026, 12, 13)))
    assert (payload, ok) == ({}, False)
    assert len(network.requests) == 1
