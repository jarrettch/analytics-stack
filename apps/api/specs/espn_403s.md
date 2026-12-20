# ESPN 403s from Render (December 2026)

Since about 2026-12-08, ESPN's API intermittently answers this API's requests
with `403 Forbidden`. This note records what was measured, which explanations
were ruled out, and what the fix does. Investigated 2026-12-15 to 12-19.

## Symptom

GitHub Actions failures rose from 0–1% of runs in late November to 2% in the
week of 12-07 and 4% in the week of 12-14. Seven of the eight failures since
12-08 trace to ESPN:

| Date | Workflow | Error |
|---|---|---|
| 12-08 (×2), 12-12 | Fetch College Odds | ESPN scoreboard `403 Forbidden` |
| 12-10, 12-15 | Fetch Player Props | `NBA schedule unavailable` |
| 12-14, 12-15 | Fetch Player Props | `NBA prop validation failed`, `schedule_ok: false` |

Render logs show both kinds of NBA failure were ESPN 403s: the props
scoreboard fetch logs `NBA scoreboard fetch failed for <date>: Client error
'403 Forbidden'`. "Validation failed" happens because each prop row resolves
its game against three days of schedule, and one refused day rejects every
row near it (2,061 rows in the 12-14 run). Close-window sweeps lost this way
can't be recollected.

Workflow failures understate the problem. Render logs show 403s on every
ESPN endpoint in use (scoreboards, summaries, standings; NBA, NFL, NCAAF,
NCAAB, WNBA). The site's endpoints mostly hide them by serving cached data.

## What was ruled out

- **Code changes.** Nothing that calls ESPN, and no workflow, changed after
  2026-11-25.
- **The client's headers alone.** From a residential connection, the exact
  failing URLs returned 200 on 30 of 30 requests with httpx's default
  `python-httpx/0.28.1` User-Agent and with a browser one.
- **This API's own request rate.** From Render logs for 2026-12-14 20:00 to
  12-15 04:00 UTC (11,172 lines; 2,102 ESPN requests; 24 got a 403):

  | When (UTC) | This API's ESPN requests/min | 403s |
  |---|---|---|
  | 01:40–02:30 | about 20, steady | 0 |
  | 02:33–02:41 | about 20, steady | 21, mixed with successes in the same minutes |
  | 23:39 (props failure) | 1: a fresh instance's 2nd ESPN request | 1 |
  | 01:07 (props failure) | 1: a fresh instance's 1st ESPN request | 1 |

  A burst began and ended at a flat rate, and two failures were single
  requests on idle instances. The rate didn't trigger them.

- **Cold starts.** Of 78 props runs since 12-08 that collected, 3 of 60 cold
  starts hit an ESPN error against 0 of 18 warm runs. That's too few to mean
  anything, and the 12-10 failure was warm.

## Conclusion

ESPN, most likely its CDN, intermittently refuses requests from Render's
shared Oregon egress, in bursts of minutes, independent of this API's
traffic. Free web services in a region share outbound IPs, and other tenants
plausibly scrape ESPN too. Some requests inside a burst still succeed, which
fits throttling of one shared address at a time. That last part is
inference: the logs don't record which egress IP a request used.

The refusals themselves can't be fixed from here. The fix limits what one
costs.

## Fix

Every ESPN request goes through a retrying transport (`routers/espn_retry.py`):

- **What's retried:** a `GET` to an `espn.com` host that gets 403, 429 or a
  5xx, or that fails to connect.
- **How:** up to two retries, after 2s and 6s, each on a new connection.
- **Where it's wired:** into the shared async client
  (`utils.get_http_client`) and into `espn_feeds._get`. Those two cover every
  ESPN call. Other hosts pass through unchanged.
- **Not retried:** read timeouts. Three 15-second waits would overrun the
  props guard window.

A burst that outlasts the retries still fails the call, as before.

## Also found

- **Render restarts the instance constantly.** The free plan sleeps it after
  15 minutes without requests: 9 instances in the 8 hours above, most living
  about 15 minutes. Most props runs start with a 20–50s wake-up.
- **An instance was stopped mid-sweep.** On 2026-12-16 at 16:38 UTC, uvicorn
  logged `Shutting down` during a props sweep, and the run got a 502. No
  deploy happened then. The cause is unconfirmed; Render's Events tab would
  show it.
- **Two clients make most inbound traffic.** In the window above, two
  addresses made 2,181 of 2,359 requests. One polled every sport's `/today`
  about every 2 minutes, WNBA and MLB included. That drives about 20 ESPN
  requests a minute at peak. It's unrelated to the 403s, but worth
  identifying.

