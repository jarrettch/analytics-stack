"""Read endpoints for the NFL props at a glance page. See specs/props_page.md.

Current lines come from the raw props table, past closes from
nfl_player_prop_lines, and results from nflverse. Nothing here calls SharpAPI.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta

from fastapi import APIRouter, HTTPException

from . import nfl, nflverse, utils

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/nfl/props", tags=["NFL"])

MARKETS = tuple(nflverse.STAT_COLUMNS)
# Past closes are DraftKings only, so every bar for a player uses the same book.
BOOKS = ("draftkings", "fanduel")
HISTORY_BOOK = "draftkings"
HISTORY_GAMES = 10
PAGE_SIZE = 1000
MAX_PAGES = 20
# A sweep takes about two minutes. A line missing from the newest one was pulled.
SWEEP_SPAN = timedelta(minutes=15)

CURRENT_COLUMNS = (
    "id,bookmaker_id,market_type,selection_name,side,line,american_odds,"
    "starts_at,provider_timestamp,last_provider_timestamp"
)
CLOSE_COLUMNS = "game_date,matchup_key,selection_name,market_type,starts_at,close_line,close_seen_at"

_details = utils.UpstreamCache(ttl=60)
_games = utils.UpstreamCache(ttl=60)


def _pages(query) -> list[dict]:
    """Every row; PostgREST returns at most 1,000 at a time. `query` must be ordered."""
    rows: list[dict] = []
    for page in range(MAX_PAGES):
        start = page * PAGE_SIZE
        chunk = query().range(start, start + PAGE_SIZE - 1).execute().data or []
        rows.extend(chunk)
        if len(chunk) < PAGE_SIZE:
            return rows
    raise RuntimeError(f"NFL props query exceeded {MAX_PAGES} pages")


def _usable_lines(game_date: str, matchup_key: str, columns: str):
    return (
        utils.supabase.table("nfl_player_prop_odds").select(columns)
        .eq("game_date", game_date).eq("matchup_key", matchup_key)
        .in_("bookmaker_id", BOOKS).eq("market_shape", "line").eq("is_active", True)
        .eq("is_stale_pregame_price", False).eq("is_main_line", True)
    )


def fetch_current_rows(game_date: str, matchup_key: str) -> list[dict]:
    return _pages(lambda: _usable_lines(game_date, matchup_key, CURRENT_COLUMNS).order("id"))


def fetch_closes(games: list[nflverse.Game]) -> list[dict]:
    """Saved closes for these games. Matched on both date and matchup by the caller."""
    if not games:
        return []
    return _pages(lambda: (
        utils.supabase.table("nfl_player_prop_lines").select(CLOSE_COLUMNS)
        .eq("bookmaker_id", HISTORY_BOOK)
        .in_("game_date", sorted({game.game_date for game in games}))
        .in_("matchup_key", sorted({game.matchup_key for game in games}))
        .order("selection_name").order("market_type").order("game_date").order("matchup_key")
    ))


def has_lines(game_date: str, matchup_key: str) -> bool:
    return bool(_usable_lines(game_date, matchup_key, "id").limit(1).execute().data)


def current_lines(rows: list[dict]) -> tuple[dict, datetime | None]:
    """(player, market) -> book -> latest pregame line, and when the newest was seen.

    The line last confirmed before kickoff wins, as in ops.save_nfl_player_prop_lines,
    so the page freezes at kickoff by itself.
    """
    cells: dict[tuple, list[tuple]] = {}
    names: dict[str, str] = {}
    for row in rows:
        if not row["starts_at"]:
            continue
        starts_at = datetime.fromisoformat(row["starts_at"])
        first = datetime.fromisoformat(row["provider_timestamp"])
        last = row["last_provider_timestamp"] and datetime.fromisoformat(row["last_provider_timestamp"])
        if first >= starts_at or row["market_type"] not in MARKETS:
            continue
        seen = last if last and last < starts_at else first
        key = nflverse.player_key(row["selection_name"])
        # Books can spell one player two ways; show the fuller name.
        names[key] = max(names.get(key, ""), row["selection_name"], key=len)
        cells.setdefault((key, row["market_type"], row["bookmaker_id"]), []).append((seen, row["id"], row))
    newest = max((entry[0] for entries in cells.values() for entry in entries), default=None)
    players: dict[tuple[str, str], dict] = {}
    for (key, market, book), entries in cells.items():
        entries.sort(key=lambda entry: entry[:2], reverse=True)
        seen, _, latest = entries[0]

        def price(side: str) -> int | None:
            return next((row["american_odds"] for _, _, row in entries
                         if row["side"] == side and row["line"] == latest["line"]), None)

        cell = players.setdefault((key, market), {"player": names[key], "books": {}})
        cell["books"][book] = {
            "line": float(latest["line"]), "over": price("over"), "under": price("under"),
            "seenAt": seen.isoformat(), "posted": seen >= newest - SWEEP_SPAN,
        }
    return players, newest


def _primary_book(books: dict) -> str:
    """DraftKings first, but never a pulled line while the other book still has one."""
    return min(books, key=lambda book: (not books[book]["posted"], BOOKS.index(book)))


def _recent_games(season: nflverse.Season, entries: list, team: str, before: str) -> list[tuple]:
    """The team's last games, each with this player's own game from that week.

    Week, not game, so a player who changed teams keeps earlier results.
    """
    own = {entry.game.week: entry for entry in entries}
    games = [game for game in season.team_games.get(team, []) if game.game_date < before]
    return [(own[game.week].game if game.week in own else game, own.get(game.week))
            for game in games[-HISTORY_GAMES:]]


def _history(recent: list[tuple], team: str, market: str, closes: dict, key: str) -> list[dict]:
    history = []
    for game, entry in recent:
        side = entry.team if entry else team
        close = closes.get((game.game_date, game.matchup_key, key, market))
        history.append({
            "week": game.week, "round": game.round, "date": game.game_date,
            "opponent": game.opponent(side), "home": game.home == side,
            "result": entry.results[market] if entry else None,
            "close": float(close["close_line"]) if close else None,
            # How long before kickoff the close was last seen.
            "closeAgeMinutes": round((
                datetime.fromisoformat(close["starts_at"]) - datetime.fromisoformat(close["close_seen_at"])
            ).total_seconds() / 60) if close else None,
        })
    return history


async def _build_detail(matchup: dict) -> dict:
    away, home = matchup["away"]["abbreviation"], matchup["home"]["abbreviation"]
    game_date, matchup_key = matchup["date"], f"{away}@{home}"
    lines, newest = current_lines(await asyncio.to_thread(fetch_current_rows, game_date, matchup_key))

    try:
        season = await nflverse.load_season(nflverse.season_for(date.fromisoformat(game_date)))
    except nflverse.NflverseError as exc:
        logger.warning("NFL props page has no history for %s: %s", matchup_key, exc)
        season = None

    # A player whose latest team isn't in this game is a name we can't trust. Only
    # earlier games count, so playing in this one doesn't change its own page.
    recent: dict[str, tuple[str, str, list[tuple]]] = {}
    for key in sorted({key for key, _ in lines}):
        entries = [entry for entry in season.players.get(key, []) if entry.game.game_date < game_date] if season else []
        if entries and entries[-1].team in (away, home):
            team = entries[-1].team
            recent[key] = (team, entries[-1].position, _recent_games(season, entries, team, game_date))
        elif season:
            logger.warning("No nflverse match for prop player %r in %s", key, matchup_key)
    wanted = {game.game_id: game for _, _, games in recent.values() for game, _ in games}
    closes = {
        (row["game_date"], row["matchup_key"], nflverse.player_key(row["selection_name"]), row["market_type"]): row
        for row in await asyncio.to_thread(fetch_closes, list(wanted.values()))
    }

    rows = []
    for (key, market), cell in sorted(lines.items()):
        team, position, games = recent.get(key, (None, None, []))
        rows.append({
            "player": cell["player"], "position": position, "team": team, "market": market,
            "books": cell["books"], "primaryBook": _primary_book(cell["books"]),
            "allowed": season.allowed_rank(
                market, position, home if team == away else away, before=game_date,
            ) if team else None,
            "games": _history(games, team, market, closes, key),
        })
    return {
        "gameId": str(matchup["gameId"]), "matchupKey": matchup_key, "date": game_date,
        "time": matchup["time"], "gameStatus": matchup["gameStatus"],
        "week": matchup["week"], "weekLabel": matchup["weekLabel"], "seasonType": matchup["seasonType"],
        "away": {"abbreviation": away, "name": nfl.NFL_TEAM_NAMES.get(away, away)},
        "home": {"abbreviation": home, "name": nfl.NFL_TEAM_NAMES.get(home, home)},
        "linesSeenAt": newest.isoformat() if newest else None,
        "historyAvailable": season is not None,
        "rows": rows,
    }


def _require_database() -> None:
    if utils.supabase is None:
        raise HTTPException(status_code=503, detail="NFL props are not configured")


async def _week() -> list[dict]:
    """This week's games. An ESPN failure also comes back empty, but leaves nothing cached."""
    games = await nfl.get_current_week_games()
    if not games and nfl.cache.get("weekly") is None:
        raise HTTPException(status_code=503, detail="NFL schedule is temporarily unavailable")
    return games


