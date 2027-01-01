"""The nflverse loader and the props at a glance endpoints."""
from __future__ import annotations

import asyncio
import csv
import gzip
import io
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from main import app
from routers import nfl, nflverse, utils
from routers import nfl_props_page as page

GAMES = [
    # game_id, gameday, week, type, away, home
    ("2026_01_MIN_CHI", "2026-09-13", 1, "REG", "MIN", "CHI"),
    ("2026_02_LA_MIN", "2026-09-20", 2, "REG", "LA", "MIN"),
    ("2026_02_CHI_WAS", "2026-09-20", 2, "REG", "CHI", "WAS"),
    ("2026_03_CHI_MIN", "2026-09-27", 3, "REG", "CHI", "MIN"),
]
MATCHUP = {
    "gameId": "401", "date": "2026-09-27", "time": "1:00 PM ET", "week": 3, "gameStatus": 1,
    "weekLabel": "WK3", "seasonType": "regular-season",
    "away": {"abbreviation": "CHI"}, "home": {"abbreviation": "MIN"},
}


def packed(rows: list[dict]) -> bytes:
    text = io.StringIO()
    writer = csv.DictWriter(text, rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
    return gzip.compress(text.getvalue().encode())


def schedule_file() -> bytes:
    columns = ("game_id", "gameday", "week", "game_type", "away_team", "home_team")
    return packed([dict(zip(columns, game)) for game in GAMES])


def stat(game_id, name, team, position="WR", **results):
    row = {"game_id": game_id, "player_display_name": name, "team": team, "position": position}
    return row | {column: results.get(column, 0) for column in nflverse.STAT_COLUMNS.values()}


STATS = [
    stat("2026_01_MIN_CHI", "Justin Jefferson", "MIN", receiving_yards=80),
    stat("2026_02_LA_MIN", "Justin Jefferson", "MIN", receiving_yards=60),
    stat("2026_02_LA_MIN", "Aaron Jones Sr.", "MIN", "RB", rushing_yards=-2, carries=3),
    stat("2026_01_MIN_CHI", "Rome Odunze", "CHI", receiving_yards=40),
    stat("2026_02_CHI_WAS", "Rome Odunze", "CHI", receiving_yards=50),
    # Plays for Washington, so can't be matched to a Chicago at Minnesota prop.
    stat("2026_02_CHI_WAS", "Cam Ward", "WAS", "QB", passing_yards=210),
    stat("2026_02_LA_MIN", "Somebody Blocking", "LA", "G"),
    stat("2026_02_CHI_WAS", "Travis Hunter", "WAS", "CB", receiving_yards=30),
]


@pytest.fixture
def season():
    return nflverse.build_season(nflverse.parse_stats(packed(STATS)), nflverse.parse_schedule(schedule_file()))


def test_names_match_across_suffixes_punctuation_accents_and_aliases():
    key = nflverse.player_key
    assert key("Kenneth Walker III") == key("Kenneth Walker")
    assert key("T.J. Hockenson") == key("TJ Hockenson")
    assert key("Amon-Ra St. Brown") == key("Amon Ra St Brown")
    assert key("José Núñez") == key("Jose Nunez")
    assert key("Cameron Ward") == key("Cam Ward")
    assert key("Oronde Gadsden II") == key("Oronde Gadsden")
    assert key("Michael Thomas") != key("Mike Thomas")


def test_season_covers_january_games():
    from datetime import date
    assert nflverse.season_for(date(2027, 1, 2)) == 2026
    assert nflverse.season_for(date(2026, 9, 10)) == 2026


def test_teams_use_espn_codes_and_linemen_are_dropped(season):
    assert [game.matchup_key for game in season.team_games["MIN"]] == ["MIN@CHI", "LAR@MIN"]
    assert "WSH" in season.team_games and "WAS" not in season.team_games
    assert nflverse.player_key("Somebody Blocking") not in season.players
    assert season.players["travis hunter"][0].position == "WR"


def test_allowed_averages_count_every_game_a_defense_played(season):
    yards = "player_receiving_yards"
    assert season.allowed_rank(yards, "WR", "CHI", before="2027-02-01") == {"perGame": 55.0, "rank": 2, "fewestRank": 3, "teams": 4}
    # LAR allowed 60 and ranks first. MIN allowed 40 once and nothing the other time.
    assert season.allowed_rank(yards, "WR", "LAR", before="2027-02-01")["rank"] == 1
    assert season.allowed_rank(yards, "WR", "MIN", before="2027-02-01")["perGame"] == 20.0
    assert season.allowed_rank(yards, "WR", "GB", before="2027-02-01") is None


def test_allowed_averages_stop_before_the_game_being_viewed(season):
    yards = "player_receiving_yards"
    # MIN allowed 40 on the 13th and nothing on the 20th.
    assert season.allowed_rank(yards, "WR", "MIN", before="2026-09-20") == {"perGame": 40.0, "rank": 2, "fewestRank": 1, "teams": 2}
    assert season.allowed_rank(yards, "WR", "MIN", before="2026-09-13") is None


def test_tied_defenses_share_a_rank_from_both_ends(season):
    # No defense has allowed a tight end anything.
    ranks = season.allowed_rank("player_receptions", "TE", "MIN", before="2027-02-01")
    assert (ranks["rank"], ranks["fewestRank"], ranks["teams"]) == (1, 1, 4)


def test_playoff_games_are_history_but_not_part_of_the_allowed_average():
    schedule = nflverse.parse_schedule(schedule_file())
    playoff = nflverse.Game("2026_19_CHI_MIN", "2027-01-10", 19, "WC", "CHI", "MIN")
    rows = nflverse.parse_stats(packed(STATS + [stat("2026_19_CHI_MIN", "Rome Odunze", "CHI", receiving_yards=200)]))
    season = nflverse.build_season(rows, schedule | {playoff.game_id: playoff})
    assert season.players["rome odunze"][-1].game.week == 19
    assert season.allowed_rank("player_receiving_yards", "WR", "MIN", before="2027-02-01")["perGame"] == 20.0


# --- loading -----------------------------------------------------------------

@pytest.fixture
def releases(monkeypatch):
    """A fake GitHub that serves both files with ETags and counts requests."""
    state = SimpleNamespace(status=200, requests=[], clock=1000.0, stats=STATS)

    def handler(request):
        state.requests.append(request)
        if state.status != 200:
            return httpx.Response(state.status)
        body = schedule_file() if "schedules" in str(request.url) else packed(state.stats)
        etag = f'"{len(state.stats)}"'
        if request.headers.get("If-None-Match") == etag:
            return httpx.Response(304)
        return httpx.Response(200, content=body, headers={"ETag": etag})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(nflverse, "get_http_client", lambda: client)
    monkeypatch.setattr(nflverse, "_files", {})
    monkeypatch.setattr(nflverse, "_seasons", {})
    monkeypatch.setattr(nflverse.time, "monotonic", lambda: state.clock)
    return state


def test_files_are_rechecked_with_their_etag_and_reused(releases):
    first = asyncio.run(nflverse.load_season(2026))
    releases.clock += nflverse.RECHECK_SECONDS - 1
    assert asyncio.run(nflverse.load_season(2026)) is first
    assert len(releases.requests) == 2, "one request per file until the recheck is due"
    releases.clock += 2
    assert asyncio.run(nflverse.load_season(2026)) is first, "a 304 keeps the built season"
    assert len(releases.requests) == 4
    releases.clock += nflverse.RECHECK_SECONDS + 1
    releases.stats = STATS + [stat("2026_03_CHI_MIN", "Rome Odunze", "CHI", receiving_yards=9)]
    assert len(asyncio.run(nflverse.load_season(2026)).players["rome odunze"]) == 3


def test_an_outage_serves_the_last_copy_without_asking_every_time(releases):
    first = asyncio.run(nflverse.load_season(2026))
    releases.clock += nflverse.RECHECK_SECONDS + 1
    releases.status = 503
    assert asyncio.run(nflverse.load_season(2026)) is first
    asked = len(releases.requests)
    assert asyncio.run(nflverse.load_season(2026)) is first
    assert len(releases.requests) == asked
    releases.status = 200
    releases.clock += nflverse.RETRY_SECONDS + 1
    asyncio.run(nflverse.load_season(2026))
    assert len(releases.requests) > asked


def test_an_outage_with_nothing_loaded_raises(releases):
    releases.status = 503
    with pytest.raises(nflverse.NflverseError):
        asyncio.run(nflverse.load_season(2026))


# --- endpoints ---------------------------------------------------------------

class Query:
    """The slice of the Supabase query builder these endpoints use."""

    def __init__(self, rows):
        self.rows, self.window = rows, None

    def select(self, _columns):
        return self

    def eq(self, column, value):
        self.rows = [row for row in self.rows if row[column] == value]
        return self

    def in_(self, column, values):
        self.rows = [row for row in self.rows if row[column] in values]
        return self

    def order(self, _column):
        return self

    def limit(self, count):
        self.window = (0, count - 1)
        return self

    def range(self, start, end):
        self.window = (start, end)
        return self

    def execute(self):
        start, end = self.window
        return SimpleNamespace(data=self.rows[start:min(end + 1, start + 1000)])


def price(name="Justin Jefferson", side="over", line=70.5, odds=-110, seen="2026-09-27T14:00:00+00:00", **changes):
    row = {
        "id": 1, "game_date": "2026-09-27", "matchup_key": "CHI@MIN", "bookmaker_id": "draftkings",
        "market_type": "player_receiving_yards", "market_shape": "line", "selection_name": name,
        "side": side, "line": line, "american_odds": odds, "starts_at": "2026-09-27T17:00:00+00:00",
        "provider_timestamp": seen, "last_provider_timestamp": None,
        "is_active": True, "is_stale_pregame_price": False, "is_main_line": True,
    }
    return row | changes


def close(game_date, matchup_key, line, name="Justin Jefferson", seen="T16:40:00+00:00", **changes):
    return {
        "game_date": game_date, "matchup_key": matchup_key, "selection_name": name,
        "market_type": "player_receiving_yards", "bookmaker_id": "draftkings",
        "starts_at": f"{game_date}T17:00:00+00:00", "close_line": line, "close_seen_at": game_date + seen,
    } | changes


@pytest.fixture
def site(monkeypatch, season):
    tables = {
        "nfl_player_prop_odds": [price(), price(side="under", odds=-112)],
        "nfl_player_prop_lines": [
            close("2026-09-13", "MIN@CHI", 75.5),
            close("2026-09-20", "LAR@MIN", 65.5, seen="T11:00:00+00:00"),
            # Same date, other game: the date and matchup must match together.
            close("2026-09-20", "CHI@WSH", 1.5),
        ],
    }
    monkeypatch.setattr(utils, "supabase", SimpleNamespace(table=lambda name: Query(list(tables[name]))))
    monkeypatch.setattr(nfl, "get_current_week_games", AsyncMock(return_value=[MATCHUP]))
    monkeypatch.setattr(nflverse, "load_season", AsyncMock(return_value=season))
    monkeypatch.setattr(page, "_details", utils.UpstreamCache(ttl=60))
    monkeypatch.setattr(page, "_games", utils.UpstreamCache(ttl=300))
    return tables


def get(path="401"):
    return TestClient(app).get(f"/api/nfl/props/{path}")


def test_a_row_joins_the_line_results_closes_and_opponent(site):
    body = get().json()
    [row] = body["rows"]
    assert (row["player"], row["position"], row["team"]) == ("Justin Jefferson", "WR", "MIN")
    assert row["books"]["draftkings"] == {
        "line": 70.5, "over": -110, "under": -112, "seenAt": "2026-09-27T14:00:00+00:00", "posted": True,
    }
    assert row["allowed"] == {"perGame": 55.0, "rank": 2, "fewestRank": 3, "teams": 4}, "Chicago's defense, not Minnesota's"
    assert row["games"] == [
        {"week": 1, "round": "REG", "date": "2026-09-13", "opponent": "CHI", "home": False,
         "result": 80.0, "close": 75.5, "closeAgeMinutes": 20},
        {"week": 2, "round": "REG", "date": "2026-09-20", "opponent": "LAR", "home": True,
         "result": 60.0, "close": 65.5, "closeAgeMinutes": 360},
    ]
    assert body["historyAvailable"] and body["linesSeenAt"] == "2026-09-27T14:00:00+00:00"


def test_a_missed_week_is_blank_and_a_result_without_a_line_is_kept(site):
    site["nfl_player_prop_odds"] = [price("Aaron Jones", market_type="player_rushing_yards", line=45.5)]
    [row] = get().json()["rows"]
    assert [(game["result"], game["close"]) for game in row["games"]] == [(None, None), (-2.0, None)]


def test_the_latest_confirmed_line_wins_and_freezes_at_kickoff(site):
    site["nfl_player_prop_odds"] = [
        # Opened 70.5, went to 72.5, came back. Confirming 70.5 extended its first row.
        price(id=1, last_provider_timestamp="2026-09-27T16:30:00+00:00"),
        price(id=2, line=72.5, seen="2026-09-27T15:00:00+00:00"),
        price(id=3, line=90.5, seen="2026-09-27T17:05:00+00:00"),
    ]
    [row] = get().json()["rows"]
    assert row["books"]["draftkings"]["line"] == 70.5
    assert row["books"]["draftkings"]["under"] is None


def test_a_pulled_draftkings_line_gives_way_to_fanduel(site):
    site["nfl_player_prop_odds"] = [
        price(seen="2026-09-27T12:00:00+00:00"),
        price(id=2, line=71.5, bookmaker_id="fanduel", seen="2026-09-27T16:30:00+00:00"),
    ]
    [row] = get().json()["rows"]
    assert row["primaryBook"] == "fanduel"
    assert not row["books"]["draftkings"]["posted"]


def test_unknown_or_moved_players_keep_their_line_without_history(site):
    site["nfl_player_prop_odds"] = [price("Nobody Known"), price("Cameron Ward", id=2)]
    for row in get().json()["rows"]:
        assert (row["team"], row["position"], row["allowed"], row["games"]) == (None, None, None, [])
        assert row["books"]["draftkings"]["line"] == 70.5


def test_lines_still_show_when_nflverse_has_never_loaded(site, monkeypatch):
    monkeypatch.setattr(nflverse, "load_season", AsyncMock(side_effect=nflverse.NflverseError("down")))
    body = get().json()
    assert body["historyAvailable"] is False
    assert body["rows"][0]["books"]["draftkings"]["line"] == 70.5


def test_playing_in_the_game_does_not_change_its_own_page(site, monkeypatch):
    site["nfl_player_prop_odds"] = [price("New Guy"), price(id=2)]
    before = get().json()
    played = STATS + [stat("2026_03_CHI_MIN", name, "MIN", receiving_yards=99) for name in ("New Guy", "Justin Jefferson")]
    season = nflverse.build_season(nflverse.parse_stats(packed(played)), nflverse.parse_schedule(schedule_file()))
    monkeypatch.setattr(nflverse, "load_season", AsyncMock(return_value=season))
    monkeypatch.setattr(page, "_details", utils.UpstreamCache(ttl=60))
    assert get().json() == before


def test_other_books_and_rows_without_a_kickoff_are_ignored(site):
    site["nfl_player_prop_odds"] += [price(id=3, bookmaker_id="betmgm"), price("No Kickoff", id=4, starts_at=None)]
    [row] = get().json()["rows"]
    assert list(row["books"]) == ["draftkings"]


def test_an_espn_outage_is_a_503_and_is_not_cached(site, monkeypatch):
    monkeypatch.setattr(nfl, "cache", utils.Cache({"weekly": 60}))
    nfl.get_current_week_games.return_value = []
    assert (get().status_code, get("games").status_code) == (503, 503)
    nfl.cache.set("weekly", [])
    assert get("games").json() == [], "no games in the offseason is not an error"


def test_every_page_of_rows_is_read(site):
    site["nfl_player_prop_odds"] = [price(f"Player {n}", id=n) for n in range(2300)]
    assert len(page.fetch_current_rows("2026-09-27", "CHI@MIN")) == 2300


def test_games_list_says_which_have_lines(site):
    other = MATCHUP | {"gameId": "402", "away": {"abbreviation": "GB"}, "home": {"abbreviation": "DET"}}
    nfl.get_current_week_games.return_value = [MATCHUP, other]
    assert [(game["gameId"], game["hasLines"]) for game in get("games").json()] == [("401", True), ("402", False)]


def test_unknown_game_is_404_and_a_database_failure_is_503(site, monkeypatch):
    assert get("999").status_code == 404
    monkeypatch.setattr(page, "fetch_current_rows", lambda *_: 1 / 0)
    assert get().status_code == 503
    monkeypatch.setattr(utils, "supabase", None)
    assert get().status_code == 503
