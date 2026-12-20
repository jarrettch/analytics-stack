"""ESPN's CDN intermittently answers Render's shared egress with 403 (specs/espn_403s.md).

These replace only httpx's network transports, so the shared client, the
props schedule and espn_feeds run as in production.
"""
import asyncio
import gzip
import json
import logging
from datetime import date

import httpx
import pytest

from routers import espn_feeds, mlb, ncaaf, nfl, nhl, utils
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

    def __init__(self, *script, gzipped: bool = False, headers: dict[str, str] | None = None):
        self.script = list(script)
        self.gzipped = gzipped
        self.headers = headers or {}
        self.requests: list[httpx.Request] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.script.pop(0) if self.script else 200
        if isinstance(step, Exception):
            raise step
        body = SCOREBOARD if step == 200 else {}
        if self.gzipped:
            raw = gzip.compress(json.dumps(body).encode())
            headers = {
                "content-type": "application/json",
                "content-encoding": "gzip",
                "content-length": str(len(raw)),
                **self.headers,
            }
            return httpx.Response(step, headers=headers, stream=httpx.ByteStream(raw), request=request)
        return httpx.Response(step, json=body, headers=self.headers, request=request)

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


def test_gzipped_retry_responses_decode_cleanly_async_and_sync(monkeypatch):
    # ESPN compresses JSON responses with Content-Encoding: gzip.
    network = Network(403, 200, gzipped=True).install(monkeypatch)
    payload, ok = asyncio.run(props._scoreboard_for_date_with_status(date(2026, 12, 19)))
    assert ok and payload == SCOREBOARD
    assert len(network.requests) == 2

    network = Network(403, 503, 200, gzipped=True).install(monkeypatch)
    assert espn_feeds._get(espn_feeds.SCOREBOARD_URL.format(sport="nba")) == SCOREBOARD
    assert len(network.requests) == 3


def test_retry_logs_diagnostic_cdn_headers(monkeypatch, caplog):
    Network(403, 200, headers={"server": "AkamaiGHost", "x-cache": "TCP_DENIED"}).install(monkeypatch)
    with caplog.at_level(logging.WARNING, logger="routers.espn_retry"):
        payload, ok = asyncio.run(props._scoreboard_for_date_with_status(date(2026, 12, 19)))
    assert ok and payload == SCOREBOARD
    assert "server=AkamaiGHost" in caplog.text
    assert "x-cache=TCP_DENIED" in caplog.text


def test_empty_slate_hits_cache_until_invalidated(monkeypatch):
    calls = 0

    async def empty_slate():
        nonlocal calls
        calls += 1
        return []

    ncaaf.cache.invalidate("assembled")
    monkeypatch.setattr(ncaaf, "_assemble_slate", empty_slate)

    assert asyncio.run(ncaaf.get_todays_games()) == []
    assert asyncio.run(ncaaf.get_todays_games()) == []
    assert calls == 1

    ncaaf.cache.invalidate("assembled")
    assert asyncio.run(ncaaf.get_todays_games()) == []
    assert calls == 2


def test_nfl_standings_uses_cache(monkeypatch):
    calls = 0

    async def fake_standings(season: int):
        nonlocal calls
        calls += 1
        return {"KC": {"conference": "AFC"}}

    nfl.cache.invalidate("standings")
    monkeypatch.setattr(nfl, "_standings_for_season", fake_standings)

    assert asyncio.run(nfl._standings(2026)) == {"KC": {"conference": "AFC"}}
    assert asyncio.run(nfl._standings(2026)) == {"KC": {"conference": "AFC"}}
    assert calls == 1


def test_props_prefetch_fails_before_sharpapi_when_adjacent_day_403s(monkeypatch):
    from datetime import datetime, timedelta
    from unittest.mock import AsyncMock

    now = datetime.now(utils.UTC).replace(microsecond=0)
    tip = now + timedelta(minutes=45)
    today_et = now.astimezone(utils.ET).date()
    today_payload = {"events": [{
        "date": tip.isoformat(),
        "competitions": [{
            "status": {"type": {"state": "pre", "name": "STATUS_SCHEDULED"}},
            "competitors": [
                {"homeAway": "away", "team": {"abbreviation": "MIA"}},
                {"homeAway": "home", "team": {"abbreviation": "CHA"}},
            ],
        }],
    }]}

    async def scoreboard(target):
        if target == today_et:
            return today_payload, True
        return {}, False

    sharp = AsyncMock()
    monkeypatch.setattr(props, "_scoreboard_for_date_with_status", scoreboard)
    monkeypatch.setattr(props, "fetch_sharp_odds", sharp)

    result = asyncio.run(props.collect_player_props("prefetch-test", now, "close"))
    assert not result["success"]
    assert not result["schedule_ok"]
    assert result["markets_requested"] == 0
    sharp.assert_not_called()


