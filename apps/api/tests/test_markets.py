from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from routers import markets
from routers.utils import UTC, Cache, UpstreamCache


def _poly_event(
    *,
    slug: str = "nfl-bal-cin-2027-01-01",
    title: str = "Ravens vs. Bengals",
    volume: float = 2_707_525.0,
    volume24hr: float = 2_615_888.0,
    open_interest: float = 2_322_545.0,
    live: bool = True,
    ended: bool = False,
    closed: bool = False,
    ml_prices: list[str] | None = None,
    ml_change: float | None = 0.14,
) -> dict:
    return {
        "id": "1583841",
        "slug": slug,
        "title": title,
        "volume": volume,
        "volume24hr": volume24hr,
        "openInterest": open_interest,
        "liquidity": 2_859_050.95,
        "live": live,
        "ended": ended,
        "closed": closed,
        "score": "24-23",
        "period": "Q3",
        "startTime": "2027-01-01T01:15:00Z",
        "markets": [
            {
                "id": "m-ml",
                "question": title,
                "sportsMarketType": "moneyline",
                "volumeNum": 1_665_569.0,
                "volume24hr": 1_625_597.0,
                "outcomes": json.dumps(["Ravens", "Bengals"]),
                "outcomePrices": json.dumps(ml_prices or ["0.305", "0.695"]),
                "oneDayPriceChange": ml_change,
            },
            {
                "id": "m-sp",
                "question": "Spread: Bengals (-10.5)",
                "groupItemTitle": "Bengals -10.5",
                "sportsMarketType": "spreads",
                "volumeNum": 167_997.0,
                "volume24hr": 160_000.0,
                "outcomes": json.dumps(["Bengals", "Ravens"]),
                "outcomePrices": json.dumps(["0.125", "0.875"]),
                "oneDayPriceChange": -0.4,
            },
            {
                "id": "m-q1",
                "question": "Q1 Spread",
                "sportsMarketType": "q1_spreads",
                "volumeNum": 10_620.0,
                "volume24hr": 10_324.0,
                "outcomes": json.dumps(["Bengals", "Ravens"]),
                "outcomePrices": json.dumps(["0.55", "0.45"]),
                "oneDayPriceChange": None,
            },
            {
                "id": "m-dust",
                "question": "Zero vol prop",
                "sportsMarketType": "passing_yards",
                "volumeNum": 0.0,
                "volume24hr": 0.0,
                "outcomes": json.dumps(["Over", "Under"]),
                "outcomePrices": json.dumps(["0.5", "0.5"]),
            },
        ],
    }


def _kalshi_game_event(
    *,
    event_ticker: str = "KXNFLGAME-26DEC31BALCIN",
    title: str = "Baltimore vs Cincinnati",
    sub_title: str = "BAL vs CIN (Dec 31)",
    exp: str = "2027-01-01T04:15:00Z",
    status: str = "active",
) -> dict:
    return {
        "event_ticker": event_ticker,
        "title": title,
        "sub_title": sub_title,
        "markets": [
            {
                "ticker": f"{event_ticker}-CIN",
                "title": "Cincinnati wins",
                "yes_sub_title": "Cincinnati",
                "status": status,
                "volume_fp": "7719822.35",
                "volume_24h_fp": "6189359.36",
                "open_interest_fp": "4873845.23",
                "last_price_dollars": "0.6100",
                "previous_price_dollars": "0.8400",
                "expected_expiration_time": exp,
            },
            {
                "ticker": f"{event_ticker}-BAL",
                "title": "Baltimore wins",
                "yes_sub_title": "Baltimore",
                "status": status,
                "volume_fp": "16276249.01",
                "volume_24h_fp": "15385601.42",
                "open_interest_fp": "8395606.16",
                "last_price_dollars": "0.4000",
                "previous_price_dollars": "0.1700",
                "expected_expiration_time": exp,
            },
        ],
    }


# --- Polymarket normalization -----------------------------------------------


