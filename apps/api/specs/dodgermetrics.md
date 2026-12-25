# Dodgermetrics: Foundation, First Deep Dive, Player Pages

_Created: 2026-12-24_

A stats site for Dodgers fans: Baseball Savant's data, limited to the Dodgers,
with occasional deep dives on individual players as the main attraction.
No betting content; that belongs to Visualize EV.

## Milestone 1: Foundation

- The 40-man roster and season stats come live from the MLB Stats API, replacing
  the committed JSON snapshots and the two Python scripts that wrote them.
- Pages revalidate every 6 hours. If a source fails, the refresh throws and
  Next.js keeps serving the last good page. No cron job or database.
- The stats season is the current year from the regular season's start date,
  otherwise the year before.
- A traded player shows a combined line, with the teams named.
- Every rostered player appears, whatever the listed position.
- The hex ring shows Savant's xwOBA percentile, replacing the hardcoded 85.
  Players below Savant's qualifying threshold get a dashed ring and no number.
  Two-way players use hitting on the ring; their page shows both.
- Percentiles stay on the prior season, labeled with its year, for the first 30
  days of a new one.
- Player photos come from MLB when it serves them. Since Dec 2, 2026 it returns a
  placeholder for everyone, so the hex shows the jersey number instead. Photos
  come back by themselves once MLB restores them.
- Own branding and page titles. Deployed at `dodgermetricsv2.vercel.app`.

**Done when:** all 40 players render with 2026 data, tests and the production
build pass, and the site is live.

## Milestone 2: Royce Lewis deep dive

Comes before the player pages, so the hitter charts get designed around a real
argument and no time goes to pitcher charts Lewis doesn't need.

- One scroll-driven article at `/stories/royce-lewis`: what the Dodgers are
  getting after the Nov 20, 2026 trade from Minnesota.
- Analysis first. Find what the data says, agree on the argument with Jarrett,
  then build.
- Scroll steps only where one chart transforms from step to step. Anything else
  is an ordinary figure with a caption.
- Main visual: Lewis's 2026 batted balls, home and away, redrawn inside Dodger
  Stadium's walls. 163 of the 338 were hit at Target Field, so using only those
  would drop half the sample.
- Use Savant's own home run calls, not a homemade model. Its home run leaderboard
  has a per-ball detail feed (`type=details`) that says, for every park, whether
  the ball would have left. It accounts for ball flight, wall distance, and wall
  height. Join to the pitch data for spray coordinates.
- Starting numbers, from Savant's standard view: Lewis hit 15 home runs in 2026.
  With every batted ball at Dodger Stadium it would be 19 (two doubles, a
  triple, and a flyout added, none lost), against 16 at Target Field. The
  weather-adjusted view says 21 and 15. Name the view used.
- Say what 19 means: all of those balls in one park. About half of a real season
  is on the road.
- Data is a frozen file committed with the story, so the text and charts can't
  drift apart. No pipeline needed.
- A preview card for link sharing, with the key number or chart.
- Readable on a phone and with reduced motion turned on.

**Done when:** Jarrett has approved the argument and the text, and the link
preview works.

## Milestone 3: Player pages

- **Pitch data pipeline.** A daily GitHub Action downloads Savant's pitch-level CSV
  for each rostered player, one at a time, reduces it, and writes one JSON file to
  Vercel Blob. Pages read only that file, never Savant's CSV endpoint. Not
  Supabase, which is short on space. If a run fails, the previous file stays.
- **Visuals section.** One chart at a time with a picker, instead of a long stack.
  The choice is in the URL so it can be linked.
  - Hitters: spray chart with a Dodger Stadium overlay (reused from the Lewis
    story), zone map, swing profile (bat speed, swing length, attack angle).
  - Pitchers: movement plot with pitch mix, zone map, release point with arm angle.
- **Percentile bars** above the visuals, in their own section. Today the percentile
  sits inside the stat section, so early in a season a player who hasn't appeared
  yet has one on the roster grid but none on their page.
- **Metric switcher on the roster grid.** Hitters: xwOBA, bat speed, barrel rate.
  Pitchers: xERA, whiff rate, strikeout rate. These are already in the percentile
  files we load, so this part doesn't depend on the pipeline.
- **Preview cards** for player pages, using the jersey number while photos are out.
- Charts are React components using D3 for scales and shapes. Each takes plain
  data, so stories and player pages share them.
- Small samples state their size, or the chart is left out.

**Done when:** a regular hitter, a starter, a reliever, Ohtani, and a rookie with
few games each have a page that reads correctly.

## Not in this spec

Bullpen and matchup views (target: spring training, scheduled from Feb 19, 2027,
but the lockout that began Dec 2, 2026 could move it),
struggling/breakout flags, daily recaps, a general blog, and video analysis.
