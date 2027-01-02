# PLO5 Session Video Review Spec

Separate project from the preflop trainer; shares the `plo-engine` crate. Lives under visualize-ev.gg (`/poker/review`) for the UI, with processing run locally.

**Post-session only.** Processing runs on saved recordings after the poker client is closed. Nothing reads the screen during play. Live reading would be RTA and violates ClubWPT Gold's terms.

## Goal

ClubWPT Gold has no PLO5 hand history. Reconstruct hand histories from OBS recordings so sessions can be reviewed hand by hand, with exact all-in equity and a jump-to-video link.

## Non-goals (v1)

- Live or real-time analysis of any kind.
- Opponent tracking database or HUD stats.
- Solver-grade postflop advice (equity and simple flags only).
- Any client other than ClubWPT Gold.
- NL Hold'em (table detection recognizes NL tables and skips them; see Later work).

## Capture setup (OBS)

- **Full session recording in Hybrid MP4** (OBS 30.2+): survives crashes and supports embedded chapter markers. Set the **keyframe interval to 2s** so lossless `ffmpeg -c copy` clip extraction cuts cleanly.
- **Flagging hands:** use OBS's **chapter-marker hotkey** instead of replay-buffer clips. Markers live inside the MP4 itself (read with `ffprobe -show_chapters -of json`), with no separate clips or wall-clock time matching. On multi-table sessions, flag hands active at `marker_ts` or ended within the last ~5 to 10s (to cover hotkey reaction delay), and unflag extras in the UI.
- **One OBS Profile per display, each at that display's native resolution** (Base = Output, no scaling): External 2560×1440, Laptop 3024×1964 (Retina). Both: 15 fps (Integer FPS Value), variable bitrate, H.264, 2s keyframe interval, Hybrid MP4, saved to `~/Poker/Sessions`. OBS resets Output to 80% of Base when Base changes; set it back.
- **One scene with one macOS Screen Capture source** (whole screen, Transform → Fit to screen, no filters). Two capture sources of the same display in one scene record as a nested picture-in-picture (2026-12-12 to 12-16 footage). No Crop/Pad: the pipeline finds the tables (§1), so exact framing doesn't matter.
  - External 2560×1440: a tiled table is 1004×704 (scale 1.0). Verified 2026-12-16.
  - Laptop 3024×1964: tables at canvas 1.25 to 1.34×, title bar 1.85 to 2.0× (the client's default window there is larger). Verified 2026-12-12 and 12-16.
- Before each session: pick the profile for the display being played on, set the source's display, ⌘F.
- Tables don't overlap each other and aren't covered by other windows. Window size may differ between displays; tables are normalized (§1).
- 1 to 4 tables, count changing within a session (tables break, new ones open). Table sizes in v1: PLO5 6-max and 8-max. Non-PLO5 tables are skipped; heads-up is out of scope.
- Hide notifications and overlays that can cover tables.
- Recordings live in `~/Poker/Sessions/`. Never commit footage or crops (the repo is public).

## Pipeline

```
recording.mp4
  → decode all frames (OpenCV VideoCapture, 15 fps)
  → resolution gate (first frame and new tables; reject if too small)
  → find table windows → skip non-PLO5 → normalize inner table canvas
  → per table: ROI mean-difference check → read changed ROIs → frame-reads cache
  → per table: state machine → hand histories (JSON) + video timestamps
  → equity pass (plo-engine CLI via JSON lines)
  → clip extraction (ffmpeg -c copy for flagged/key hands)
  → review UI
```

### 1. Table detection and normalization

No fixed screen layout. Tables are found in the frame, so OBS offsets, crop changes, display and table count don't matter.

- **Find tables:** locate each ClubWPT window by the client logo at the left of its title bar (greyscale template match over window sizes, with a contrast floor), confirmed by flat title-bar grey around it and by the close button at window-width distance; the logo-to-close distance gives the exact size. Re-run over every size at the start, after a table closes and every 30 s; when the screen outside known tables changes, run a cheaper pass over sizes near the known one (at most every 3 s). Otherwise confirm each table with one small logo match per sample.
- **Normalize:** locate and identify the table using its title bar, then crop and scale **only the inner table canvas** (excluding the title bar) to one **canonical canvas** of 1004×667 (the client's default window at 1.0). The client keeps the whole window at 1004:704, so a title bar drawn larger than the canvas scale (laptop) leaves a shorter canvas (1004×650 in canonical units). Inside it the table is drawn at one scale fitted to the canvas height and centred; only the corner UI (menu, BLINDS, HANDS) sticks to the edges. So normalize crops the centred 1004:667 region and scales it uniformly; seats then land within ~2 px of the 1.0 positions on laptop footage. All later steps work in canonical coordinates.
- **Table identity:** read the table name from the title bar (e.g. `PLO54861`) and **debounce** across frames so a single bad OCR read doesn't split an active hand. A persistent new name or closed/reopened window starts a new table history; hands from different tables are never merged. A hand in progress when its table disappears is marked incomplete.
- **Overlapping and maximized windows:** a maximized window takes the same top-left corner as the tile it covers, so position alone can't identify a table (2026-12-14 23-49-01 at 798 s: PLO58442 maximized over PLO59282 was read as PLO59282 for 3 s, then the restored windows were read at the maximized size, or missed, until 828 s). Every sample checks three things per table:
  - The title text's pixels haven't changed since it was read. If they have, the title is re-read at once, and nothing is read from the table until it's confirmed.
  - The close button is where the window's size puts it. If not, something covers it or the window changed size: detection reruns (0.09 s, backing off from 0.5 to 8 s), and nothing is read until it's back. A table sized by its neighbour's close button (its own covered, as by the lobby at 239 s) gets its last good size back once the neighbour's logo shows up inside its title bar.
  - No other detected window's logo or close button lies inside it, and at least two avatars sit at its seats. Otherwise it's covered, and nothing is read.
- **Game type and stakes:** read the game type (e.g. `Ring Game (PLO5)`) and **stakes** from the title bar, not from static config. Skip non-PLO5 tables (such as NL Hold'em) in v1.
- **Resolution gate:** on the first frame (and whenever a new table appears), check the table's size before normalization. Below the minimum, reject the recording (or that table) with a clear message instead of parsing. Cards don't set the minimum: the Milestone 4 check read them correctly down to 0.4× (see §3), well below where titles already garble (0.43×). Chip amounts degrade first, so they set it: **`GATE_MIN_SCALE` = 0.7** (Milestone 5, 1.0× frames shrunk: every amount read down to 0.8×, 2% unread at 0.7×, 19% at 0.65×, most below; no amount misread down to 0.55×). Names misread single characters from 0.8× (see §3), so names are matched loosely rather than gated. Sessions before 2026-12-04 evening (1108×720 full-desktop downscales, tables ~0.43×) fail it and are useful only for detection, seat-map and card development.
- Captured-out pixels can't be recovered: a table clipped by the frame edge is read only where visible, and a clipped title bar loses identity.

### 2. Seat maps

- ROIs are fixed in canonical coordinates, one seat map per PLO5 table size in v1: `plo_review/seatmaps/6max.json`, `8max.json`. A map stores only anchors per seat: avatar centre, plate side (left/right of the avatar), bet-chip and dealer-button positions. Name, stack, action label, card backs and shown cards are derived from the avatar with offsets that hold for every seat on both sizes; the bet amount is drawn on the plate's side of the chip. Board, pot and hero cards are the same on both sizes. Seats are numbered clockwise from the bottom seat (the hero's when seated).
- Seat count detection: an **empty seat shows nothing** (no plate, no "Sit here"), so a map is chosen by where the avatars are: count avatar circles at each map's seats, ignoring the top and bottom seats (same place on both sizes), and keep the map with the most. Circles at no map's seat (chips, pot, animations) are ignored. Resolved 115/115 canvases (6- and 8-max, 1.0×, laptop, with empty seats); a frame with only the top and bottom seats occupied, or no avatars (table loading), is unsure, so the map is stored once per table name from the frames that do resolve.
- ROIs:
  - hero hole cards (5 slots; calibrate rank-box width using a `10` card so two-character ranks don't clip or bleed into adjacent fanned cards)
  - board (5 slots)
  - pot (plus side pot regions if displayed separately)
  - per seat: stack, bet amount, action label (`FOLD` / `CHECK` / `BET` / `CALL` / `RAISE` / `ALL-IN`), dealer button position, seat occupied, **card backs** (in-hand indicator, to tell a check from a fold), **player name** (read only when idle, not when an action label covers it), and shown cards at showdown.
- Built with `plo-review calibrate` (clusters avatars, buttons, bet chips and card-back fans over many frames of one table size and prints a draft map; anchors recur within ~1 px) and checked with `plo-review seatmap`, which draws the map on footage. Templates (button, bet chip, card backs) live with the other client crops outside the repo.

### 3. Recognition and frame-reads cache

Read order: deterministic methods first, review queue for whatever is still uncertain.

- **Change detection** (`reads.py`, 2026-12-18): every 15 fps frame, per region.
  - A mean-difference check alone fails: OBS keyframes (every 2 s) shift a static region's mean by up to ~2.4 grey levels, and the first cut re-read every region every 2 s.
  - A region **changes** when ≥ 3 pixels move by > 40 grey levels. Keyframe noise never does; a glyph or card changing moves hundreds of pixels. A shift of > 8 in the region's mean colour also counts (codec noise stays ≤ 5): the "YOU WIN" wash turned a dimmed 9h blue, read as 9d, and faded without any pixel moving 40 grey levels, so the wrong suit was never re-read.
  - It's **still** when, in addition, its mean difference stays ≤ 1.0, so a fade's small steps don't count as still.
  - After a change it's read once it has been still for 2 frames, on 3 consecutive still frames, and the most common reading is kept (**frame voting**). Nothing is read mid-animation.
  - A re-read is triggered by comparing against the picture when the value was last read, so a slow fade counts too. A re-read that gives the same value writes nothing; animations passing over names cause most of those.
- **Cards** (`cards.py`, done 2026-12-18): **13 greyscale rank templates** of the glyph in the card's top-left corner, plus **suit from card background colour**. The deck is 4-colour with full backgrounds: in HSV, spades have saturation < 32, hearts hue 170–180, clubs 60–70, diamonds 100–110. Red straddles the hue wrap, so reds are counted before taking a median.
  - Templates are averages of 143–223 board crops each (1.0× and laptop footage), kept in `<assets>/ranks/`.
  - Each rank box is searched with slack (board ±8/±6 px, hero ±10/±12 px). The glyph sits ~4 px into the box, the 0.896× recording lands 1–3 px off, and folded hero cards drop a few px.
  - Hero cards are fanned and tilted, at +14, +6, 0, −5 and −10° left to right (1° sweeps). Upright templates scored 0.62 on card 0; rotated ones score 0.92–0.96 on every slot. Suit is sampled only from the matched glyph's box, which stays on that card's uncovered strip.
  - TM_CCOEFF_NORMED ignores dimming. Dimmed glyphs have a median brightness (V) of 75–90, lit ones ≥ 150, so `dimmed` is flagged at 120. Hue survives dimming.
  - No card if the best score is < 0.75 (felt, logo, card back, mid-flip), or if the matched patch has < 0.15 of the template's contrast (dimmed cards ≥ 0.23, flat empty slots ≤ 0.01), since normalized correlation scales flat noise up. A match counts only if the glyph's centre is inside its own box's columns (real hero glyphs centre 12–21 px in), so an empty hero slot can't take its neighbour's rank. A read is unsure if the margin over the runner-up rank is < 0.08 or the suit fits no colour. An 8 doesn't count as runner-up to a 10: the "0" of a 10 looks like an 8 (margins down to 0.02), but on 506 real 8s the 10 template scored at least 0.25 lower. Unsure reads don't vote.
  - `vote()` takes the most common card over a stable stretch; agreement ≥ 0.8 is confident. `duplicates()` flags slots repeating a card. Falling back to the runner-up belongs in hand assembly (Milestone 6), where the voted slots of one hand are known; done there 2027-01-01 (§4, one deck per hand).
  - **Accuracy:** 1,480 canvases over 5 recordings, every 6 s.
    - Board: 260 of 260 correct by eye in a sample across all 52 cards, and 0 disagreements over 2,486 same-hand slot pairs in consecutive frames.
    - Hero: 260 of 260 dimmed reads correct by eye, and 1 disagreement over 4,200 slot pairs. That one was the "YOU WIN" animation, whose light wash tinted a K♠ strip blue; voting outvotes it.
    - Scale: real frames shrunk to 0.85–0.4× gave 0 wrong reads, with ≤ 3% unsure or missing. Real 0.43× footage: 14 of 642 reads unsure, none wrong in a visual sample.
  - Showdown cards (`shown_cards`, one box per seat today) are smaller than board and hero cards. With Milestone 6, place per-card slots from showdown frames (or search inside the box), and check the glyph scale against the board templates: they likely need their own scaled templates.
  - `plo-review cards` prints reads per table and, with `--out`, draws them on the canvas.
- **Numbers (stacks, bets, pot)** (`numbers.py`, 2026-12-18): **Apple Vision on a located number, read twice.** Digit templates were tried first and dropped. At ~11 px tall, neighbouring digits touch and averaged templates blur, and the decoder was confidently wrong ("4.64" read as "4.44", "0.60" as "0.40").
  - Every amount sits beside a teal chip icon (hue 83–86; its ring is dilated into one blob). No chip means no amount: nothing shown, or a popup covering it.
  - The number is the run of digit-tall glyphs and the decimal point reading away from the chip. It stops at the small caps of "CHIPS" (7 px tall, 3 px after the digits).
  - Pot and stacks keep their label ("POT:", "CHIPS"), with only the chip painted over and the gap it leaves closed up (with the gap left in, Vision read "POT: 0" as "POT:"). Vision misreads a lone digit with no context: a "6" as "9", since a 6 and a 9 are each other rotated 180°. Bets are cropped to the number alone.
  - The image goes to Vision **twice, side by side**. A read is confident only if both copies give the same amount, and an amount is digits with an optional two-decimal fraction (whole amounts drop the decimals: "4 CHIPS", "POT: 3"). Look-alikes are mapped (`,`→`.`, `O`→`0`); Vision also drops the I of CHIPS ("CHPS").
  - A dimmed plate (sitting out; chip and text ~0.6× as bright) is retried brightened 1.8× and flagged `dimmed`.
  - ~25 ms per region.
  - **Accuracy:** 433 canvases over 4 recordings. The confident reads agreed with a separate whole-region Vision read on all 598 where both read; the only differences were the wide read dropping a lone "0" (ours read it) and unsure cases (chips sliding over a bet, a "YOU WIN" overlay). 120 of 120 random confident reads were correct by eye.
- **Player names, table names and stakes:** Apple Vision via `ocrmac` (on-device, free), only on changed regions.
  - The client truncates long names with ".." ("Letdagamesbe.."), so the truncated form is the identity. The plate's edge can come back as a stray `/`, `|` or `:`, which is stripped.
  - Vision misreads single characters in names even at full size ("Chucklzzz" against "Chuckizzz"; e/a and j/i from 0.8×). Milestone 6 takes a seat's most common read while a player sits, and treats names one character apart as the same player.
- **Action labels** (`text.py`): Vision, snapped to the labels seen on footage: CALL, CHECK, RAISE, BET, FOLD, SB, BB, STRADDLE, POST, SITTING OUT, ALL-IN ("B8" → BB). Any other text is stored as `?TEXT` rather than "none", so an unknown label is visible; showdown hand labels and popups crossing the box give a few (6 in ~7,000 boxes). **Button and card backs:** template matching (`button.png` ≥ 0.8, `backs.png` ≥ 0.35), with the matched patch at ≥ 0.25 of the template's contrast. Over 14,410 seat views, settled card backs score 0.37–1.0 and seats without them under 0.3. The first threshold, 0.6, reported ~170 of those fans as folded.
- **Confidence:** every read carries a score. Below threshold, the hand is flagged `low_confidence` and the crop goes to the review queue.
- **Review queue:** a folder of crops, each with context and the pipeline's top guesses. Cleared in a Claude Code session (counts against subscription usage, no API credit) or optionally with a Claude Haiku API call (a few hundred crops per session costs pennies; Claude never reads full video frames).
- **Frame-reads cache** (`plo-review reads VIDEO`, 2026-12-18): one JSON-lines file per recording in `~/Poker/plo-review/cache/`, outside the repo. Clearing the review queue or iterating on state-machine fixes re-runs from the cache without re-decoding hours of video.
  - The first row describes the recording: `{"event": "meta", "video", "fps", "duration", "every", "start", "end"}`.
  - A value first read with agreement < 2/3 is written again when a later re-read of the same value is clean. Two rows in a row with the same value are an upgrade, not a change.
  - One row per settled value change: `{"t", "since", "track", "roi", "value", "agreement", "reads"}`. `since` is when the change started and `t` when the vote finished.
  - A table that can't be read for ≥ 0.5 s gets a `hidden` row, then `visible`. Values stand in between.
  - One window can produce several tracks (moved, maximized, restored). Later stages join them by table name.
  - Regions: `board0-4`, `hero0-4` (card, `~` if dimmed, `none`), `pot`, and per seat `stack`, `bet`, `name`, `action`, `backs` and `button`. `value` is null when every vote was unsure.
  - Table rows mark a track being opened, identified (name, game, blinds, ante), given its seat map (5 agreeing frames) and closed.
  - Lobby, non-PLO5 and below-gate windows are skipped.
  - Speed: a 17-minute recording with up to 4 tables at 1.0× takes about as long as the recording, two-thirds of it in Vision. Run one build at a time: Vision hung once (2026-12-19) when three processes started together.
  - While the "YOU WIN" wash is up, a hero spade or heart can read as a diamond for 2–3 s before it corrects. A null can also follow a good read with no real change (a re-read whose two copies disagree). So the state machine keeps the last good value through a null, and takes hero's cards from before the win animation.
  - Checked on one hand of the 6-max recording: the river bet and call add to the pot, the losing board cards are marked dimmed, and the winner's stack rises by the pot less 0.30 rake. Next hand: the 0.02 antes come off every stack, the blinds post, and the pot shows 6 × 0.02 + 0.05 + 0.10 = 0.27.

### 4. Hand reconstruction (per table state machine)

- **New hand:** the button moves or the pot reads 0 (hero's cards show only as the action nears hero, so they can't mark the start). **Skip hands where hero is sitting out** (opponent tracking is out of scope).
- **Street:** board card count 0 → 3 → 4 → 5.
- **Actions:** `POST_SB`, `POST_BB`, `POST_ANTE`, `STRADDLE`, `FOLD`, `CHECK`, `BET`, `CALL`, `RAISE`, `ALL-IN`. Inferred from stack and bet deltas, card-back presence (check vs fold), and action labels, in seat order from the button (accounting for straddles and dead buttons). Each action records both `amount` (chips added by this action) and `to_amount` (street total).
- **Showdown:** capture any revealed hands (all-in hands may flip face-up before the runout).
- **Hand end:** pot awarded (stack increase, distinguishing auto top-ups) or new hand detected.
- **Chapter-marker flags:** attach OBS chapter markers from `ffprobe` to any hand active at `marker_ts` or ended within the preceding ~5 to 10s.
- Each event keeps its source frame timestamp.
- **HANDS panel and replays (fixed 2026-12-25):** the panel opens over the left third of the canvas, at the same place in both themes, and covers whole seats only: seats 1–2 on 6-max, 1–3 on 8-max. The board, pot, hero's cards and the other seats stay readable. Detection: flat, dark strips just inside the panel's edges (`seatmap.hands_panel`; matched only the real panel in 911 + 204 sampled frames). While the list is open the cache writes `covered` (with the seats) and `uncovered`, and those seats aren't read. A hand replaying from it dims and covers everything, so the table is `hidden` then. The panel was open about 6% of the 2026-12-25 session.
- **Seats under the panel:** their chips are what the pot shows beyond the visible stacks, put in by the first covered seat still to act that the amount fits (a call, a raise or all in). Covered seats that owe more and come first have folded; the rest check or fold by the order of play. Any seated player covered at the deal counts as dealt in, less as many as the first pot shows antes missing. A blind whose seat is covered goes by position. Their starting stack is fixed from their first stack read after the panel closes, or from the next hand's stack if none. All these actions are marked inferred, and the hand is flagged `covered`.
- **Off screen (another window in front):** a hand spanning it is incomplete, as before. Two things are recovered: players facing a bet when the table went away called if that is what makes the next hand's stacks fit the pot (the fewest such calls, marked inferred), and a table back in view as a hand begins shows it already dealt, so what's on it then is where things stand rather than play (2026-12-25 14-11-22 at 636 s and 655.9 s). Late payouts are fitted by the fewest winners, so a top-up isn't taken for one.
- **Hand replayer popup (before the fix above):** opening HANDS covers the table (2026-12-14 23-49-01, PLO58718, 363–380 s). While the popup leaves fewer than two avatars visible the table is `hidden`, but with two or more still showing it isn't caught: covered cards, pot and plates read "none" and others read dimmed, which must not look like a hand ending. Treat board, pot and hero going to "none" together as covered, and mark the hand incomplete if actions were missed.

**How it works (`hands.py`, `plo-review hands`, from the cache alone):**

- **Chips are the main evidence.** Each bet lowers one stack and raises the pot by the same amount. Stacks say who and how much; every pot the client displayed must equal one of the hand's running totals, or the hand is flagged. Labels and card backs supply only checks and folds. CALL, BET and RAISE labels aren't used, which leaves them as an independent check.
- **Timing:** a change is dated by when its value could be read, because a stack that takes an ante and then a raise starts moving seconds before either is read. Board cards are dated by when they start to appear.
- **Starting stacks** are what's left after the antes and blinds, plus those posts. The previous hand's final stack is wrong whenever the client tops up (9.98 refilled to 10.00, less 0.02, shows 9.98 again).
- **Blinds** come from the labels, else the chips in front of each seat. A missing small blind stays missing.
- **Unseen actions:** a player passed over with nothing to call has checked; one still owing chips when the next card comes folded, unless their stack or a later action shows they called. Deduced checks and folds are marked `inferred`.
- **Folds without a label:** an opponent's card backs going, or hero's cards dimming, for good. Neither counts if that seat puts in chips afterwards: at showdown the backs can go before the last call's chips are read.
- **Weak reads:** a value with under two of three votes is ignored.
- **`POST` on three-blind tables:** a new player posts the straddle amount, 0.20 (14 of 15 posts in 2026-12-25 14-11-22). The tool uses the chips shown, else the last blind.
- **Sitting out:** a player sitting out can keep card backs showing. A seat whose backs were up before the hand counts as dealt in only if something else of it changes during the hand.
- **Payouts:** side pots come from each player's total; an uncalled bet goes back first. A payout seen only in the next hand's stacks counts if it fits the unpaid amount.
- **Rebuys:** a busted player can buy back in before the table clears (0 → 4.00 with the pot still on the table, 2026-12-12 17-50-07 at 625 s). If payouts exceed the pot, busted seats are left out until they fit.
- **Labels lead chips:** a stack can take 0.5 s to settle after its action label, so its drop is dated by the label.
- **Rake:** just under 5% rounded down, with apparent caps of 0.30 and 0.60 at 0.05/0.10 and 0.40 at 0.01/0.02; one table (PLO59282) took none. A payout outside 0–5% is flagged.
- **`incomplete`:** the hand overlaps a stretch when the table couldn't be read, or the recording ended first.
- **Walks:** hero's cards may never show. The hand is kept, flagged "hero cards missing".
- **Watched tables:** when hero is only watching, another player has the bottom seat (2026-12-14 23-35-34, the two bottom tables). Hero is the name at the bottom in most hands whose five cards were read; hands with another name there are skipped.

**Checked 2026-12-19 and 2026-12-25:** 121 of 124 complete hands reconcile over four recordings (6-max 43/43 and 15/15, 8-max 16/16, three-blind 8-max 47/50 in 2026-12-25 14-11-22). Those three are flagged, not wrong silently:

- Two hands with hero's first card unread: a 10 whose "0" is covered by a second 10 scores 0.74 against MIN_SCORE 0.75 (135 s and 542 s).
- One hand where the HANDS replayer popup covers three seats while the pot and hero stay readable (1575 s).

Both are fixed in recognition: a card also counts at 0.70 or above when it leads every other rank by 0.15 (the covered 10 leads by 0.20, empty slots by at most 0.09), and the HANDS panel marks the table hidden. Caches rebuilt 2026-12-25: all 119 complete hands reconcile (6-max 42/42 and 15/15, 8-max 16/16, three-blind 46/46), with no label conflicts. Seven hands that had reconciled became incomplete because the panel was open during them. After reading the seats the panel leaves clear (caches rebuilt again 2026-12-25): 6-max 43/43, three-blind 50/50, with every hand that had seats under the panel reconciling; the four hands of 2026-12-25 checked by eye all match. The nested-capture recording 2026-12-12 18-06-26 isn't counted (81/90; copies of the tables inside the frame).
- **Rebuys and late payouts together:** a busted player's rebuy and a split pot's other half seen only in the next hand can arrive in one hand (2026-12-25 at 1018–1027 s). Payouts are reconciled by leaving out busted seats and then filling from the next hand's stacks.
- **Antes count seats:** a player can fold without a label or card backs ever being read. A stack dropping by exactly the ante at the start counts the seat as dealt in.
- **Split pots weren't raked** in all three seen (13.96, 5.08 and 60.82).

**Hands checked by eye** are kept beside the caches as expected results (`expected/<recording>.json`, outside the repo: table, start, actions in order, starting stacks, board, pot, payouts, rake, hero's net). `tests/test_recordings.py` checks the rebuilt hands against them and is skipped where the files aren't present. Opponents' showdown cards for 32 hands of 2026-12-25 14-11-22, read by eye, are in `reviews/2026-12-25-14-11-showdowns.json` (by table, start and seat), the test set for reading showdown cards.

A cache is written beside the old one and swapped in when the run ends, so a run stopped part way leaves the old cache whole.

**Showdown cards (2026-12-31):** a hand shown face up is a smaller fan above the player's plate, in the seat's `shown_cards` box. Each of the five cards is matched with the rank templates scaled and tilted for its slot (`cards.SHOWN_SLOTS`: 0.8 scale and 4°, 0°, −4°, −8° for cards 2–5; the first card leans more and varies, so four fits are tried and the best kept), suit from the card colour as on the board. Winning cards are raised a little, so each slot's search window is tall. The cache holds `seatN.shown` as "As Kd Qc 3h ??" ("??" unread) or "none" below three cards read. A hand's shown cards are pieced together slot by slot from the reads held longest, from the deal to just past the hand's end (cards are turned over as it ends), and go in the output as `showdown` by seat and into the same-card check.
- Measured on the 32 hands with 61 hands shown in 2026-12-25 14-11-22, read by eye: 294 of 305 cards read, none wrong. Unread: dim first cards partly under the rail or plate, a raised winning card past the window, and a promo popup ("You've won… Click now to claim") over three cards. On 1,703 seat checks with no hand shown, nothing read. On 6-max (2026-12-14 23-49-01), 8 random fully read hands checked against the frames: 40 of 40 cards right. After rebuilding the caches, the four main recordings hold 61, 67, 21 and 29 shown hands (2026-12-25 14-11-22, 2026-12-14 23-49-01, 23-35-34, 2026-12-12 17-50-07), no card appears twice in any hand, and reconciliation is unchanged.
- **Held-out check:** 55 hands shown in 2026-12-12 and 2026-12-14 recordings, read by eye at high resolution and not used while building the reader: 274 of 275 cards read, 1 wrong (a dimmed 10s beside a Jd read as a diamond; 2026-12-12 18-06-26 at 315 s). The same fault made three other hands show a card twice. Fixed by taking a shown card's suit only from the columns its glyph spans; after re-reading every cache, 274 of 275 read and none wrong, no card twice in any hand. The set is now in `expected/` as a regression test, though the fixed card no longer tests the reader independently.
- **Reveal:** after a hand, a player can pay to see everyone's cards; they're shown at every seat and recorded as the hand's `showdown` too (2026-12-25 14-11-22 at 564.9 s).
- **Rabbit hunt:** the cards that would have come after everyone else folded are shown faded on the board. Board cards first read after the hand was won go to `rabbit_hunt`, not the board (six hands over three recordings, each 2–4 s after the last fold), also when that last fold was never read and is inferred from the card coming.

**One deck per hand (2027-01-01):** every card slot in a hand (hero's five, the board including rabbit-hunt cards, each shown hand) keeps how long each card was read there. Where a card is in two slots, it stays with the slot that read it for more of its time and the other takes its next-longest read still free, or goes unread; each change is listed in `flags.cards_resolved`. Where they read it for about the same share of their time (within 0.1), nothing says which is wrong, so both stay and the hand is flagged "the same card twice". (Until 2027-01-02 a slot with any other read gave way, so a moment's tint could replace a right card.) A dealt card left unread stays in the board as unread and is flagged. The first version, replayed on the four hands whose dimmed 10s and Ks read as diamonds before the suit fix (2026-12-12 18-06-26): one resolved correctly (the slot had read Ts first), two left flagged (each seat read only the wrong card), one out of reach (the wrong card clashed with nothing). No hand in the current caches needs it.

**Still to do in Milestone 6:** chapter markers (no recording has one yet, so a sample is needed); the labeled 50-hand set.

**This is the hard part.** Chip animations, labels that disappear quickly, and folded players are where errors happen. Strategy: read state from frames where the table is stable (no ROI change for N frames) and reconcile stack math accounting for **rake** (`0 ≤ chips_in - chips_out ≤ rake cap`, recorded per pot as the observed rake; until the rake structure is verified, don't assume "no flop, no drop"), **side pots**, and **uncalled bets returned**.

### 5. Output

Hand history JSON per hand:

```
session_id, table_name, table_size, game_type, start_ts, end_ts, video_file,
clip{file, first_frame_ts}, stakes, ante, straddle, button_seat,
seats[{seat, name, stack_start, stack_end}],
hero{seat, cards}, board[],
actions[{street, seat, type, amount, to_amount, ts}],
showdown[{seat, cards}],
pots[{amount, rake, eligible_seats, winners}],
equity{by_street, hero_ev_net},
result{hero_net},
flags{hotkey_flagged, low_confidence, incomplete}
```

The table shows no hand ID (the bottom-left "HANDS 1.20.2…" is a client build string), so a hand is keyed by `session_id` + `table_name` + `start_ts`. The client's hand replayer does show a Game ID, but only for hands opened in it during the recording.

Manual corrections and hand notes live in a **separate overlay file** (e.g. `session.corrections.json`) that parser re-runs never overwrite.

**Built 2027-01-01** (`plo_review/corrections.py`): `~/Poker/plo-review/corrections/<recording>.json`, `{"hands": {"TABLE@START": {...}}}`, written by the review UI and only read by `plo-review hands`, which applies it before the equity pass. An entry applies to the same table's hand starting nearest its time (within 3 s), since rebuilds can move a start; one that matches nothing is reported and kept. It can replace hero's cards, the board or a seat's shown cards, fix an action's street total (later amounts of that seat on that street, its all-ins, the uncalled bet, the pots and their winners, rake, hero's result and end stacks are re-derived with the code that built the hand; on all 281 hands with nothing fixed that gives back the same figures), fix what a seat was paid, mark the hand `checked` (its problems move to `review.cleared`, so it counts in all-in EV), and hold a `note`. Each hand records what was changed in `review`. An amount's fix is kept by the action's index together with its street, seat, type and the amount read (2027-01-02): answering a queued read can add or remove actions, and a fix whose index now holds another action is listed in `review.skipped` and shown on the hand, never applied to that action. Corrections that leave a hand impossible (a card in two places, a call that doesn't match the bet, a payout that fits no split of the pots) add to its problems.

Optional: export PokerStars-style text for compatibility with other tools.

### 6. Equity pass

Invokes `plo-engine` as a **Rust CLI reading and writing JSON lines** (no PyO3/maturin).

- **`plo-engine` work (Milestone 9):** add partial boards (flop/turn/river), dead cards, known opponent hands, and **exact enumeration on all streets** for known-hand all-ins (up to 8 hands, a full table; the existing `MAX_PLAYERS = 6` stays only on the random-opponent simulator).
- **All-in EV line:** computed **only from hands where remaining opponents' cards are revealed**. Calculate per pot (main pot and each side pot separately), net of rake and uncalled bets, frozen on the street where betting closes for that pot. Record all-in EV vs actual result for the session **all-in EV line** (the thing the site doesn't show).
- **Built 2027-01-01:** `plo-engine`'s `exact` module and `equity` binary (JSON lines: `hands`, `board` of 0/3/4/5 cards, optional `dead` and `pots`; each pot scored over its own hands, ties split exactly; preflop heads-up is 850,668 runouts in about 0.25 s). `plo-review hands` runs the pass after building hands (skip with `--no-equity`), finding the binary at `$PLO_ENGINE` or `packages/plo-engine/target/release/equity`; answers are remembered in `cache/equity.jsonl`. Each hand gets `equity: {by_street, all_in, hero_ev_net}`:
  - `by_street`: each player's share on every street where everyone still in has known cards.
  - `all_in`: a pot is valued when a player in it was all-in before the river; it's frozen on the street of that all-in (the last one, if several players capped it at the same level), so a main pot can freeze on the flop and a side pot on the turn. If someone who had paid into the pot folds on a later street, it freezes on that street instead, since until then they could still have won it. Only when hero is in it and everyone else left in it showed; otherwise `all_in_skipped` says why (partly off screen, doesn't reconcile, cards not shown, a board card unread, winners unknown, board didn't run out). Pots are rebuilt from the bets and must match the hand's pots.
  - **Rake by pot:** the client doesn't show it, and it isn't always taken the same way: all from the main pot at 2026-12-25 14-11-22 190 s, from each pot by size at 2026-12-12 17-50-07 352 s. So each pot's payout is solved from what each player was paid; only pots with the same winners are split by size, and where the payouts fit more than one split every pot pays by size. This reproduces the payouts on all 14 hands with valued pots.
  - The session line (`all-in EV` in the `hands` output) sums `hero_ev_net` over hands whose result is known; a hand with nothing valued counts at its result. On the current caches: 17 all-in pots valued.
- **Unrevealed spots (e.g. hero facing a big bet):** compute hero equity vs a range width (default `r50`, capping ranged opponents at 5 on 8-max) for display in the hand replayer only. Label it explicitly as an **unfiltered preflop range**, and never mix ranged estimates into the all-in EV line.
  - **Built 2027-01-01:** `sim::vs_range_spot` deals the ranged opponents one at a time around every known card (sequential dealing, as the trainer's r50 columns), then completes the board; checked against an exact count over every opponent hand on a river. The `equity` binary takes `"ranged": N` requests with `--ranking PASS1.csv` (ranges cut by its `eq_4w_r100` column, as the trainer's are); `plo-review` finds the CSV at `$PLO_RANKING` or the newest `~/plo5-data/*/pass1.csv`. On each street where hero is still in with known cards and someone's cards weren't shown, `equity.vs_range` holds hero's equity (20,000 deals, standard error about 0.3 points) with known hands fixed and the rest from r50, `unseen` when more than 5 were capped, labeled `"unfiltered preflop range"`. 481 streets over 273 hands on the current caches; first run about 40 s for all six recordings, then answered from `cache/equity.jsonl`.

## Review UI (`/poker/review`) and storage

- Session list → hand list. Filters: flagged, biggest pots won/lost, all-ins, folds facing pot bets, low-confidence parses.
- Hand view: replayer (street by street), equity at each street, jump-to-video button.
- Correction controls: fix a misread card or amount, saved to the separate corrections file and triggering equity recomputation.
- Session chart: actual result vs all-in EV.
- Notes per hand (stored in the separate corrections/notes file).
- **Local video serving:** videos stay local (too large to upload). Serve them through a local HTTP endpoint that supports `Range` requests (`206 Partial Content`) so HTML5 `<video>` seeking works in the browser. Only parsed JSON is optionally synced.
- **Built so far (2027-01-01):** `apps/visualize-ev/app/poker/review/`. Local only: every route is a 404 unless `PLO_REVIEW_DIR` is set (`.env.local`, git-ignored), so the deployed site never has it; `pnpm dev` listens on 127.0.0.1 only, so nothing else on the network can open it, and the routes that save refuse requests from other sites; `PLO_REVIEW_VIDEO_DIRS` (default `~/Poker/Sessions:~/Movies`) says where recordings are. Session list (result beside all-in EV); session page with the recording (`/poker/review/video/<session>` serves it with `Range`/206, 8 MB per open-ended request; `.mov` is labeled MP4 so Chrome plays it), the running result vs all-in EV chart (click a point to open that hand), filters (flagged, all-ins, folds facing ≥90%-pot bets (raises sized as the table does: what they add over calling, against the pot after the call), low confidence, biggest won/lost, by table) and the hand replayer: seats with stacks and known cards, each street's board, actions (each timestamp seeks the video a second before it), pot net of uncalled bets, equity per street (the exact split where known, each valued all-in pot on the street it froze, otherwise hero vs r50 labeled as an unfiltered preflop range), pots, rake and all-in EV. Checked in Chrome on 2026-12-25 14-11-22. Corrections and notes (2027-01-01): an Edit button on each hand saves to the overlay through `/poker/review/corrections/<session>` (atomic write), which reruns `uv run plo-review hands` in `packages/plo-review` (`PLO_REVIEW_PACKAGE` overrides) with `PLO_REVIEW_ASSETS` beside `PLO_REVIEW_DIR`; a save and rebuild takes about 1 s. Only fields changed, or already fixed in the overlay, are saved, so better reads still show through elsewhere. A "Noted or corrected" filter lists them. Clips (2027-01-01, ffmpeg 9.1 from Homebrew): `plo-review clips RECORDING [--all] [--top N] [--video PATH]` cuts flagged, low-confidence, all-in, top-N-pot and noted hands into `~/Poker/plo-review/clips/<recording>/clip-NNN.mp4` plus `index.json`, with `ffmpeg -c copy` (no re-encode; about 3 s a session). Each clip starts on the keyframe at or before its window (2 s before the hand to 4 s after it; keyframes are ~1.9 s apart) and records it as `first_frame_ts`; first frames match the recording exactly at that time. Overlapping windows from different tables are cut as one clip. It never deletes a recording, and says to keep ones with expected results. When the recording isn't found the review page plays the clip holding each hand (`/poker/review/clip/<session>/<file>`, same Range streaming), and says when a hand has no clip. Finding: with 4 tables, the chosen hands cover most of the session, so clips keep 70–85% of the bytes (Dec 14: 871 MB of 1.0 GB; Dec 25: 1.6 of 2.3 GB, the same with `--top 0`); a real saving needs a re-encode at a lower bitrate or per-table crops, not done.
- **Storage and clip extraction:** once a session is parsed and verified, extract short clips for flagged hands, all-ins and biggest pots via `ffmpeg -ss ... -i ... -c copy` (requires `brew install ffmpeg`), recording each clip's actual `first_frame_ts` (from the keyframe `ffmpeg` landed on) for accurate street-level seeking. Delete the multi-GB full session recording afterward.

## Accuracy and testing

- Build a labeled set: ~50 hands transcribed by hand from recordings.
- Targets: cards 99.5%+, stacks/pot 99%+, full action sequence correct on 90%+ of hands, with every failure flagged as low confidence rather than silently wrong.
- Regression test the parser on the labeled set on every change. State-machine changes run from the frame-reads cache; recognition changes invalidate the cache and re-read the video.
- **Keep the full source recordings for the labeled set** (exempt from the delete-after-clipping rule), or recognition changes can't be regression-tested.

## Tech

Python (OpenCV for decoding and matching, numpy, ocrmac), `plo-engine` Rust CLI (JSON lines), `ffmpeg` / `ffprobe` (`brew install ffmpeg`), Next.js review UI. Runs on the M5; a 3-hour four-table session should process in well under real time.

## Milestones

0. ~~Verify OBS recording is acceptable under ClubWPT Gold's terms.~~ Checked 2026-12-11 against the support center's [Prohibited Tools](https://support.clubwptgold.com/portal/en/kb/articles/prohibitedsoftware) and [blocked software](https://support.clubwptgold.com/portal/en/kb/articles/how-to-fix-restrictions-due-to-blocked-software) pages (the full ToS page is JS-rendered and wasn't readable). Local recording isn't mentioned. Prohibited and relevant: screen sharing / remote viewing by a third party (TeamViewer, AnyDesk, Chrome Remote Desktop), HUDs, note-takers, charts/range matrices, and equity or analytical software "while the game client is open" (the second page says "while our platform is active"). So: OBS records locally only, never streams; the pipeline, review UI, `plo-engine` and the `/poker` rankings page are never open while the client is.
1. OBS capture setup (Hybrid MP4, 2s keyframes, chapter-marker hotkey, full-screen scenes) + a short clip on each display while dealt in + verify browser `Range` seeking on Hybrid MP4. External is verified at the old cropped setup; laptop is not.
2. Table detection (skip non-PLO5) + inner-canvas normalization + debounced table identity + stakes/game parsing + resolution gate, tested on old and new recordings (1 to 4 tables, tables opening/closing).
3. ~~PLO5 seat maps (6-max, 8-max) + calibration tool (size rank boxes on a `10` card; include card backs and idle player names).~~ Done 2026-12-17 (§2).
4. ~~Card recognition on normalized tables (13 rank templates + suit color, dimmed handling, deck uniqueness, frame voting): accuracy check, sets the resolution-gate threshold.~~ Done 2026-12-18 (§3). Cards hold to 0.4×, so the gate moves to Milestone 5.
5. ~~Digit template matching (stacks/bets/pot) + `ocrmac` (names/titles/stakes): accuracy check + frame-reads cache.~~ Done 2026-12-18 (§3): amounts by Vision rather than templates; gate set to 0.7.
6. Single-table state machine (rake, side pots, uncalled bets, checks via card backs, chapter-marker flags) → hand histories; labeled 50-hand test set.
7. Review queue for low-confidence reads (cleared answers feed back into the frame-reads cache and re-run the state machine). Built 2027-01-01 (`plo_review/queue.py`): `plo-review queue RECORDING` lists the reads hand building drops (nothing read, or under two-of-three agreement), names aside, that fall inside a flagged hand on the same table, and crops each from the recording at its `since` and `t` side by side (the table is found again in the frame by its title; ~30 s for a session). Answers go in `corrections/<recording>.reads.json`, keyed `TRACK/REGION@T`, not into the cache file, so a re-read can't lose them or be corrupted by them; `plo-review hands` applies them to the rows before building (a value, as if every vote agreed; `null` = can't tell), and reports answers no row matches. The review UI's `/poker/review/<session>/queue` shows the crops grouped by hand, saves an answer and rebuilds (~1 s), and says when a hand reconciles. Sizes: 31 reads in 12 of 14 flagged hands on 2026-12-12 18-06-26, 41 over all sessions. Checked: answering two (a stack of 0.85 after a bet, a stack of 0 at all-in) made both hands reconcile (81 → 83 of 90), one finding a missed 0.48 bet (hero −0.30 → −0.78); the answers were then removed.
8. Multi-table (2, then 4).
9. `plo-engine` additions (partial boards, dead cards, known hands, exact enumeration on all streets, JSON-lines CLI) + equity pass + all-in EV line. Done 2027-01-01 (§6).
10. Review UI with local `Range`-enabled video playback, `ffmpeg -c copy` clip extraction, and separate corrections/notes file. Done 2027-01-01 (PR #52; see Review UI).

## Resolved

- No hand/game ID on the table (see §5).
- Folded hero cards stay visible, dimmed. Showdown hands are shown face-up with hand labels.
- Title bar is **drawn by the client** (its own logo and Windows-style controls), not macOS, at a **fixed size**: resizing a window scales only the table canvas below it (2026-12-12 laptop footage: title bar 1.85×, canvas 1.25× canonical). So each table has two scales: title bar (from the logo and close-button sizes) and canvas (from the window width between the logo and the first close button to its right). At the client's default window size they're equal. The window keeps its 1004:704 aspect, so the canvas gets shorter instead (see §1 Normalize). Format: `Ring Game (PLO5) | 0.01/0.02 CHIPS | PLO55390`; stakes can have three numbers plus an ante, e.g. `0.05/0.10/0.20 (0.05)`.
- The **lobby window** (`ClubWPT Gold | Poker Training`) has the same title-bar chrome; it's told apart by its title not parsing as a table.
- **Antes and pot display:** at `0.05/0.10 (0.02)` 6-max **every player posts the 0.02 ante**, and the **pot shown includes bets still in front of players** (2026-12-14 23-35-34 at 400 s: 6 × 0.02 + 0.05 + 0.10 + 0.10 + 0.10 = POT 0.47).
- **Three blinds:** `0.05/0.10/0.20 (0.05)` is SB / BB / straddle plus an ante from every player. The seat left of the BB posts the 0.20 and is labeled STRADDLE (2026-12-04 21-51-36 at 54 s: 0.05 + 0.10 + 0.20 + a 0.20 call + 6 × 0.05 = POT 0.85).
- **Action labels** sit in their own box under the plate and don't cover the name or stack. A player sitting out has a dimmed plate (chip and text ~0.6× as bright) and the label SITTING OUT.
- Hero sat bottom-center on every table in the Dec 4 footage (fixed preferred seat likely; still confirm).
- Storage: extract short lossless clips for flagged/key hands via `ffmpeg -c copy` (2s OBS keyframes), then delete full recordings.

## Verify on footage

- Auto top-ups: when they render and whether they overlap pot-award animations.
- Run It Twice: whether offered on ClubWPT Gold, and how boards/payouts display.
- Straddles, table/BB antes, and dead buttons.
- Rake structure: **derived from footage**, not configured. Per-pot observed rake (`chips_in - chips_out`) across sessions gives percentage, cap per stake, and whether preflop-only pots are raked. A **time rake** (ClubWPT Gold briefly charged one at 2PLO5) shows up as stack drops between hands, outside any pot; record those as `time_rake` events per seat instead of flagging them as misreads.
- Hero's seat position: fixed preferred seat vs dynamic (bottom-center in all Dec 4 footage).
- All-in reveals: whether cards flip before the runout and whether equity badges overlap cards or stacks.
- Whether opponents' mucked cards ever appear.

## Later work

- Detection gap below the gate: when 1.0× frames were shrunk to exactly 0.5×, `find_tables` missed 67 table instances (about 45%); at 0.45× and 0.4× it found nearly all. Real 0.43× footage detects fine. Look into it only if the gate drops below 0.65.
- NL Hold'em support (NL 6-max and 9-max seat maps, 2-card slot geometry, Hold'em evaluator in `plo-engine`).
- Join tracks across a window move: a window dragged to a new position currently closes its track and opens a new one; link them when the new track reads the same table name within a few seconds.