def test_polymarket_normalizes_favorite_and_flips_delta_for_second_outcome():
    nfl = markets.LEAGUE_BY_ID["nfl"]
    # Outcome 0 (Ravens) moved +0.14; Bengals (outcome 1) is the favorite at 0.695 -> delta -0.14.
    event = _poly_event()
    game = markets.normalize_polymarket_event(event, nfl)
    assert game is not None
    markets.attach_polymarket_prices([game], {event["slug"]: event["markets"][0]})
    assert game["shortLabel"] == "BAL @ CIN"
    assert game["status"] == "live"
    assert game["favorite"]["name"] == "Bengals"
    assert game["favorite"]["price"] == pytest.approx(0.695)
    assert game["favorite"]["priceChange24h"] == pytest.approx(-0.14)
    assert game["outcomes"][0]["priceChange24h"] == pytest.approx(0.14)


def test_polymarket_marks_ended_even_when_closed_false():
    nfl = markets.LEAGUE_BY_ID["nfl"]
    game = markets.normalize_polymarket_event(_poly_event(live=False, ended=True, closed=False), nfl)
    assert game is not None
    assert game["status"] == "ended"


def test_polymarket_drops_zero_volume_events():
    nfl = markets.LEAGUE_BY_ID["nfl"]
    game = markets.normalize_polymarket_event(_poly_event(volume=0, volume24hr=0, open_interest=0), nfl)
    assert game is None


def test_polymarket_game_detail_groups_categories_and_drops_dust():
    nfl = markets.LEAGUE_BY_ID["nfl"]
    detail = markets.normalize_polymarket_game_detail(_poly_event(), nfl)
    cat_ids = [c["id"] for c in detail["categories"]]
    assert cat_ids == ["moneyline", "spreads", "periods"]
    # Zero-volume prop was excluded.
    assert "props" not in cat_ids
    assert detail["unit"] == "usd"


def _poly_market(market_type: str, outcomes: list[str], prices: list[str], change: float | None) -> dict:
    return {
        "id": market_type,
        "question": market_type,
        "sportsMarketType": market_type,
        "volumeNum": 1_000.0,
        "volume24hr": 1_000.0,
        "outcomes": json.dumps(outcomes),
        "outcomePrices": json.dumps(prices),
        "oneDayPriceChange": change,
    }


@pytest.mark.parametrize(
    ("market_type", "outcomes", "prices", "change", "sublabel", "delta"),
    [
        # These name a side, so they follow it even when it is losing.
        ("spreads", ["Georgia", "BYU"], ["0.10", "0.90"], -0.4, "Georgia 10¢", -0.4),
        ("q1_spreads", ["Georgia", "BYU"], ["0.10", "0.90"], -0.4, "Georgia 10¢", -0.4),
        ("totals", ["Over", "Under"], ["0.20", "0.80"], -0.3, "Over 20¢", -0.3),
        ("anytime_touchdowns", ["Yes", "No"], ["0.05", "0.95"], -0.5, "Yes 5¢", -0.5),
        ("totals", ["Over", "Under"], ["0.20", "0.80"], None, "Over 20¢", None),
        # These don't, so they follow the 24h-ago favorite: Georgia, listed second.
        ("moneyline", ["BYU", "Georgia"], ["0.90", "0.10"], 0.65, "Georgia 10¢", -0.65),
        ("first_half_moneyline", ["BYU", "Georgia"], ["0.00", "1.00"], -0.16, "Georgia 100¢", 0.16),
        ("basketball_game_race_to_points", ["BYU", "Georgia"], ["0.90", "0.10"], 0.65, "Georgia 10¢", -0.65),
    ],
)
def test_polymarket_game_detail_picks_the_side_each_tile_follows(
    market_type, outcomes, prices, change, sublabel, delta
):
    event = {**_poly_event(), "markets": [_poly_market(market_type, outcomes, prices, change)]}
    detail = markets.normalize_polymarket_game_detail(event, markets.LEAGUE_BY_ID["cfb"])
    tile = detail["categories"][0]["markets"][0]
    assert tile["sublabel"] == sublabel
    assert tile["price"] == pytest.approx(float(prices[outcomes.index(sublabel.rsplit(" ", 1)[0])]))
    assert tile["priceChange24h"] == (pytest.approx(delta) if delta is not None else None)


