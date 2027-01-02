"""Prediction market game-volume treemap feeds for Kalshi and Polymarket.

Both exchanges expose unauthenticated public read APIs with different units:
- Polymarket Gamma API reports USD volume on a single multi-outcome event.
- Kalshi Trade API v2 reports contract counts ($1 notional payout) across
  separate binary team-win markets, and links spreads/totals/player props via
  a shared event-ticker suffix (e.g. 26DEC31BALCIN).

Keep venues separated at the API boundary so the frontend never sums USD and
contracts into one misleading number.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from .utils import UTC, Cache, UpstreamCache, get_http_client

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/markets", tags=["Markets"])

POLYMARKET_GAMMA_BASE = "https://gamma-api.polymarket.com"
KALSHI_READ_BASE = "https://external-api-read.kalshi.com/trade-api/v2"

Venue = Literal["kalshi", "polymarket"]

# Kalshi sets expected_expiration_time to roughly start + 3h across US team sports.
KALSHI_GAME_DURATION = timedelta(hours=3)
KALSHI_LIVE_GRACE = timedelta(hours=1, minutes=30)

# Maximum games per league returned on the overview treemap.
LEAGUE_GAME_LIMIT = 40
# Polymarket includes companion sub-events (props, inning winners) in the same series.
POLYMARKET_EVENT_FETCH_LIMIT = 80
# Far above a normal overview response (under 0.5 MB). See _get_polymarket_json.
POLYMARKET_MAX_RESPONSE_BYTES = 5_000_000
# Kalshi's /events endpoint is not sorted by volume; pull the max 200-event page before sorting.
KALSHI_EVENT_FETCH_LIMIT = 200
# Minimum volume/OI required to appear as a treemap tile.
MIN_TILE_VALUE = 1.0


def kalshi_enabled() -> bool:
    """Kalshi's Developer Agreement and Data ToS restrict redistribution; off by default."""
    return os.getenv("ENABLE_KALSHI_MARKETS", "").strip().lower() in {"1", "true", "yes"}


def available_venues() -> list[Venue]:
    return ["polymarket", "kalshi"] if kalshi_enabled() else ["polymarket"]


@dataclass(frozen=True)
class LeagueConfig:
    id: str
    label: str
    polymarket_sport: str
    kalshi_game_series: str
    kalshi_drilldown_series: tuple[tuple[str, str], ...]


LEAGUES: tuple[LeagueConfig, ...] = (
    LeagueConfig(
        id="nfl",
        label="NFL",
        polymarket_sport="nfl",
        kalshi_game_series="KXNFLGAME",
        kalshi_drilldown_series=(
            ("KXNFLGAME", "Moneyline"),
            ("KXNFLSPREAD", "Spreads"),
            ("KXNFLTOTAL", "Totals"),
            ("KXNFLPASSYDS", "Passing Yards"),
            ("KXNFLRSHYDS", "Rushing Yards"),
            ("KXNFLRECYDS", "Receiving Yards"),
            ("KXNFLREC", "Receptions"),
            ("KXNFLANYTD", "Anytime TD"),
        ),
    ),
    LeagueConfig(
        id="nba",
        label="NBA",
        polymarket_sport="nba",
        kalshi_game_series="KXNBAGAME",
        kalshi_drilldown_series=(
            ("KXNBAGAME", "Moneyline"),
            ("KXNBASPREAD", "Spreads"),
            ("KXNBATOTAL", "Totals"),
            ("KXNBAPTS", "Points"),
            ("KXNBAREB", "Rebounds"),
            ("KXNBAAST", "Assists"),
            ("KXNBA3PT", "Made 3s"),
            ("KXNBAPRA", "Pts+Reb+Ast"),
        ),
    ),
    LeagueConfig(
        id="nhl",
        label="NHL",
        polymarket_sport="nhl",
        kalshi_game_series="KXNHLGAME",
        kalshi_drilldown_series=(
            ("KXNHLGAME", "Moneyline"),
            ("KXNHLSPREAD", "Spreads"),
            ("KXNHLTOTAL", "Totals"),
        ),
    ),
    LeagueConfig(
        id="cfb",
        label="CFB",
        polymarket_sport="cfb",
        kalshi_game_series="KXNCAAFGAME",
        kalshi_drilldown_series=(
            ("KXNCAAFGAME", "Moneyline"),
            ("KXNCAAFSPREAD", "Spreads"),
            ("KXNCAAFTOTAL", "Totals"),
        ),
    ),
    LeagueConfig(
        id="cbb",
        label="CBB",
        polymarket_sport="cbb",
        kalshi_game_series="KXNCAAMBGAME",
        kalshi_drilldown_series=(
            ("KXNCAAMBGAME", "Moneyline"),
            ("KXNCAAMBSPREAD", "Spreads"),
            ("KXNCAAMBTOTAL", "Totals"),
        ),
    ),
    LeagueConfig(
        id="mlb",
        label="MLB",
        polymarket_sport="mlb",
        kalshi_game_series="KXMLBGAME",
        kalshi_drilldown_series=(
            ("KXMLBGAME", "Moneyline"),
            ("KXMLBSPREAD", "Spreads"),
            ("KXMLBTOTAL", "Totals"),
        ),
    ),
    LeagueConfig(
        id="wnba",
        label="WNBA",
        polymarket_sport="wnba",
        kalshi_game_series="KXWNBAGAME",
        kalshi_drilldown_series=(
            ("KXWNBAGAME", "Moneyline"),
            ("KXWNBASPREAD", "Spreads"),
            ("KXWNBATOTAL", "Totals"),
        ),
    ),
    LeagueConfig(
        id="ufc",
        label="UFC",
        polymarket_sport="ufc",
        kalshi_game_series="KXUFCFIGHT",
        kalshi_drilldown_series=(("KXUFCFIGHT", "Moneyline"),),
    ),
)

