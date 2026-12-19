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

## Open

- If 403s keep failing sweeps after retries, the next step is moving ESPN
  calls off Render's shared egress. For example, the props gate already
  fetches the schedule from GitHub's runners successfully, and could pass it
  to the API.
