# Visual Enhancements Roadmap

_Created: 2027-01-01_

Backlog of visualization and UI upgrades for Visualize EV, grounded in the
feeds already in `apps/api` and free public datasets.

## Shipped

- **Prediction market volume treemap (`/markets`).** PR #44 + PR #47 (color
  anchor fix). Reusable zero-dependency squarified `Treemap` component in
  `packages/ui/src/Treemap.tsx`. Polymarket live by default; Kalshi gated
  behind `ENABLE_KALSHI_MARKETS` due to Kalshi's Data ToS.
- **NFL player props at a glance (`/props`).** PRs #39, #41, #42 and #45. Spec
  and decisions are in `props_page.md`; what's left is item 6.

## Next up

### 1. Programmatic share cards (socials / IG)

Generate exportable black, white, and amber graphic cards directly from live
data already on the site, echoing the Visualize Value aesthetic without manual
illustration work.

- **Formats:**
  - `1080x1350` (4:5 portrait) for Instagram feed posts and carousels.
  - `1080x1920` (9:16) for Instagram Stories / Reels covers.
  - `1200x675` (16:9) for X / Open Graph embeds.
- **Rendering approach:** Next.js `ImageResponse` (`next/og` / Satori) on a
  route like `/api/og/...` for crisp server-rendered PNGs, or an HTML-to-SVG /
  Canvas "Save PNG" button right on each tool page so cards export at exact
  pixel dimensions in one click.
- **High-signal card templates (all backed by existing data):**
  - **Prop hit-rate strip:** Player name, tonight's DK/FD line, 10-game bar
    strip anchored to the line, L10 hit rate, and opponent DvP rank.
  - **Closing line value / line move:** Single stark open-to-close line chart
    for a game or player prop with the implied-probability delta called out.
  - **Vig / hold breakdown:** Minimalist geometric bar comparing a straight
    bet's hold vs a 3-leg or 4-leg SGP hold.
  - **Slate volume snapshot:** Clean dark treemap card of the day's top games
    on `/markets` or biggest 24h probability shifts.
  - **Fight silhouette matchup:** Side-by-side head/body/leg strike profile
    card before a UFC main event.
- **Design rules:** Strict Visualize EV palette (`#000000` background, subtle
  hairline grid, `#E6E6E6` text, `#FF9900` amber accent, emerald/rose only when
  encoding signed direction), monospace tabular figures, small `visualize-ev.gg`
  footer mark, and one sharp visual thesis per card (no cluttered multi-table
  screenshots).
- **Concept cards (long term):** Take Visualize Value's ideas and redo them as
  gambling visuals that don't need live data, an idea from when the domain was
  first bought. Go through the original posts for candidates first. The style is
  widely copied now, so these need their own angle.

### 2. NBA game shot chart (inside `/game/[gameId]`)

Add a monochrome half-court shot chart tab or panel in
`packages/ui/src/GameDetailView.tsx`.

- **Data source:** ESPN's NBA `/summary?event={gameId}` payload, which
  `apps/api/routers/nba.py` already fetches, includes `coordinate.x` and
  `coordinate.y` on shot plays. Avoids `stats.nba.com` / `cdn.nba.com` cloud
  IP 403 blocks on Render.
- **Scope:** Per-game shot chart first (team filter, player filter, made vs
  missed markers, quarter filter).
- **Explicit non-goal for v1:** Season-long smoothed density heatmaps and
  on-off EPM models (Dunks & Threes style), which would require persisting
  full-season shot logs and lineup stints.

### 3. More NFL visuals from `nflverse`