LEAGUE_BY_ID: dict[str, LeagueConfig] = {cfg.id: cfg for cfg in LEAGUES}

# Category buckets for Polymarket's sportsMarketType values.
_POLY_CATEGORY_MAP: dict[str, tuple[str, str]] = {
    "moneyline": ("moneyline", "Moneyline"),
    "spreads": ("spreads", "Spreads"),
    "totals": ("totals", "Totals"),
    "team_totals": ("team_totals", "Team Totals"),
    "points": ("props", "Player Props"),
    "rebounds": ("props", "Player Props"),
    "assists": ("props", "Player Props"),
    "threes": ("props", "Player Props"),
    "blocks": ("props", "Player Props"),
    "steals": ("props", "Player Props"),
    "passing_yards": ("props", "Player Props"),
    "passing_touchdowns": ("props", "Player Props"),
    "rushing_yards": ("props", "Player Props"),
    "rushing_touchdowns": ("props", "Player Props"),
    "receiving_yards": ("props", "Player Props"),
    "receiving_touchdowns": ("props", "Player Props"),
    "receptions": ("props", "Player Props"),
    "longest_reception": ("props", "Player Props"),
    "longest_rush": ("props", "Player Props"),
    "anytime_touchdowns": ("props", "Player Props"),
    "first_touchdowns": ("props", "Player Props"),
    "two_plus_touchdowns": ("props", "Player Props"),
    "three_plus_touchdowns": ("props", "Player Props"),
    "touchdowns": ("props", "Player Props"),
}

# Companion sub-events share the game's base slug plus a suffix, such as:
#   nfl-bal-cin-2027-01-01-player-props
#   mlb-lad-nyy-2026-06-10-1st-inning-winner
_POLY_COMPANION_SLUG = re.compile(r"^([a-z]+-[a-z0-9]+-[a-z0-9]+-\d{4}-\d{2}-\d{2})-(.+)$")
# Slugs look like "nfl-bal-cin-2027-01-01" or "nba-mia-okc-2026-12-31".
_POLY_GAME_SLUG = re.compile(r"^[a-z]+-([a-z0-9]+)-([a-z0-9]+)-\d{4}-\d{2}-\d{2}$")

_PERIOD_PREFIXES = ("q1_", "q2_", "q3_", "q4_", "first_half_", "second_half_")

cache = Cache({
    "poly_sports": 3600,
})
# Viewers poll together, so they must share one refresh: each one holds megabytes of JSON.
treemap_cache = UpstreamCache(ttl=60)
game_detail_cache = UpstreamCache(ttl=30, retention=1800)


# --- parsing helpers --------------------------------------------------------