## Update (2026-12-19 second review)

Checking Dec 17-19 Render and GitHub Actions logs surfaced two things beyond
the initial note:

- **ESPN 403s continued and hit NFL too.** On 12-19, NBA intraday props failed
  on a 2026-12-19 scoreboard 403 (20:39Z), and NFL close props fetched all 16
  SharpAPI pages before failing on 403s for 2026-12-18 and 2026-12-20 during
  post-fetch `resolve()` (21:09Z). Also `nfl.py`'s 8-day parallel lookahead
  (`asyncio.gather`) hit 3-6 immediate 403s in the same second alongside 200s
  on Dec 17, 18, and 19 (e.g. 6 of 8 failed at 22:30:36-37Z while 2 succeeded),
  causing `cron_fetch_odds` to fall back to SGO for those dates. That confirms
  mixed 200/403 behavior per connection and validates retrying on a fresh
  connection.
- **Most Dec 18-19 workflow failures were Render edge `429`/`503`s, not ESPN.**
  Seven of ten failed runs on Dec 18-19 failed in `Wake Render` (or the cron
  POST) with HTTP `429` or `503` before any request reached uvicorn, all during
  20:00-23:40 UTC. One additional NBA props failure (12-18 23:39Z) was a
  transient `[Errno 11] Resource temporarily unavailable` writing to Supabase.
- **The heavy `/today` poller is `ScoresStrip`.** Render logs from 12-15
  02:40-02:41Z show one client hitting the exact 7 `ScoresStrip` endpoints in
  the same second (`nhl/today`, `ncaaf/today`, `ncaab/today`, `wnba/today`,
  `mlb/today`, `nba/today`, `nfl/week`), mounted in `RootLayout` across every
  page including `/poker`. Every router checked `if cached:` instead of
  `if cached is not None:`, so empty slates (`[]`) and empty off-season odds
  (`{}`) bypassed the cache on every poll, and `nfl.py` never cached
  `standings`.

Additional fixes included on `fix/espn-retry`:

- **Gzip retry fix and header logging (`espn_retry.py`).** `site.api.espn.com`
  returns `content-encoding: gzip`. Rebuilding `httpx.Response` with the
  decompressed bytes and original headers caused `httpx.DecodingError` on every
  retry; retries now read/close and return the response directly, retry
  `RemoteProtocolError` on stale keep-alive connections, and log CDN headers
  (`server`, `via`, `x-cache`, `retry-after`, `cf-ray`, `x-amz-cf-id`,
  `akamai-grn`) when retrying. Worst-case retry latency is ~53s on three
  connect timeouts, or ~70s across NFL's sequential 8-day lookahead during a
  full 403 burst (well within the 480s sweep timeout).
- **Cache fixes across routers.** Switched empty-capable cache checks to
  `is None` / `is not None`, raised on failed NFL/NHL/MLB scoreboard fetches so
  outages preserve stale data instead of caching `[]`, added
  `Cache.invalidate()`, cached NFL standings, restored `scoreboard` TTL back to
  60s when live games end, and serialized NFL's 8-day collection lookahead so
  it doesn't fire 8 simultaneous ESPN requests.
- **Props schedule prefetch (`nba_player_props.py`, `nfl_player_props.py`).**
  Warm the `(-1, 0, 1)` schedule dates for selected games before calling
  SharpAPI so an ESPN outage fails up front instead of discarding a completed
  sweep.
- **Render keepalive via `pg_cron` (`supabase/migrations/20261219000000_keep_render_warm_with_pg_cron.sql`).**
  Read `api_url` from Vault and ping `/health` every 10 minutes during
  08:00-22:50 ET (restricted to UTC hours `0..3,12..23`, ~485 hours/month vs
  Render's 750 free hours/month cap) plus a daily `cron.job_run_details` 7-day
  prune job. `Wake Render` in `fetch-player-props.yml` also logs response
  headers on failure so any remaining 429/503s show whether Cloudflare or
  Render rejected them.

## Open

- Store `api_url` in Supabase Vault and apply
  `20261219000000_keep_render_warm_with_pg_cron.sql` after merging.
- Inspect the logged 403 CDN headers from Render (and any `Wake Render` failure
  headers) once deployed to see which edge/WAF layer is refusing requests.
- If 403s keep failing sweeps after retries, pass the schedule already fetched
  by `props_schedule_gate.py` on GitHub's runner to the API.
