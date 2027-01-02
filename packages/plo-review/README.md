# plo-review

Reconstructs PLO5 hand histories from local OBS recordings of ClubWPT Gold sessions. Spec: `apps/api/specs/plo5-video-review-spec.md`.

**Post-session only.** Never run this, or anything else in the pipeline, while the poker client is open.

**Local only.** Recordings, frames, crops and templates are never committed (the repo is public). Templates (logo, close, button, betchip, backs, and `ranks/` with one glyph per rank) live in `~/Poker/plo-review/assets` (override with `PLO_REVIEW_ASSETS`).

```sh
uv run plo-review detect "~/Poker/Sessions/2026-12-04 21-51-36.mp4" --at 40 --out /tmp/detect
uv run --extra ocr plo-review scan "~/Poker/Sessions/2026-12-14 23-49-01.mp4"   # tables, names, stakes over time
uv run plo-review seatmap "~/Poker/Sessions/2026-12-14 23-49-01.mp4" --at 60 --out /tmp/seatmap   # draw seat maps on footage
uv run --extra ocr plo-review calibrate "~/Movies/2026-12-12 17-50-07.mov" --every 20   # measure a seat map from one table size (reads titles to skip non-PLO5 windows)
uv run plo-review cards "~/Poker/Sessions/2026-12-16 21-33-31.mp4" --every 5 --out /tmp/cards   # read board and hero cards
uv run --extra ocr plo-review reads "~/Poker/Sessions/2026-12-14 23-49-01.mp4"   # frame-reads cache -> ~/Poker/plo-review/cache/
uv run plo-review hands "2026-12-14 23-49-01" --all   # hand histories from the cache -> ~/Poker/plo-review/hands/ (seconds, no video)
uv run --extra ocr plo-review queue "2026-12-14 23-49-01"   # dropped reads in flagged hands, with a crop of each -> ~/Poker/plo-review/queue/
uv run plo-review clips "2026-12-14 23-49-01"   # cut the hands worth keeping -> ~/Poker/plo-review/clips/ (needs ffmpeg)
uv run pytest
```