def _to_float(value, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if num == num else default  # reject NaN


def _to_optional_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num == num else None


def _parse_json_list(value) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
    return []


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _round2(value: float) -> float:
    return round(value, 2)


def _round4(value: float | None) -> float | None:
    return round(value, 4) if value is not None else None


def _pick_24h_ago_favorite(outcomes: list[dict]) -> dict | None:
    """The side that was favored 24 hours ago, whatever its price is now.

    Picking by current price would switch to the underdog once it passes 50c, so
    an upset would show as a gain.
    """
    priced = [o for o in outcomes if o["price"] is not None]
    if not priced:
        return None

    baselines = [
        _round4(o["price"] - o["priceChange24h"]) if o["priceChange24h"] is not None else None
        for o in priced
    ]
    if None in baselines:
        known = [b for b in baselines if b is not None]
        if len(priced) == 2 and known:
            # The two sides sum to about 1, so one old price gives the other.
            baselines = [b if b is not None else 1 - known[0] for b in baselines]
        else:
            # Don't compare one side's old price with another's current one.
            baselines = [o["price"] for o in priced]
    return priced[baselines.index(max(baselines))]


# --- Polymarket normalization -----------------------------------------------


def _poly_category(
    market_type: str | None,
    *,
    default: tuple[str, str] = ("other", "Other"),
) -> tuple[str, str]:
    key = (market_type or "").strip().lower()
    if key in _POLY_CATEGORY_MAP:
        return _POLY_CATEGORY_MAP[key]
    if key.startswith(_PERIOD_PREFIXES):
        return ("periods", "Halves & Quarters")
    if "prop" in key or "player" in key:
        return ("props", "Player Props")
    return default


def _poly_companion_parent_slug(slug: str) -> str | None:
    match = _POLY_COMPANION_SLUG.match((slug or "").strip().lower())
    return match.group(1) if match else None


def _poly_is_game_event(event: dict) -> bool:
    slug = str(event.get("slug") or "")
    if _poly_companion_parent_slug(slug):
        return False
    # The slug covers real matchups where Gamma omits gameId, while still dropping
    # non-game futures/polls (e.g. CFB AP Poll events).
    return event.get("gameId") is not None or bool(_POLY_GAME_SLUG.match(slug))


def _poly_short_label(slug: str, title: str) -> str:
    match = _POLY_GAME_SLUG.match(slug or "")
    if match:
        away, home = match.group(1).upper(), match.group(2).upper()
        if len(away) <= 5 and len(home) <= 5:
            return f"{away} @ {home}"
    return title


def _poly_event_status(event: dict) -> Literal["live", "upcoming", "ended"]:
    if event.get("ended") or event.get("closed"):
        return "ended"
    if event.get("live"):
        return "live"
    return "upcoming"


def _poly_extract_outcomes(market: dict | None) -> tuple[list[dict], dict | None]:
    if not market:
        return [], None
    names = _parse_json_list(market.get("outcomes"))
    prices = [_to_optional_float(p) for p in _parse_json_list(market.get("outcomePrices"))]
    change_0 = _to_optional_float(market.get("oneDayPriceChange"))
    mkt_vol = _to_float(market.get("volumeNum") if market.get("volumeNum") is not None else market.get("volume"))
    mkt_vol24 = _to_float(market.get("volume24hr"))

    outcomes: list[dict] = []
    for idx, name in enumerate(names):
        price = prices[idx] if idx < len(prices) else None
        # Gamma's oneDayPriceChange tracks outcome[0]; flip sign for outcome[1] in 2-way markets.
        delta: float | None = None
        if change_0 is not None:
            if idx == 0:
                delta = change_0
            elif idx == 1 and len(names) == 2:
                delta = -change_0
        outcomes.append({
            "name": str(name),
            "price": _round4(price),
            "priceChange24h": _round4(delta),
            "volume": _round2(mkt_vol) if idx == 0 else None,
            "volume24h": _round2(mkt_vol24) if idx == 0 else None,
        })

    return outcomes, _pick_24h_ago_favorite(outcomes)


def _poly_title_names_first_outcome(market: dict, outcomes: list[dict]) -> bool:
    """Whether a market is about its first outcome: the spread team, Over, or Yes.

    Those tiles follow that side, so a losing line shows a drop. Moneylines (full game,
    half or quarter) and races to N points name no side, so they follow the favorite.
    """
    if not outcomes:
        return False
    market_type = (market.get("sportsMarketType") or "").lower()
    return "spread" in market_type or outcomes[0]["name"].lower() in {"over", "yes"}


def normalize_polymarket_event(event: dict, league: LeagueConfig) -> dict | None:
    """One treemap tile, without prices: see attach_polymarket_prices."""
    volume = _to_float(event.get("volume"))
    volume24h = _to_float(event.get("volume24hr"))
    open_interest = _to_float(event.get("openInterest"))
    liquidity = _to_optional_float(event.get("liquidity"))

    if max(volume, volume24h, open_interest) < MIN_TILE_VALUE:
        return None

    slug = str(event.get("slug") or event.get("id") or "")
    title = str(event.get("title") or slug)
    return {
        "id": slug,
        "eventKey": slug,
        "league": league.id,
        "title": title,
        "shortLabel": _poly_short_label(slug, title),
        "status": _poly_event_status(event),
        "startTime": event.get("startTime") or event.get("eventDate"),
        "score": event.get("score") or None,
        "period": event.get("period") or None,
        "volume": _round2(volume),
        "volume24h": _round2(volume24h),
        "openInterest": _round2(open_interest),
        "liquidity": _round2(liquidity) if liquidity is not None else None,
        "favorite": None,
        "outcomes": [],
        "url": f"https://polymarket.com/event/{slug}" if slug else None,
    }


def normalize_polymarket_league_events(events: list[dict], league: LeagueConfig) -> list[dict]:
    """Normalize a league's Gamma events, folding companion -player-props events into their parent game."""
    companions: dict[str, list[dict]] = defaultdict(list)
    game_events: list[dict] = []

    for event in events:
        slug = str(event.get("slug") or "")
        parent_slug = _poly_companion_parent_slug(slug)
        if parent_slug:
            companions[parent_slug].append(event)
            continue
        if _poly_is_game_event(event):
            game_events.append(event)

    games: list[dict] = []
    for event in game_events:
        slug = str(event.get("slug") or "").strip().lower()
        extras = companions.get(slug) or []
        if extras:
            merged = {
                **event,
                "volume": _to_float(event.get("volume")) + sum(_to_float(e.get("volume")) for e in extras),
                "volume24hr": _to_float(event.get("volume24hr")) + sum(_to_float(e.get("volume24hr")) for e in extras),
                "openInterest": _to_float(event.get("openInterest")) + sum(_to_float(e.get("openInterest")) for e in extras),
            }
            normalized = normalize_polymarket_event(merged, league)
            if normalized:
                extra_liq = sum(_to_float(e.get("liquidity")) for e in extras)
                if normalized["liquidity"] is not None and extra_liq > 0:
                    normalized["liquidity"] = _round2(normalized["liquidity"] + extra_liq)
                games.append(normalized)
        else:
            normalized = normalize_polymarket_event(event, league)
            if normalized:
                games.append(normalized)

    games.sort(key=lambda g: -(g["volume24h"] or g["volume"]))
    return games[:LEAGUE_GAME_LIMIT]


def attach_polymarket_prices(games: list[dict], moneylines: dict[str, dict]) -> None:
    """Add prices to tiles from moneyline markets keyed by slug, which is also the event's slug."""
    for game in games:
        game["outcomes"], game["favorite"] = _poly_extract_outcomes(moneylines.get(game["id"]))


def normalize_polymarket_game_detail(
    event: dict,
    league: LeagueConfig,
    *,
    extra_events: list[dict] | None = None,
) -> dict:
    buckets: dict[str, dict] = {}
    total_vol = 0.0
    total_vol24 = 0.0
    companions = extra_events or []
    total_oi = _to_float(event.get("openInterest")) + sum(
        _to_float(e.get("openInterest")) for e in companions
    )

    event_sources: list[tuple[dict, tuple[str, str]]] = [(event, ("other", "Other"))]
    for companion in companions:
        default_cat = (
            ("props", "Player Props")
            if str(companion.get("slug") or "").lower().endswith("-player-props")
            else ("other", "Other")
        )
        event_sources.append((companion, default_cat))

    for source_event, default_cat in event_sources:
        for market in source_event.get("markets") or []:
            vol = _to_float(market.get("volumeNum") if market.get("volumeNum") is not None else market.get("volume"))
            vol24 = _to_float(market.get("volume24hr"))
            if max(vol, vol24) < MIN_TILE_VALUE:
                continue
            total_vol += vol
            total_vol24 += vol24

            cat_id, cat_label = _poly_category(market.get("sportsMarketType"), default=default_cat)
            bucket = buckets.setdefault(cat_id, {"id": cat_id, "label": cat_label, "markets": []})

            outcomes, favorite = _poly_extract_outcomes(market)
            lead = outcomes[0] if _poly_title_names_first_outcome(market, outcomes) else favorite
            lead_price = lead["price"] if lead else None
            lead_delta = lead["priceChange24h"] if lead else None
            lead_name = lead["name"] if lead else ""
            sublabel = (
                f"{lead_name} {round(lead_price * 100)}¢"
                if lead_price is not None and lead_name
                else f"{round(lead_price * 100)}¢"
                if lead_price is not None
                else None
            )
            label = str(market.get("groupItemTitle") or market.get("question") or market.get("slug") or "Market")
            bucket["markets"].append({
                "id": str(market.get("id") or market.get("slug") or label),
                "label": label,
                "sublabel": sublabel,
                "marketType": market.get("sportsMarketType") or "other",
                "price": lead_price,
                "priceChange24h": lead_delta,
                "volume": _round2(vol),
                "volume24h": _round2(vol24),
                "openInterest": None,
            })

    categories = []
    for bucket in buckets.values():
        bucket["markets"].sort(key=lambda m: -(m["volume24h"] or m["volume"] or 0.0))
        # Cap each category to its top 40 active lines so dense prop lists stay readable.
        bucket["markets"] = bucket["markets"][:40]
        categories.append(bucket)
    categories.sort(key=lambda c: -sum(m["volume"] for m in c["markets"]))

    slug = str(event.get("slug") or "")
    reported_vol = _to_float(event.get("volume")) + sum(_to_float(e.get("volume")) for e in companions)
    reported_vol24 = _to_float(event.get("volume24hr")) + sum(_to_float(e.get("volume24hr")) for e in companions)
    return {
        "venue": "polymarket",
        "unit": "usd",
        "league": league.id,
        "gameId": slug,
        "title": str(event.get("title") or slug),
        "status": _poly_event_status(event),
        "startTime": event.get("startTime") or event.get("eventDate"),
        "score": event.get("score") or None,
        "period": event.get("period") or None,
        "updatedAt": datetime.now(UTC).isoformat(),
        "totalVolume": _round2(reported_vol or total_vol),
        "totalVolume24h": _round2(reported_vol24 or total_vol24),
        "totalOpenInterest": _round2(total_oi),
        "url": f"https://polymarket.com/event/{slug}" if slug else None,
        "categories": categories,
    }


# --- Kalshi normalization ---------------------------------------------------


def kalshi_event_suffix(event_ticker: str) -> str:
    """Extract the shared game suffix (e.g. '26DEC31BALCIN' from 'KXNFLGAME-26DEC31BALCIN')."""
    _, sep, suffix = (event_ticker or "").partition("-")
    return suffix if sep else (event_ticker or "")


def _kalshi_short_label(sub_title: str | None, title: str, event_ticker: str) -> str:
    # sub_title looks like "BAL vs CIN (Dec 31)" -> "BAL vs CIN".
    if sub_title:
        cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", sub_title).strip()
        if cleaned:
            return cleaned
    return title or event_ticker


def _kalshi_status(markets: list[dict], now: datetime) -> tuple[Literal["live", "upcoming", "ended"], str | None]:
    active_markets = [m for m in markets if str(m.get("status") or "").lower() in {"active", "open"}]
    expirations = [dt for m in markets if (dt := _parse_iso(m.get("expected_expiration_time"))) is not None]
    earliest_exp = min(expirations) if expirations else None
    estimated_start = earliest_exp - KALSHI_GAME_DURATION if earliest_exp else None
    start_iso = estimated_start.isoformat() if estimated_start else None

    if not active_markets:
        return "ended", start_iso

    if estimated_start is None:
        return "upcoming", None

    prices = [_to_optional_float(m.get("last_price_dollars")) for m in active_markets]
    max_price = max((p for p in prices if p is not None), default=0.0)

    if now < estimated_start:
        return "upcoming", start_iso
    if earliest_exp and now > earliest_exp + KALSHI_LIVE_GRACE and max_price >= 0.98:
        return "ended", start_iso
    return "live", start_iso


def _kalshi_market_numbers(m: dict) -> tuple[float, float, float, float | None, float | None]:
    vol = _to_float(m.get("volume_fp") if m.get("volume_fp") is not None else m.get("volume"))
    vol24 = _to_float(m.get("volume_24h_fp") if m.get("volume_24h_fp") is not None else m.get("volume_24h"))
    oi = _to_float(m.get("open_interest_fp") if m.get("open_interest_fp") is not None else m.get("open_interest"))
    last_price = _to_optional_float(m.get("last_price_dollars"))
    prev_price = _to_optional_float(m.get("previous_price_dollars"))
    delta = (
        last_price - prev_price
        if (last_price is not None and prev_price is not None and prev_price > 0)
        else None
    )
    return vol, vol24, oi, last_price, delta


def normalize_kalshi_event(event: dict, league: LeagueConfig, *, now: datetime) -> dict | None:
    markets = event.get("markets") or []
    if not markets:
        return None

    total_vol = 0.0
    total_vol24 = 0.0
    total_oi = 0.0
    outcomes: list[dict] = []

    for m in markets:
        vol, vol24, oi, last_price, delta = _kalshi_market_numbers(m)
        total_vol += vol
        total_vol24 += vol24
        total_oi += oi

        name = str(m.get("yes_sub_title") or m.get("title") or m.get("ticker") or "")
        outcomes.append({
            "name": name,
            "ticker": m.get("ticker"),
            "price": _round4(last_price),
            "priceChange24h": _round4(delta),
            "volume": _round2(vol),
            "volume24h": _round2(vol24),
            "openInterest": _round2(oi),
        })

    if max(total_vol, total_vol24, total_oi) < MIN_TILE_VALUE:
        return None

    status, start_iso = _kalshi_status(markets, now)
    favorite = _pick_24h_ago_favorite(outcomes)

    event_ticker = str(event.get("event_ticker") or "")
    suffix = kalshi_event_suffix(event_ticker)
    title = str(event.get("title") or event_ticker)
    series_lower = league.kalshi_game_series.lower()
    return {
        "id": suffix,
        "eventKey": event_ticker,
        "league": league.id,
        "title": title,
        "shortLabel": _kalshi_short_label(event.get("sub_title"), title, event_ticker),
        "status": status,
        "startTime": start_iso,
        "score": None,
        "period": None,
        "volume": _round2(total_vol),
        "volume24h": _round2(total_vol24),
        "openInterest": _round2(total_oi),
        "liquidity": None,
        "favorite": favorite,
        "outcomes": outcomes,
        "url": f"https://kalshi.com/markets/{series_lower}/{event_ticker.lower()}" if event_ticker else None,
    }


def normalize_kalshi_game_detail(
    league: LeagueConfig,
    suffix: str,
    series_events: list[tuple[str, str, dict]],
    *,
    now: datetime,
) -> dict:
    categories = []
    total_vol = 0.0
    total_vol24 = 0.0
    total_oi = 0.0
    title = suffix
    status: Literal["live", "upcoming", "ended"] = "upcoming"
    start_iso: str | None = None
    primary_ticker: str | None = None

    for series_ticker, category_label, event in series_events:
        raw_markets = event.get("markets") or []
        if series_ticker == league.kalshi_game_series:
            title = str(event.get("title") or title)
            primary_ticker = str(event.get("event_ticker") or "")
            status, start_iso = _kalshi_status(raw_markets, now)

        cat_markets = []
        for m in raw_markets:
            vol, vol24, oi, last_price, delta = _kalshi_market_numbers(m)
            if max(vol, vol24, oi) < MIN_TILE_VALUE:
                continue
            total_vol += vol
            total_vol24 += vol24
            total_oi += oi

            label = str(m.get("yes_sub_title") or m.get("title") or m.get("ticker") or "")
            cat_markets.append({
                "id": str(m.get("ticker") or label),
                "label": label,
                "sublabel": f"{round(last_price * 100)}¢" if last_price is not None else None,
                "marketType": series_ticker,
                "price": _round4(last_price),
                "priceChange24h": _round4(delta),
                "volume": _round2(vol),
                "volume24h": _round2(vol24),
                "openInterest": _round2(oi),
            })

        if cat_markets:
            cat_markets.sort(key=lambda item: -(item["volume24h"] or item["volume"] or 0.0))
            categories.append({
                "id": series_ticker.lower(),
                "label": category_label,
                "markets": cat_markets[:40],
            })

    categories.sort(key=lambda c: -sum(m["volume"] for m in c["markets"]))
    series_lower = league.kalshi_game_series.lower()
    return {
        "venue": "kalshi",
        "unit": "contracts",
        "league": league.id,
        "gameId": suffix,
        "title": title,
        "status": status,
        "startTime": start_iso,
        "score": None,
        "period": None,
        "updatedAt": now.isoformat(),
        "totalVolume": _round2(total_vol),
        "totalVolume24h": _round2(total_vol24),
        "totalOpenInterest": _round2(total_oi),
        "url": f"https://kalshi.com/markets/{series_lower}/{primary_ticker.lower()}" if primary_ticker else None,
        "categories": categories,
    }


# --- upstream fetchers ------------------------------------------------------


async def _polymarket_series_map() -> dict[str, str]:
    cached = cache.get("poly_sports")
    if cached:
        return cached
    try:
        resp = await get_http_client().get(f"{POLYMARKET_GAMMA_BASE}/sports", timeout=15.0)
        resp.raise_for_status()
        rows = resp.json()
        mapping = {
            str(item.get("sport") or "").lower(): str(item.get("series"))
            for item in rows
            if item.get("sport") and item.get("series")
        }
        cache.set("poly_sports", mapping)
        return mapping
    except Exception:
        stale = cache.get_stale("poly_sports")
        if stale:
            logger.warning("Polymarket /sports fetch failed; using stale series map", exc_info=True)
            return stale
        raise


async def _get_polymarket_json(path: str, params: list[tuple[str, str]]) -> list[dict]:
    """GET a Gamma list, giving up rather than reading an oversized response.

    Events with their markets run to 64 MB for the NFL alone, which pushed the API
    past Render's 512 MB limit (2027-01-02). `include_markets=false` avoids that but
    isn't in Gamma's docs, so don't rely on it being honored.
    """
    async with get_http_client().stream("GET", f"{POLYMARKET_GAMMA_BASE}{path}", params=params, timeout=15.0) as resp:
        resp.raise_for_status()
        body = bytearray()
        async for chunk in resp.aiter_bytes():
            body += chunk
            if len(body) > POLYMARKET_MAX_RESPONSE_BYTES:
                raise RuntimeError(f"Polymarket {path} response exceeded {POLYMARKET_MAX_RESPONSE_BYTES} bytes")
    return json.loads(body)


async def _fetch_polymarket_moneylines(league: LeagueConfig, slugs: list[str]) -> dict[str, dict]:
    """Moneyline markets by slug, leaving out any that can't be fetched.

    Gamma lists open markets unless asked for closed ones.
    """
    found: dict[str, dict] = {}
    for closed in ("false", "true"):
        missing = sorted(set(slugs) - found.keys())
        if not missing:
            break
        try:
            page = await _get_polymarket_json("/markets", [
                ("closed", closed), ("limit", str(len(missing))), *(("slug", slug) for slug in missing),
            ])
        except Exception:
            # Tile sizes don't need prices, so keep what we have.
            logger.warning("Polymarket moneyline fetch failed for %s (closed=%s)", league.id, closed, exc_info=True)
            continue
        found.update({market["slug"]: market for market in page if market.get("slug")})
    return found


async def _fetch_polymarket_league(league: LeagueConfig, series_id: str) -> list[dict]:
    events = await _get_polymarket_json("/events", [
        ("active", "true"),
        ("closed", "false"),
        ("series_id", series_id),
        ("order", "volume24hr"),
        ("ascending", "false"),
        ("limit", str(POLYMARKET_EVENT_FETCH_LIMIT)),
        ("include_markets", "false"),
    ])
    games = normalize_polymarket_league_events(events, league)
    attach_polymarket_prices(games, await _fetch_polymarket_moneylines(league, [game["id"] for game in games]))
    return games


def _assemble_venue_treemap(
    venue: Venue,
    unit: Literal["usd", "contracts"],
    leagues: list[LeagueConfig],
    results: list,
    *,
    now: datetime,
) -> dict:
    leagues_out = []
    errors = []
    for league, result in zip(leagues, results):
        if isinstance(result, Exception):
            logger.warning("%s fetch failed for %s: %s", venue, league.id, result)
            errors.append(f"{league.label} unavailable")
            continue
        if result:
            leagues_out.append({"id": league.id, "label": league.label, "games": result})

    # If failures left nothing to show, raise so the route serves stale cache or 502
    # instead of overwriting a good cached snapshot with an empty 200 payload. Don't
    # require every league to fail: off-season leagues succeed with no events.
    if errors and not leagues_out:
        raise RuntimeError(f"No {venue} league returned games and {len(errors)} failed")

    leagues_out.sort(key=lambda lg: -sum(g["volume24h"] for g in lg["games"]))
    return {
        "venue": venue,
        "availableVenues": available_venues(),
        "unit": unit,
        "updatedAt": now.isoformat(),
        "leagues": leagues_out,
        "errors": errors,
    }


async def _fetch_polymarket_treemap() -> dict:
    series_map = await _polymarket_series_map()
    tasks = []
    active_leagues: list[LeagueConfig] = []
    for league in LEAGUES:
        series_id = series_map.get(league.polymarket_sport)
        if series_id:
            active_leagues.append(league)
            tasks.append(_fetch_polymarket_league(league, series_id))

    results = await asyncio.gather(*tasks, return_exceptions=True)
    return _assemble_venue_treemap("polymarket", "usd", active_leagues, results, now=datetime.now(UTC))


async def _fetch_kalshi_league(league: LeagueConfig, *, now: datetime) -> list[dict]:
    resp = await get_http_client().get(
        f"{KALSHI_READ_BASE}/events",
        params={
            "series_ticker": league.kalshi_game_series,
            "status": "open",
            "with_nested_markets": "true",
            "limit": KALSHI_EVENT_FETCH_LIMIT,
        },
        timeout=15.0,
    )
    resp.raise_for_status()
    payload = resp.json()
    games = []
    for event in payload.get("events") or []:
        normalized = normalize_kalshi_event(event, league, now=now)
        if normalized:
            games.append(normalized)
    games.sort(key=lambda g: -(g["volume24h"] or g["volume"]))
    return games[:LEAGUE_GAME_LIMIT]


async def _fetch_kalshi_treemap() -> dict:
    now = datetime.now(UTC)
    results = await asyncio.gather(
        *(_fetch_kalshi_league(league, now=now) for league in LEAGUES),
        return_exceptions=True,
    )
    return _assemble_venue_treemap("kalshi", "contracts", list(LEAGUES), results, now=now)


async def _fetch_kalshi_single_event(event_ticker: str) -> dict | None:
    resp = await get_http_client().get(
        f"{KALSHI_READ_BASE}/events/{event_ticker}",
        params={"with_nested_markets": "true"},
        timeout=15.0,
    )
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    payload = resp.json()
    event = payload.get("event")
    if not event:
        return None
    # Kalshi's /events/{ticker} returns top-level `markets` alongside `event`.
    if "markets" not in event and isinstance(payload.get("markets"), list):
        event = {**event, "markets": payload["markets"]}
    return event


# --- HTTP routes ------------------------------------------------------------


@router.get("/treemap")
async def get_markets_treemap(
    venue: Venue = Query(default="polymarket", description="Prediction market venue"),
):
    if venue == "kalshi" and not kalshi_enabled():
        raise HTTPException(status_code=403, detail="Kalshi market feed is disabled")

    try:
        data = await treemap_cache.fetch(
            venue, _fetch_kalshi_treemap if venue == "kalshi" else _fetch_polymarket_treemap
        )
    except Exception as exc:
        logger.error("Markets treemap fetch failed for %s: %s", venue, exc, exc_info=True)
        raise HTTPException(status_code=502, detail=f"{venue} market feed unavailable") from exc
    return {**data, "availableVenues": available_venues()}


@router.get("/game/{venue}/{league_id}/{game_id}")
async def get_market_game_detail(venue: Venue, league_id: str, game_id: str):
    if venue == "kalshi" and not kalshi_enabled():
        raise HTTPException(status_code=403, detail="Kalshi market feed is disabled")

    league = LEAGUE_BY_ID.get(league_id.lower())
    if not league:
        raise HTTPException(status_code=404, detail=f"Unknown league '{league_id}'")

    # Reject path-traversal or malformed IDs early.
    if not re.match(r"^[A-Za-z0-9_-]{2,120}$", game_id):
        raise HTTPException(status_code=400, detail="Invalid game identifier")

    cache_key = f"detail:{venue}:{league.id}:{game_id}"

    if venue == "polymarket":
        async def fetch_slug(slug: str) -> dict | None:
            resp = await get_http_client().get(
                f"{POLYMARKET_GAMMA_BASE}/events",
                params={"slug": slug},
                timeout=15.0,
            )
            resp.raise_for_status()
            events = resp.json()
            return events[0] if events else None

        async def load_poly():
            main_res, props_res = await asyncio.gather(
                fetch_slug(game_id),
                fetch_slug(f"{game_id}-player-props"),
                return_exceptions=True,
            )
            if isinstance(main_res, Exception):
                raise main_res
            if not main_res:
                raise HTTPException(status_code=404, detail="Polymarket game not found")
            extras = []
            if isinstance(props_res, dict):
                extras.append(props_res)
            elif isinstance(props_res, Exception):
                logger.warning("Polymarket companion player-props fetch failed for %s: %s", game_id, props_res)
            return normalize_polymarket_game_detail(main_res, league, extra_events=extras)

        try:
            return await game_detail_cache.fetch(cache_key, load_poly)
        except HTTPException:
            raise
        except Exception as exc:
            logger.error("Polymarket detail fetch failed for %s: %s", game_id, exc, exc_info=True)
            raise HTTPException(status_code=502, detail="Polymarket game detail unavailable") from exc

    async def load_kalshi():
        now = datetime.now(UTC)
        suffix = kalshi_event_suffix(game_id) if "-" in game_id else game_id
        pairs = league.kalshi_drilldown_series
        results = await asyncio.gather(
            *(_fetch_kalshi_single_event(f"{series}-{suffix}") for series, _ in pairs),
            return_exceptions=True,
        )
        found: list[tuple[str, str, dict]] = []
        for (series, label), result in zip(pairs, results):
            if isinstance(result, Exception):
                logger.warning("Kalshi drilldown failed for %s-%s: %s", series, suffix, result)
                continue
            if result is not None:
                found.append((series, label, result))
        if not found:
            raise HTTPException(status_code=404, detail="Kalshi game not found")
        return normalize_kalshi_game_detail(league, suffix, found, now=now)

    try:
        return await game_detail_cache.fetch(cache_key, load_kalshi)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Kalshi detail fetch failed for %s: %s", game_id, exc, exc_info=True)
        raise HTTPException(status_code=502, detail="Kalshi game detail unavailable") from exc