def test_polymarket_overview_follows_24h_ago_favorite_through_an_upset():
    # BYU went from 25c to 90c, so Georgia fell from 75c to 10c.
    event = _poly_event(slug="cfb-byu-ga-2027-01-01", title="BYU vs. Georgia")
    moneyline = _poly_market("moneyline", ["BYU", "Georgia"], ["0.90", "0.10"], 0.65)
    game = markets.normalize_polymarket_event(event, markets.LEAGUE_BY_ID["cfb"])
    assert game is not None
    markets.attach_polymarket_prices([game], {event["slug"]: moneyline})
    assert game["favorite"]["name"] == "Georgia"
    assert game["favorite"]["price"] == pytest.approx(0.10)
    assert game["favorite"]["priceChange24h"] == pytest.approx(-0.65)


def _poly_props_event(parent_slug: str = "nfl-bal-cin-2027-01-01") -> dict:
    return {
        "id": "1600001",
        "slug": f"{parent_slug}-player-props",
        "title": "Ravens vs. Bengals - Player Props",
        "gameId": None,
        "volume": 29_705.0,
        "volume24hr": 28_352.0,
        "openInterest": 12_000.0,
        "liquidity": 50_000.0,
        "live": True,
        "ended": False,
        "closed": False,
        "markets": [
            {
                "id": "m-td",
                "question": "Ja'Marr Chase Anytime Touchdown",
                "groupItemTitle": "Ja'Marr Chase Anytime TD",
                "sportsMarketType": "anytime_touchdowns",
                "volumeNum": 18_500.0,
                "volume24hr": 18_000.0,
                "outcomes": json.dumps(["Yes", "No"]),
                "outcomePrices": json.dumps(["0.58", "0.42"]),
                "oneDayPriceChange": 0.05,
            },
            {
                "id": "m-long",
                "question": "Zay Flowers Longest Reception O/U 22.5",
                "groupItemTitle": "Zay Flowers Long Rec 22.5",
                "sportsMarketType": "longest_reception",
                "volumeNum": 4_200.0,
                "volume24hr": 4_000.0,
                "outcomes": json.dumps(["Over", "Under"]),
                "outcomePrices": json.dumps(["0.51", "0.49"]),
                "oneDayPriceChange": None,
            },
        ],
    }


def test_polymarket_league_events_fold_player_props_inning_events_and_drop_non_games():
    nfl = markets.LEAGUE_BY_ID["nfl"]
    main_game = {**_poly_event(), "gameId": 19691}
    props_companion = _poly_props_event("nfl-bal-cin-2027-01-01")
    orphan_props = _poly_props_event("nfl-pit-ten-2027-01-03")
    ap_poll = {
        "id": "999",
        "slug": "ncaa-football-teams-to-be-top-25-in-the-week-15-ap-poll-2026",
        "title": "AP Poll Top 25",
        "gameId": None,
        "volume": 50_000.0,
        "volume24hr": 10_000.0,
        "markets": [{"id": "m-poll", "question": "Texas", "volumeNum": 50_000.0}],
    }

    games = markets.normalize_polymarket_league_events(
        [main_game, props_companion, orphan_props, ap_poll],
        nfl,
    )
    assert len(games) == 1
    assert games[0]["id"] == "nfl-bal-cin-2027-01-01"
    assert games[0]["volume"] == pytest.approx(2_707_525.0 + 29_705.0)
    assert games[0]["volume24h"] == pytest.approx(2_615_888.0 + 28_352.0)

    # MLB inning-winner sub-events also fold into their parent game instead of showing as games.
    mlb = markets.LEAGUE_BY_ID["mlb"]
    mlb_game = {**_poly_event(slug="mlb-lad-nyy-2026-06-10", title="Dodgers vs. Yankees"), "gameId": 8801}
    mlb_inning = {
        "id": "8802",
        "slug": "mlb-lad-nyy-2026-06-10-1st-inning-winner",
        "title": "Dodgers vs. Yankees - 1st Inning Winner",
        "gameId": None,
        "volume": 12_500.0,
        "volume24hr": 12_500.0,
        "markets": [{"id": "m-inn1", "question": "1st inning winner", "volumeNum": 12_500.0}],
    }
    mlb_games = markets.normalize_polymarket_league_events([mlb_game, mlb_inning], mlb)
    assert len(mlb_games) == 1
    assert mlb_games[0]["id"] == "mlb-lad-nyy-2026-06-10"
    assert mlb_games[0]["volume"] == pytest.approx(2_707_525.0 + 12_500.0)