@router.get("/games")
async def props_games():
    """This week's games, in kickoff order, and whether each has lines yet."""
    _require_database()

    async def load():
        week = await _week()
        keys = [f"{game['away']['abbreviation']}@{game['home']['abbreviation']}" for game in week]
        posted = await asyncio.gather(*(
            asyncio.to_thread(has_lines, game["date"], key) for game, key in zip(week, keys)
        ))
        return [{
            "gameId": str(game["gameId"]), "matchupKey": key, "date": game["date"], "time": game["time"],
            "week": game["week"], "weekLabel": game["weekLabel"], "seasonType": game["seasonType"],
            "gameStatus": game["gameStatus"], "hasLines": lines,
        } for game, key, lines in zip(week, keys, posted)]

    try:
        return await _games.fetch("week", load)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("NFL props game list failed")
        raise HTTPException(status_code=503, detail="NFL props are temporarily unavailable") from exc


@router.get("/{game_id}")
async def props_for_game(game_id: str):
    _require_database()
    matchup = next((game for game in await _week()
                    if str(game.get("gameId")) == game_id), None)
    if matchup is None:
        raise HTTPException(status_code=404, detail="NFL game not found in the current week")
    try:
        return await _details.fetch(game_id, lambda: _build_detail(matchup))
    except Exception as exc:
        logger.exception("NFL props page failed for %s", game_id)
        raise HTTPException(status_code=503, detail="NFL props are temporarily unavailable") from exc
