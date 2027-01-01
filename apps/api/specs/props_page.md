# Props at a Glance

_Created: 2026-12-31_

One page per NFL game that shows every offensive player's current prop line,
how he did against his line in recent games, and what the opposing defense
allows. Most cheat sheets compare past games with today's line. We stored each
week's own line, so we can compare each game with the number the player faced.

Approved mockup: https://claude.ai/artifact/RW4sgvtdvGe6LYzmzC8A98 (KC at LAC,
week 17, private to Jarrett).

## Scope

**In v1:** NFL regular season and playoffs. Receiving yards, receptions, rushing
yards, passing yards, plus carries, pass attempts, completions and passing TDs
from PR #39. A `/props` page and a Props tab on NFL game pages.

**Not in v1:** anytime TD (no over/under line), projections or picks, alternate
lines, a save-image button, NBA. NBA is next and needs player game logs.

## What the user sees

- `/props` opens on the next game that hasn't kicked off and has lines. A game
  picker covers the current week.
- Each team has a block. Each player is one row: name and position, current
  line, a strip for the team's last 10 games, over count, and opponent allowed.
- The default view shows one main stat per player: passing yards for QBs,
  rushing yards for RBs, receiving yards for WRs and TEs. Each stat has a tab.
- A switch compares with each week's line (default) or the current line.
- Sort by line, over rate or softest matchup.
- Opening a row shows results by week with that week's line, and both books'
  prices.
- Green marks a defense in the top 5 most allowed to that position, red the top
  5 fewest. The rank is always written out, so color is never the only signal.
- The page shows when the lines were collected.

## Rules

| Case | Rule |
|---|---|
| Past line | DraftKings close from `nfl_player_prop_lines` |
| Current line | Latest active, non-stale main line per book. DraftKings first, FanDuel if DraftKings has none, and the row names the book |
| After kickoff | Keep showing the last pregame line |
| Strip columns | The team's last 10 games before this one. A player who changed teams shows his own game from that week |
| Over count | Overs out of games with a result and a line. Pushes are left out of both numbers |
| No stats that week | Blank, and not counted. nflverse has no row when a player logged nothing, so this is usually but not always a missed game |
| Result but no line | Gray dot, not counted |
| Opponent allowed | Average per game to all players at that position, regular season only. FB counts as RB. Tied defenses share a rank, counted from whichever end is nearer |
| Bar height | Distance from the line, on one scale per stat, capped at the 90th percentile. A gap marks capped bars |
| Old close | If the close was last seen more than 3 hours before kickoff, the opened row says so. Of closes before December 31, 16% were last seen more than 90 minutes out |

The four markets from PR #39 have results all season but no lines before they
were first collected. Their tabs open on "Current line" until at least half of the
results shown have a stored line. "Each week's line" can still be picked once any do.

## Data

### 1. Saved NFL lines (new table)

Finding every past close in the raw table took 8 seconds, too slow for a page
load. Copy the NBA design: `nfl_player_prop_lines`, filled by
`ops.save_nfl_player_prop_lines(target date)` from a nightly 4am ET pg_cron job
that redoes the last three days, plus a one-time backfill from 2026-09-20. That's 14,777 rows (4 MB) through
2026-12-31.

Copy the NBA closing rule exactly: order by when a price was **last confirmed**
before kickoff, not when it was first seen. A line that moves and comes back
extends its original row, so ordering by first-seen picks the line in between.
The first mockup made this mistake. It changed 109 of 15,542 closes and turned
one Mahomes under into an over.

Two differences from NBA: keep only `market_shape = 'line'`, and there is no
`combo_check`.

### 2. nflverse loader (new, `routers/nflverse.py`)

Any feature needing NFL stats uses this module. Don't add a second loader.

| File | Used for |
|---|---|
| `stats_player/stats_player_week_{season}.csv.gz` (1.1 MB) | Weekly results |
| `schedules/games.csv.gz` (0.5 MB) | ESPN game id, week, home and away |

- Parse with the standard library and keep only the columns we use. This takes
  about 0.1 seconds, so no new dependency and nothing in Supabase.
- Hold it in memory. Recheck every 6 hours with `If-None-Match`. nflverse
  rebuilt the stats file at 5:02 AM ET on December 31.
- If a refresh fails, keep serving the last good copy. If there has never been
  one, return current lines without history and say so.
- Use ESPN's id to match games. nflverse writes `LA` and `WAS` where we write
  `LAR` and `WSH`.
- Credit nflverse (CC BY 4.0) on the page.

### 3. Player names

Props have no player id. Match on a normalized name (lowercase, no punctuation
or suffix) within the two teams playing, plus a short alias list. Six players
need an alias today because the books use a different first name: Skattebo,
Ward, Gainwell, Okonkwo, Knight and Palmer. nflverse lists Travis Hunter as a
CB, so match before filtering by position. Log unmatched names, and still show
the player with his current line and no history.

## Endpoints

- `GET /api/nfl/props/games`: this week's games and whether each has lines.
- `GET /api/nfl/props/{game_id}`: everything for one game, by ESPN id. Cached
  for 60 seconds. It never calls SharpAPI.

Each row holds the player, position, team, market, current line per book,
opponent allowed (average and rank), and up to 10 games with week, opponent,
result, closing line and when that line was last seen. The page computes counts
and bars, so the comparison switch needs no request.

## Build order

1. **Table, nightly job and backfill.** Separate from PR #40, which stops
   repeated FanDuel rows.
2. **Loader and endpoints.** Check: KC at LAC matches the corrected mockup.
3. **`/props` page and game tab.** One shared component in `packages/ui`.

Each step is its own PR.

## Decisions

Answered by Jarrett on 2026-12-31:

- `/props` gets a link in the home page header. The markets page is adding one
  too, so expect a small merge conflict there.
- Lines freeze at kickoff. The page keeps showing the last pregame line, and
  live player progress is left for later.