def test_polymarket_drilldown_merges_companion_player_props():
    fresh_detail_cache = UpstreamCache(ttl=30, retention=1800)
    main_game = {**_poly_event(), "gameId": 19691}
    props_companion = _poly_props_event("nfl-bal-cin-2027-01-01")

    async def fake_get(url, params=None, timeout=None):
        slug = (params or {}).get("slug")
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        if slug == "nfl-bal-cin-2027-01-01":
            resp.json = MagicMock(return_value=[main_game])
        elif slug == "nfl-bal-cin-2027-01-01-player-props":
            resp.json = MagicMock(return_value=[props_companion])
        else:
            resp.json = MagicMock(return_value=[])
        return resp

    client = MagicMock()
    client.get = AsyncMock(side_effect=fake_get)

    with patch.object(markets, "game_detail_cache", fresh_detail_cache), patch.object(markets, "get_http_client", return_value=client):
        detail = asyncio.run(markets.get_market_game_detail("polymarket", "nfl", "nfl-bal-cin-2027-01-01"))

    cat_by_id = {c["id"]: c for c in detail["categories"]}
    assert "props" in cat_by_id
    assert [m["label"] for m in cat_by_id["props"]["markets"]] == [
        "Ja'Marr Chase Anytime TD",
        "Zay Flowers Long Rec 22.5",
    ]
    assert detail["totalVolume"] == pytest.approx(2_707_525.0 + 29_705.0)


# --- Kalshi normalization ---------------------------------------------------


def test_kalshi_event_suffix_extracts_shared_game_key():
    assert markets.kalshi_event_suffix("KXNFLGAME-26DEC31BALCIN") == "26DEC31BALCIN"
    assert markets.kalshi_event_suffix("KXNFLRECYDS-26DEC31BALCIN") == "26DEC31BALCIN"


def test_kalshi_normalizes_two_sided_game_and_detects_live_status():
    nfl = markets.LEAGUE_BY_ID["nfl"]
    # Exp is 04:15Z -> estimated start is 01:15Z -> 03:20Z is live.
    now = datetime(2027, 1, 1, 3, 20, tzinfo=UTC)
    game = markets.normalize_kalshi_event(_kalshi_game_event(), nfl, now=now)
    assert game is not None
    assert game["id"] == "26DEC31BALCIN"
    assert game["shortLabel"] == "BAL vs CIN"
    assert game["status"] == "live"
    assert game["volume"] == pytest.approx(23_996_071.36)
    assert game["volume24h"] == pytest.approx(21_574_960.78)
    assert game["openInterest"] == pytest.approx(13_269_451.39)
    assert game["favorite"]["name"] == "Cincinnati"
    assert game["favorite"]["price"] == pytest.approx(0.61)
    assert game["favorite"]["priceChange24h"] == pytest.approx(-0.23)


@pytest.mark.parametrize("underdog_previous", ["0.2000", "0.0000"])
def test_kalshi_overview_follows_24h_ago_favorite_through_an_upset(underdog_previous):
    # Cincinnati fell from 80c to 20c. Kalshi sends 0 when a side has no earlier price,
    # and Baltimore's current 80c must not then count as its 24h-ago price.
    event = _kalshi_game_event()
    cincinnati, baltimore = event["markets"]
    cincinnati.update(last_price_dollars="0.2000", previous_price_dollars="0.8000")
    baltimore.update(last_price_dollars="0.8500", previous_price_dollars=underdog_previous)
    game = markets.normalize_kalshi_event(
        event, markets.LEAGUE_BY_ID["nfl"], now=datetime(2027, 1, 1, 3, 20, tzinfo=UTC)
    )
    assert game is not None
    assert game["favorite"]["name"] == "Cincinnati"
    assert game["favorite"]["priceChange24h"] == pytest.approx(-0.60)