def test_connect_error_on_last_attempt_raises_to_caller(monkeypatch):
    network = Network(
        httpx.ConnectError("reset 1"),
        httpx.ConnectError("reset 2"),
        httpx.ConnectError("reset 3"),
    ).install(monkeypatch)
    with pytest.raises(httpx.ConnectError, match="reset 3"):
        asyncio.run(utils.get_http_client().get(espn_feeds.SCOREBOARD_URL.format(sport="nba")))
    assert len(network.requests) == 3

    network = Network(
        httpx.ConnectError("sync 1"),
        httpx.ConnectError("sync 2"),
        httpx.ConnectError("sync 3"),
    ).install(monkeypatch)
    with pytest.raises(httpx.ConnectError, match="sync 3"):
        espn_feeds._get(espn_feeds.SCOREBOARD_URL.format(sport="nba"))
    assert len(network.requests) == 3


def test_remote_protocol_error_is_retried(monkeypatch):
    network = Network(httpx.RemoteProtocolError("stale keepalive"), 200).install(monkeypatch)
    payload, ok = asyncio.run(props._scoreboard_for_date_with_status(date(2026, 12, 19)))
    assert ok and payload == SCOREBOARD
    assert len(network.requests) == 2


def test_refused_response_is_closed_before_retry(monkeypatch):
    closed = []

    class TrackingStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"{}"

        async def aclose(self):
            closed.append(True)

    calls = 0

    async def handle_async(_transport, request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(403, stream=TrackingStream(), request=request)
        return httpx.Response(200, json=SCOREBOARD, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
    payload, ok = asyncio.run(props._scoreboard_for_date_with_status(date(2026, 12, 19)))
    assert ok and payload == SCOREBOARD
    assert closed == [True]


def test_nfl_failed_scoreboard_preserves_stale_and_does_not_cache_empty(monkeypatch):
    async def failing_scoreboard(_target):
        return {}, False

    monkeypatch.setattr(nfl, "_scoreboard_for_date_with_status", failing_scoreboard)
    nfl.cache.set("assembled", [{"gameId": "stale-nfl"}])
    nfl.cache.invalidate("assembled")

    assert asyncio.run(nfl.get_todays_games()) == [{"gameId": "stale-nfl"}]
    # Failed fetch must not cache [] over the stale slate.
    assert nfl.cache.get("assembled") is None

    # Legitimately empty off-season responses do cache [].
    async def empty_scoreboard(_target):
        return {"events": []}, True

    monkeypatch.setattr(nfl, "_scoreboard_for_date_with_status", empty_scoreboard)
    assert asyncio.run(nfl.get_todays_games()) == []
    assert nfl.cache.get("assembled") == []


def test_nhl_failed_scoreboard_preserves_stale_and_does_not_cache_empty(monkeypatch):
    async def failing_scoreboard(_target, *, raise_on_error=False):
        if raise_on_error:
            raise RuntimeError("nhl down")
        return {}

    async def ok_dict():
        return {"TOR": {}}

    monkeypatch.setattr(nhl, "get_scoreboard_data", failing_scoreboard)
    monkeypatch.setattr(nhl, "get_standings_map", ok_dict)
    monkeypatch.setattr(nhl, "get_team_summary_map", ok_dict)
    monkeypatch.setattr(nhl, "load_persisted_odds", lambda **_kw: {})
    nhl.cache._entries["scoreboard"]["data"] = None
    nhl.cache.invalidate("scoreboard")
    nhl.cache.set("assembled", [{"gameId": "stale-nhl"}])
    nhl.cache.invalidate("assembled")

    assert asyncio.run(nhl.get_todays_games()) == [{"gameId": "stale-nhl"}]
    assert nhl.cache.get("assembled") is None


def test_mlb_failed_schedule_preserves_stale_and_does_not_cache_empty(monkeypatch):
    async def failing_schedule(_date_str, *, raise_on_error=False):
        if raise_on_error:
            raise RuntimeError("mlb down")
        return []

    async def ok_dict():
        return {"LAD": {}}

    monkeypatch.setattr(mlb, "get_schedule", failing_schedule)
    monkeypatch.setattr(mlb, "get_standings_map", ok_dict)
    monkeypatch.setattr(mlb, "get_stats_map", ok_dict)
    monkeypatch.setattr(mlb, "load_persisted_odds", lambda **_kw: {})
    mlb.cache._entries["schedule"]["data"] = None
    mlb.cache.invalidate("schedule")
    mlb.cache.set("assembled", [{"gameId": "stale-mlb"}])
    mlb.cache.invalidate("assembled")

    assert asyncio.run(mlb.get_todays_games()) == [{"gameId": "stale-mlb"}]
    assert mlb.cache.get("assembled") is None
