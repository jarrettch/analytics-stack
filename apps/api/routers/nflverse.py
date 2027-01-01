"""NFL player results from nflverse's public GitHub release files.

The one place this API reads nflverse; import it rather than fetching the files
again. Nothing is stored: the parsed rows stay in memory and the files are
rechecked every few hours. nflverse rebuilds the weekly stats around 5am ET.

Data: https://github.com/nflverse/nflverse-data, CC BY 4.0. Pages that show it
must credit nflverse.
"""
from __future__ import annotations

import asyncio
import csv
import gzip
import io
import logging
import re
import time
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from .utils import get_http_client

logger = logging.getLogger(__name__)

RELEASES = "https://github.com/nflverse/nflverse-data/releases/download"
STATS_URL = RELEASES + "/stats_player/stats_player_week_{season}.csv.gz"
SCHEDULE_URL = RELEASES + "/schedules/games.csv.gz"
RECHECK_SECONDS = 6 * 3600
# After a failed check, keep serving the last copy this long before trying again.
RETRY_SECONDS = 300

# nflverse's codes where they differ from the ESPN codes used everywhere else here.
TEAM_CODES = {"LA": "LAR", "WAS": "WSH"}
POSITIONS = {"QB": "QB", "RB": "RB", "FB": "RB", "WR": "WR", "TE": "TE"}
# Listed on defense, but books post offensive props for them.
POSITION_OVERRIDES = {"travis hunter": "WR"}
# Prop market -> column in the weekly file.
STAT_COLUMNS = {
    "player_receiving_yards": "receiving_yards",
    "player_receptions": "receptions",
    "player_rushing_yards": "rushing_yards",
    "player_rushing_attempts": "carries",
    "player_passing_yards": "passing_yards",
    "player_passing_attempts": "attempts",
    "player_passing_completions": "completions",
    "player_passing_touchdowns": "passing_tds",
}
# The books' first name where nflverse uses another, both normalized.
NAME_ALIASES = {
    "cameron skattebo": "cam skattebo",
    "cameron ward": "cam ward",
    "chigoziem okonkwo": "chig okonkwo",
    "drew ogletree": "andrew ogletree",
    "joshua palmer": "josh palmer",
    "kenneth gainwell": "kenny gainwell",
    "zonovan knight": "bam knight",
}


class NflverseError(RuntimeError):
    """No copy of the file is available."""