The loader is already live in `apps/api/routers/nflverse.py` (PR #42). It reads
the weekly player stats and schedule, keeps them in memory, and rechecks every 6
hours, which also picks up official stat corrections. There is no scheduled job
or Supabase storage. Extend it rather than fetching the files again.

- **Already in the weekly file:** targets, target share, air yards and share,
  YAC, WOPR, EPA, CPOE and fantasy points. The loader keeps only the eight prop
  stats today. There is no routes-run column.
- **Needs a new file:** play-by-play, for team EPA/play and the replay below.
  It is 17 MB zipped and 84 MB unzipped for 2026, and the Render API has 512 MB
  for every sports page, so measure memory before loading it there.
- **Credit:** every page that shows this data must credit nflverse (CC BY 4.0).

Visuals:

- **nfelo-style receiving and efficiency tables:** Sticky player column,
  tabular mono numbers, subtle inline bars/percentile tinting for targets,
  target share, air yards, air yards share, YAC, WOPR, EPA/target, and Defense
  vs Position ranks.
- **Defense vs position page:** All 32 defenses ranked by what they allow to
  each position. The loader already computes the average and rank for the eight
  prop stats, and `/props` shows them one matchup at a time.
- **Richer NFL game detail (`/game/[gameId]`):** Fill the panels deferred in
  `game_detail_nfl.md` with pregame team EPA/play, pass vs rush efficiency,
  DvP ranks, and post-game box-score EPA and CPOE.
- **Post-game air-yards + YAC replay:** Exact air-yards parabola and YAC
  ground trail on completed games using `yardline_100`, `air_yards`,
  `yards_after_catch`, and `pass_location`. Live air-vs-YAC splits stay out of
  scope because live tracking is paywalled (Next Gen Stats / Sportradar).
- **Weekly fantasy breakout treemap (optional):** Reuse `Treemap.tsx` with
  client-side scoring toggles (Standard, 0.5 PPR, Full PPR, TE Premium,
  4pt/6pt pass TD). Focus on single-week slates colored by points over
  projection or season average rather than a full-season "list of stars."
  - **Filters:** position, and one game or the whole slate.
  - **Live version:** nflverse only updates overnight, so live points would come
    from ESPN's box scores. Those don't list positions, so match players to
    nflverse for that.

### 4. Pre-fight UFC strike silhouettes (on `/ufc`)

Add side-by-side fighter strike-target silhouettes (head / body / leg landed
and absorbed percentages, plus distance / clinch / ground splits) inside each
bout card in `apps/visualize-ev/app/ufc/page.tsx`.

- **Data source:** ESPN's core API, pulled once per card. It has head, body and
  leg strikes landed and attempted at distance, in the clinch and on the ground.
  Checked 2027-01-01: all 54 fighters on the last two cards had these splits, and
  each fighter's `eventlog` links to past fights. Older and non-UFC fights
  often lack them (Yair Rodriguez has them for 20 of 27), so show how many fights
  a profile covers. Absorbed strikes come from the opponent's stats.
- **Fallback:** `ufcstats.com` now sits behind a browser check, so a server can't
  fetch it directly. A pre-scraped dataset such as `Greco1899/scrape_ufc_stats`
  would need matching onto ESPN names with the strict matcher already in
  `apps/api/routers/ufc.py`.
- **Explicit non-goal for v1:** Live round-by-round fight-night strike
  streaming, since UFC has no public API and ESPN's undocumented MMA competitor
  stats are inconsistent on target-zone splits during live prelims.
- **Later, live strike map:** Watch whether ESPN's splits update mid-fight on the
  2027-01-16 card. If they do, the same silhouettes could run live.

### 5. Additional `Treemap` modes (reusing `packages/ui/src/Treemap.tsx`)

Data-native views backed by odds and scores already collected in `apps/api`:

- **Multi-sport line movement map:** Group today's slate by league, size by
  game Over/Under or absolute spread move from open, color by steam direction.
- **Live ATS / O-U cover board:** Group live and final games by league, size by
  total points or equal weight, color by margin vs closing spread (emerald
  covering, rose failing to cover).
- **Prop steam / book disagreement map:** Group tonight's props by game, size
  by DK-vs-FD line gap or open-to-close shift, color by over vs under steam.

### 6. Props at a glance follow-ups

- **NBA version:** The natural next step, since the season runs for months and
  eight NBA prop markets are already collected. Needs player game logs, which
  grading NBA props would also use.
- **Anytime TD:** It has no over/under line, so the bars don't fit. Show scored or
  didn't for each game instead.
- **Alternate lines:** Left out of v1.
- **Live progress:** Each player's running total against the frozen pregame line
  once the game starts. Left out of v1 on purpose.

## Not explored yet

- **Baseball:** No visuals have been discussed beyond the existing pitcher
  strikeout page. Worth a brainstorm before the season starts.

## Known `/markets` follow-ups

- **MLB busy-day event cap:** Polymarket can list ~180 events on a full MLB
  slate when inning-winner sub-events are included; `POLYMARKET_EVENT_FETCH_LIMIT`
  is currently `80`. Revisit or paginate once MLB season starts.
- **Non-prop Polymarket side markets in drill-down:** Inning winners, first-5
  winners, and first-TD sub-events fold into the parent game's overview volume
  but are not yet fetched in `/api/markets/game/polymarket/...` (currently only
  the main game slug and `-player-props` are fetched).

## Reference pages

Pages Jarrett likes or wants to borrow from:

- Treemap: https://stocktreemap.com/
- Props cheat sheets: https://propsmadness.com/nfl/props/cheat-sheet and
  https://propsmadness.com/nba/props/cheat-sheet
- Defense vs position: https://gridironai.com/football/data/nfl/defense-vs-position/te
- Table style: https://www.nfeloapp.com/nfl-receiving-leaders/
- NFL game page: https://www.nfeloapp.com/games/commanders-vs-jaguars-box-score-week-17-2026/
- NBA game and player pages: https://dunksandthrees.com/games/22600484 and
  https://dunksandthrees.com/player/1627759?heatmapStyle=edge
- Ball-flight animation: the live football play view on ESPN and theScore, where
  a catch arcs through the air and the YAC runs along the ground
