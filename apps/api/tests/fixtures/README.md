# Test fixtures

Saved API responses the tests parse. This repo is public, so nothing here is
a raw dump from a paid odds provider whose terms forbid redistributing its data.

| File | Source | Contents |
| --- | --- | --- |
| `sharp_ufc_markets.json` | SharpAPI response shape | Synthetic. Fighter names, event ids and start times match the ESPN card fixture so the matching tests work; every price, line and `event_uuid` is invented. |
| `sgo_mlb_pitcher_k_event.json` | SportsGameOdds response shape | Synthetic. All ids, names and prices are invented. |
| `espn_*.json` | ESPN site API | Saved responses (public scores and schedules). |
| `tennis_pp/` | PrizePicks | Saved responses. |

SharpAPI (sharpapi.io/terms §5.2–5.3) and SportsGameOdds (sportsgameodds.com/terms,
"No Resale or Redistribution") both forbid making stored API data available to
third parties. When adding a fixture from either one, keep its shape and invent
the values.