def test_favorite_uses_current_prices_when_24h_ago_prices_cannot_be_compared():
    def side(name: str, price: float | None, delta: float | None) -> dict:
        return {"name": name, "price": price, "priceChange24h": delta}

    three_way = [side("Home", 0.2, -0.5), side("Draw", 0.3, None), side("Away", 0.5, None)]
    assert markets._pick_24h_ago_favorite(three_way)["name"] == "Away"
    assert markets._pick_24h_ago_favorite([side("A", 0.4, None), side("B", 0.6, None)])["name"] == "B"
    assert markets._pick_24h_ago_favorite([side("A", None, None)]) is None


def test_kalshi_detects_upcoming_and_ended_states():
    nfl = markets.LEAGUE_BY_ID["nfl"]
    before = datetime(2027, 1, 1, 0, 30, tzinfo=UTC)
    upcoming = markets.normalize_kalshi_event(_kalshi_game_event(), nfl, now=before)
    assert upcoming is not None
    assert upcoming["status"] == "upcoming"

    settled = markets.normalize_kalshi_event(_kalshi_game_event(status="settled"), nfl, now=before)
    assert settled is not None
    assert settled["status"] == "ended"


def test_kalshi_drilldown_combines_game_spread_and_props():
    nfl = markets.LEAGUE_BY_ID["nfl"]
    now = datetime(2027, 1, 1, 3, 20, tzinfo=UTC)
    rec_event = {
        "event_ticker": "KXNFLRECYDS-26DEC31BALCIN",
        "title": "Baltimore vs Cincinnati: Receiving Yards",
        "markets": [
            {
                "ticker": "KXNFLRECYDS-26DEC31BALCIN-CINJCHASE1-90",
                "yes_sub_title": "Ja'Marr Chase: 90+",
                "status": "active",
                "volume_fp": "94701.00",
                "volume_24h_fp": "90000.00",
                "open_interest_fp": "70000.00",
                "last_price_dollars": "0.5800",
                "previous_price_dollars": "0.5000",
            },
            {
                "ticker": "KXNFLRECYDS-26DEC31BALCIN-DUST",
                "yes_sub_title": "Backup: 150+",
                "status": "active",
                "volume_fp": "0.00",
                "volume_24h_fp": "0.00",
                "open_interest_fp": "0.00",
                "last_price_dollars": "0.0100",
                "previous_price_dollars": "0.0100",
            },
        ],
    }
    detail = markets.normalize_kalshi_game_detail(
        nfl,
        "26DEC31BALCIN",
        [
            ("KXNFLGAME", "Moneyline", _kalshi_game_event()),
            ("KXNFLRECYDS", "Receiving Yards", rec_event),
        ],
        now=now,
    )
    assert detail["unit"] == "contracts"
    assert [c["label"] for c in detail["categories"]] == ["Moneyline", "Receiving Yards"]
    assert len(detail["categories"][1]["markets"]) == 1
    assert detail["categories"][1]["markets"][0]["label"] == "Ja'Marr Chase: 90+"


# --- Route behavior & resilience --------------------------------------------


def test_kalshi_is_gated_off_by_default(monkeypatch):
    monkeypatch.delenv("ENABLE_KALSHI_MARKETS", raising=False)
    assert markets.kalshi_enabled() is False
    assert markets.available_venues() == ["polymarket"]

    with pytest.raises(HTTPException) as treemap_exc:
        asyncio.run(markets.get_markets_treemap(venue="kalshi"))
    assert treemap_exc.value.status_code == 403

    with pytest.raises(HTTPException) as detail_exc:
        asyncio.run(markets.get_market_game_detail("kalshi", "nfl", "26DEC31BALCIN"))
    assert detail_exc.value.status_code == 403