def player_key(name: str) -> str:
    """A name reduced to what the books and nflverse agree on."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z ]", "", plain.replace("-", " ")).split()
    while len(words) > 2 and words[-1] in {"jr", "sr", "ii", "iii", "iv", "v"}:
        words.pop()
    key = " ".join(words)
    return NAME_ALIASES.get(key, key)


def season_for(game_date: date) -> int:
    """January and February games belong to the season that began the year before."""
    return game_date.year if game_date.month >= 3 else game_date.year - 1


def _team(code: str) -> str:
    return TEAM_CODES.get(code, code)


@dataclass(frozen=True)
class Game:
    game_id: str
    game_date: str
    week: int
    round: str  # REG, WC, DIV, CON or SB
    away: str
    home: str

    @property
    def regular_season(self) -> bool:
        return self.round == "REG"

    @property
    def matchup_key(self) -> str:
        return f"{self.away}@{self.home}"

    def opponent(self, team: str) -> str:
        return self.home if team == self.away else self.away


@dataclass(frozen=True)
class PlayerGame:
    game: Game
    name: str
    team: str
    position: str
    results: dict[str, float]


@dataclass
class Season:
    """One season of offensive player results, oldest game first."""

    players: dict[str, list[PlayerGame]] = field(default_factory=dict)
    team_games: dict[str, list[Game]] = field(default_factory=dict)
    # (market, position, defense, game id) -> total allowed in a regular-season game
    allowed: dict[tuple[str, str, str, str], float] = field(default_factory=dict)

    def allowed_rank(self, market: str, position: str, defense: str, before: str) -> dict | None:
        """What a defense allowed to a position per game before a date.

        Rank 1 allowed the most and fewestRank 1 the fewest. Ties share a rank, so
        neither can be worked out from the other. A game where it allowed nothing
        still counts as a game.
        """
        averages = {}
        for team, games in self.team_games.items():
            played = [game.game_id for game in games if game.regular_season and game.game_date < before]
            if played:
                averages[team] = sum(
                    self.allowed.get((market, position, team, game_id), 0.0) for game_id in played
                ) / len(played)
        if defense not in averages:
            return None
        average = averages[defense]
        return {
            "perGame": round(average, 1),
            "rank": 1 + sum(other > average for other in averages.values()),
            "fewestRank": 1 + sum(other < average for other in averages.values()),
            "teams": len(averages),
        }


def _rows(content: bytes) -> csv.DictReader:
    return csv.DictReader(io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(content)), "utf-8"))


def parse_schedule(content: bytes) -> dict[str, Game]:
    return {
        row["game_id"]: Game(
            game_id=row["game_id"], game_date=row["gameday"], week=int(row["week"]),
            round=row["game_type"],
            away=_team(row["away_team"]), home=_team(row["home_team"]),
        )
        for row in _rows(content)
    }


def parse_stats(content: bytes) -> list[dict]:
    """Keep only offensive players and the columns a prop can be checked against."""
    kept = []
    for row in _rows(content):
        name = row["player_display_name"]
        position = POSITION_OVERRIDES.get(player_key(name)) or POSITIONS.get(row["position"])
        if position:
            kept.append({
                "game_id": row["game_id"], "name": name, "team": _team(row["team"]), "position": position,
                "results": {m: float(row[column] or 0) for m, column in STAT_COLUMNS.items()},
            })
    return kept


def build_season(rows: list[dict], schedule: dict[str, Game]) -> Season:
    season = Season()
    games: dict[str, dict[str, Game]] = defaultdict(dict)
    allowed: dict[tuple[str, str, str, str], float] = defaultdict(float)
    for row in rows:
        game = schedule.get(row["game_id"])
        if game is None:
            logger.warning("nflverse stats name an unscheduled game: %s", row["game_id"])
            continue
        team, position, results = row["team"], row["position"], row["results"]
        season.players.setdefault(player_key(row["name"]), []).append(
            PlayerGame(game, row["name"], team, position, results)
        )
        games[game.away][game.game_id] = games[game.home][game.game_id] = game
        if game.regular_season:
            defense = game.opponent(team)
            for market, value in results.items():
                allowed[(market, position, defense, game.game_id)] += value
    for entries in season.players.values():
        entries.sort(key=lambda entry: entry.game.game_date)
    season.team_games = {
        team: sorted(by_id.values(), key=lambda game: game.game_date) for team, by_id in games.items()
    }
    season.allowed = dict(allowed)
    return season


@dataclass
class _File:
    data: object = None
    etag: str | None = None
    check_after: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_files: dict[str, _File] = {}
_seasons: dict[int, tuple[object, object, Season]] = {}


async def _load(url: str, parse: Callable[[bytes], object]):
    """The parsed file, rechecked with its ETag. A failed check serves the last copy."""
    entry = _files.setdefault(url, _File())
    async with entry.lock:
        if entry.data is not None and time.monotonic() < entry.check_after:
            return entry.data
        try:
            response = await get_http_client().get(
                url, headers={"If-None-Match": entry.etag} if entry.etag else {},
                follow_redirects=True, timeout=30.0,
            )
            if response.status_code != 304:
                response.raise_for_status()
                entry.data = await asyncio.to_thread(parse, response.content)
                entry.etag = response.headers.get("ETag")
            entry.check_after = time.monotonic() + RECHECK_SECONDS
        except Exception as exc:
            if entry.data is None:
                raise NflverseError(f"nflverse file unavailable: {url}") from exc
            logger.warning("nflverse recheck failed, serving the last copy of %s: %s", url, exc)
            entry.check_after = time.monotonic() + RETRY_SECONDS
        return entry.data


async def load_season(season: int) -> Season:
    schedule = await _load(SCHEDULE_URL, parse_schedule)
    rows = await _load(STATS_URL.format(season=season), parse_stats)
    built = _seasons.get(season)
    if built is None or built[0] is not schedule or built[1] is not rows:
        built = (schedule, rows, await asyncio.to_thread(build_season, rows, schedule))
        _seasons[season] = built
    return built[2]