def test_kalshi_treemap_survives_partial_league_failure(monkeypatch):
    monkeypatch.setenv("ENABLE_KALSHI_MARKETS", "true")

    async def fake_get(url, params=None, timeout=None):
        series = (params or {}).get("series_ticker")
        resp = MagicMock()
        if series == "KXNFLGAME":
            resp.raise_for_status = MagicMock()
            resp.json = MagicMock(return_value={"events": [_kalshi_game_event()]})
            return resp
        if series == "KXNBAGAME":
            raise RuntimeError("upstream timeout")
        resp.raise_for_status = MagicMock()
        resp.json = MagicMock(return_value={"events": []})
        return resp

    client = MagicMock()
    client.get = AsyncMock(side_effect=fake_get)

    with patch.object(markets, "treemap_cache", UpstreamCache(ttl=60)), patch.object(markets, "get_http_client", return_value=client):
        result = asyncio.run(markets.get_markets_treemap(venue="kalshi"))

    assert result["venue"] == "kalshi"
    assert result["availableVenues"] == ["polymarket", "kalshi"]
    assert result["unit"] == "contracts"
    assert len(result["leagues"]) == 1
    assert result["leagues"][0]["id"] == "nfl"
    # Errors are sanitized (no raw exception text exposed publicly).
    assert result["errors"] == ["NBA unavailable"]


def _gamma_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _gamma_down(request):
    raise httpx.ConnectError("polymarket down")


def _fetch_treemaps(handler, *, series=None, stale=None, viewers=1) -> list[dict]:
    """The Polymarket treemap as `viewers` simultaneous requests get it."""
    sports = Cache({"poly_sports": 3600})
    sports.set("poly_sports", series or {"nfl": "12185"})
    treemaps = UpstreamCache(ttl=0)
    if stale:
        treemaps._entries["polymarket"] = (time.monotonic(), stale)

    async def fetch():
        return await asyncio.gather(*(markets.get_markets_treemap(venue="polymarket") for _ in range(viewers)))

    with (
        patch.object(markets, "cache", sports),
        patch.object(markets, "treemap_cache", treemaps),
        patch.object(markets, "get_http_client", return_value=_gamma_client(handler)),
    ):
        return asyncio.run(fetch())


def _fetch_treemap(handler, **kwargs) -> dict:
    return _fetch_treemaps(handler, **kwargs)[0]


def _gamma_nfl_handler(request):
    """Gamma with one open and one finished game, as it behaved on 2027-01-02."""
    events = [
        {**_poly_event(), "gameId": 1},
        {**_poly_event(slug="nfl-kc-lac-2027-01-01"), "gameId": None},
    ]
    params = request.url.params
    if request.url.path == "/events":
        if params.get("include_markets") == "false":
            events = [{k: v for k, v in e.items() if k != "markets"} for e in events]
        return httpx.Response(200, json=events)
    open_slug, closed_slug = (e["slug"] for e in events)
    slug = closed_slug if params.get("closed") == "true" else open_slug
    found = [{**events[0]["markets"][0], "slug": slug}] if slug in params.get_list("slug") else []
    return httpx.Response(200, json=found)


def test_polymarket_treemap_prices_open_and_finished_games_without_nested_markets():
    requests = []

    def handler(request):
        requests.append(request)
        return _gamma_nfl_handler(request)

    result = _fetch_treemap(handler)

    assert [r.url.params["include_markets"] for r in requests if r.url.path == "/events"] == ["false"]
    games = result["leagues"][0]["games"]
    assert {g["id"] for g in games} == {"nfl-bal-cin-2027-01-01", "nfl-kc-lac-2027-01-01"}
    assert all(g["favorite"]["name"] == "Bengals" for g in games)
    # Only the game missing from the open markets is looked up among closed ones.
    lookups = {r.url.params["closed"]: r.url.params.get_list("slug") for r in requests if r.url.path == "/markets"}
    assert lookups == {
        "false": ["nfl-bal-cin-2027-01-01", "nfl-kc-lac-2027-01-01"],
        "true": ["nfl-kc-lac-2027-01-01"],
    }


def test_polymarket_treemap_keeps_open_prices_when_the_closed_lookup_fails():
    def handler(request):
        failing = request.url.params.get("closed") == "true"
        return httpx.Response(500) if failing else _gamma_nfl_handler(request)

    games = {g["id"]: g for g in _fetch_treemap(handler)["leagues"][0]["games"]}
    assert games["nfl-bal-cin-2027-01-01"]["favorite"]["name"] == "Bengals"
    assert games["nfl-kc-lac-2027-01-01"]["favorite"] is None


def test_simultaneous_treemap_requests_share_one_refresh():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        return _gamma_nfl_handler(request)

    results = _fetch_treemaps(handler, viewers=5)
    assert len(results) == 5
    assert paths.count("/events") == 1


def test_polymarket_treemap_refuses_an_oversized_response(monkeypatch):
    # Gamma ignoring include_markets=false must fail the request, not exhaust memory.
    monkeypatch.setattr(markets, "POLYMARKET_MAX_RESPONSE_BYTES", 1000)
    read = 0

    async def body():
        nonlocal read
        for _ in range(100):
            read += 500
            yield b" " * 500

    with pytest.raises(HTTPException) as exc_info:
        _fetch_treemap(lambda request: httpx.Response(200, content=body()))
    assert exc_info.value.status_code == 502
    assert read <= 2000


def test_polymarket_treemap_keeps_tiles_when_prices_fail():
    def handler(request):
        return httpx.Response(500) if request.url.path == "/markets" else _gamma_nfl_handler(request)

    games = _fetch_treemap(handler)["leagues"][0]["games"]
    assert len(games) == 2
    assert all(g["favorite"] is None and g["outcomes"] == [] for g in games)


_STALE_TREEMAP = {
    "venue": "polymarket",
    "unit": "usd",
    "updatedAt": "2027-01-01T00:00:00+00:00",
    "leagues": [{"id": "nfl", "label": "NFL", "games": [{"id": "nfl-bal-cin-2027-01-01"}]}],
    "errors": [],
}


def test_total_outage_serves_stale_cache():
    result = _fetch_treemap(_gamma_down, series={"nfl": "12185", "nba": "10345"}, stale=_STALE_TREEMAP)
    assert result == {**_STALE_TREEMAP, "availableVenues": ["polymarket"]}


def test_outage_with_empty_offseason_leagues_serves_stale_cache():
    requested = []

    def handler(request):
        requested.append(request.url.params["series_id"])
        if requested[-1] == "12185":
            raise httpx.ConnectError("polymarket down")
        return httpx.Response(200, json=[])

    result = _fetch_treemap(handler, series={"nfl": "12185", "mlb": "3"}, stale=_STALE_TREEMAP)
    assert sorted(requested) == ["12185", "3"]
    assert result["leagues"] == _STALE_TREEMAP["leagues"]


def test_total_outage_without_stale_cache_returns_502():
    with pytest.raises(HTTPException) as exc_info:
        _fetch_treemap(_gamma_down)
    assert exc_info.value.status_code == 502


def test_game_detail_rejects_bad_league_or_id(monkeypatch):
    monkeypatch.setenv("ENABLE_KALSHI_MARKETS", "true")
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(markets.get_market_game_detail("kalshi", "bogus", "26DEC31BALCIN"))
    assert exc_info.value.status_code == 404

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(markets.get_market_game_detail("kalshi", "nfl", "../etc/passwd"))
    assert exc_info.value.status_code == 400


def test_kalshi_drilldown_endpoint_ignores_404_optional_series(monkeypatch):
    monkeypatch.setenv("ENABLE_KALSHI_MARKETS", "true")
    fresh_detail_cache = UpstreamCache(ttl=30, retention=1800)

    async def fake_get(url, params=None, timeout=None):
        resp = MagicMock()
        if url.endswith("/events/KXNFLGAME-26DEC31BALCIN"):
            resp.status_code = 200
            resp.raise_for_status = MagicMock()
            resp.json = MagicMock(return_value={"event": _kalshi_game_event()})
            return resp
        resp.status_code = 404
        return resp

    client = MagicMock()
    client.get = AsyncMock(side_effect=fake_get)

    with patch.object(markets, "game_detail_cache", fresh_detail_cache), patch.object(markets, "get_http_client", return_value=client):
        detail = asyncio.run(markets.get_market_game_detail("kalshi", "nfl", "26DEC31BALCIN"))

    assert detail["title"] == "Baltimore vs Cincinnati"
    assert [c["label"] for c in detail["categories"]] == ["Moneyline"]
