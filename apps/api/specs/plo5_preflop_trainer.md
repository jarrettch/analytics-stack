# PLO5 Preflop Trainer — v1 Spec

Part of visualize-ev.gg (`/poker`). Study tool only — never used during live sessions.

## Goal

Learn what a good PLO5 preflop range looks like in **loose, multiway 6-max games** (lots of 90/10 and 70/30 players) by drilling against rankings computed from real simulation, not heuristics.

**What a grade means.** The simulation measures showdown equity and nut frequency. It does not model bet sizing, fold equity, rake, position-dependent equity realization or postflop play, and the 100bb/200bb toggle only reweights the score (see Ranking formula); it does not simulate stack depth. So the drill grades "does your action match the configured strategy", not "is this action correct". The UI says so ("matches strategy" / "off strategy", never "correct" / "wrong"), and the strategy itself (thresholds, weights, presets) is validated separately against real results.

## Non-goals (v1)

- No solver / GTO / CFR. No postflop strategy.
- No modeling of opponent behavior beyond range width. Opponents are presets that map VPIP and PFR to range columns (see Facing action); there are no frequencies, sizings or tendencies past that.
- No stack depths beyond a 100bb / 200bb toggle. No 1000bb deep play.
- No live table reading of any kind (RTA). No OBS/computer-vision ingestion yet.
- No user accounts — drill stats live in localStorage.

## Architecture

```
packages/plo-engine/          Rust crate: evaluator, canonicalization, Monte Carlo
  └─ bin/precompute           CLI that writes the rankings dataset
~/plo5-data/<version>/        Generated runs and dataset, outside the repo (see Dataset schema → Hosting)
apps/visualize-ev/app/poker/  Next.js pages (Vercel): rankings browser + drill
```

- Precompute runs **locally on the M5** (all cores, Rayon). One-time job; reruns overnight when parameters change.
- Frontend reads the static dataset. No new backend service, no Render CPU usage in v1.
- Phase 2 (not v1): compile `plo-engine` to WASM (`wasm-pack`) for a live hand-vs-lineup calculator in the browser. PyO3/maturin into FastAPI only if a server-side need appears.

## Engine (`packages/plo-engine`)

1. **Evaluator.** Fast 5-card hand evaluator (lookup-table based, e.g. a Cactus Kev / two-plus-two-style approach). PLO5 showdown = best of C(5,2)×C(5,3) = 100 combos per player; must use exactly 2 hole + 3 board.
2. **Canonicalization.** Collapse the ~2.6M raw combos to suit-isomorphic classes (~134k). Deterministic canonical string per class, e.g. `AsAhKsQhJd` → normalized form. Store combo count per class (for range percentiles).
3. **Monte Carlo.** For each canonical hand, deal random opponents + random 5-card board; record win / tie share.
   - Default 20k trials per hand per scenario; configurable. Report standard error.
   - Seedable RNG for reproducibility.
4. **Nut tracking.** Per trial, record whether hero's final hand is the absolute nuts on that board. Output `nut_freq`.
   - **Definition:** board-relative. Hero has the nuts when no two cards outside the board would make a better hand with that board, ignoring which cards hero or the opponents hold. Ties count as nuts (two players holding the nut straight both have it).
   - The nuts *test* depends only on hero's hand and the board, but the *frequency* also depends on which boards get dealt. Restricted opponent ranges remove cards unevenly and skew the boards, so pooling every scenario would tie `nut_freq` to the scenario mix.
   - So `nut_freq` is one number per hand, measured only on boards dealt uniformly from the 47 cards hero doesn't hold. The random-opponent (r100) runs supply these: random opponents remove cards evenly, so their boards are uniform.
   - **Cost (measured, milestone 4):** checking every two-card pair against the board costs ~100× a showdown. Instead, a table holds the nut hand for each of the 2,598,960 boards (5 MB, built in ~0.3 s), and each check is one lookup. On the full run it costs almost nothing: 548 ns per deal against 534 without it, and pass 1 takes 147 s against 143.5 s. (A 2,000-hand sample had suggested +340 ns, but that sample was paying for the one-time table build.) The table is tested against all 1,081 pairs on 3,000 random boards.
5. **Correctness tests.**
   - Exactly-2-hole-cards rule (board flush with one suited hole card ≠ flush).
   - Known-equity spot checks vs a published PLO5 equity calculator.
     - **Done 2026-11-27 (pass 1, against random hands), using PLO Mastermind.** Its headline number is equity (win + split share), the same quantity as `eq_`. Ours are 20k deals per hand, with a standard error of about 0.2–0.35 points. Mastermind rounds to 0.1 and doesn't report its own sampling error.

       | Hand | Players | Ours | Mastermind | Gap |
       |---|---|---|---|---|
       | AsAhJdTsTh | 2 | 66.13% | 66.2% | −0.07 |
       | AsAhJdTsTh | 6 | 31.83% | 31.7% | +0.13 |
       | JsTh9s8h7d | 6 | 21.51% | 21.5% | +0.01 |
       | 9s7h5d3c2s | 6 | 11.41% | 11.8% | −0.39 |

       Every gap is under 2 of our standard errors, and the gaps point both ways. RIO gives heads-up only: it had AsAhJdTsTh at 66.57% (+0.44 vs ours) and AsAhKsQhJd at 63.72% (−0.24 vs our 63.96%). Pass 2 needs its own check against a calculator that accepts ranges.
   - Canonicalization round-trip: every raw combo maps to one class; counts sum to C(52,5).

## Scenarios (precompute grid)

| Dimension | Values |
|---|---|
| Players at showdown | 2 (BvB / heads-up / 3-bet pots), 3, 4, 5, 6 (6-max limped pots often go 5–6 ways) |
| Opponent range | random (100%), top 90%, 70%, 50%, 30%, 20%, 10%, 5% |

Not every cell exists: r20, r10 and r5 cover 2–3 players only. See **Pass-2 scope** below.

The narrow columns (r20, r10, r5) exist for **raising** ranges. A player's raise is graded against a range about as wide as their PFR, not their VPIP (see Facing action).

Opponent ranges are defined as "top X% of hands by the **pass 1** ranking" (equity vs random, 4-way). Classes are added best first until they cover X% of the 2,598,960 raw hands. The class that crosses the line is included, so each range is slightly wider than X% (by less than one class, under 24 combos; the current ranges overshoot by 0–16 combos, recorded in the metadata's `range_combos`). Pass 2 computes equity vs those ranges. Opponent hands are dealt as physical cards from the remaining deck (card removal is real), with each class weighted by its combo count.

**Pass-2 scope (measured, milestone 4).** Dealing several opponents from one range has two methods, and neither works everywhere:

- **Exact:** draw every opponent's hand from the range and throw out the whole deal on any card collision. Every compatible set of hands gets equal weight, as in a real deal. But the surviving share collapses with table size: under 0.1% at 6-way even for r90, because five random hands rarely miss hero and each other.
- **Sequential:** deal opponents one at a time, each redrawing only its own hand until it fits. Always fast, and exact against random hands. But it ignores how later opponents' hands constrain earlier ones, such as two tight ranges competing for the same aces.

Sequential minus exact, measured on 7 hands at 100k deals each. Each entry is the **largest difference observed in this sample**, not a bound over all hands. Our sampling noise is ±0.35 points at 20k. Reproduce with `cargo run --release --example dealing_bias -- pass1.csv`.

| Range | 3-way | 4-way | 5-way |
|---|---|---|---|
| r90 | 0.11 pts | 0.51 | 0.43 |
| r70 | 0.39 | 0.56 | 0.52 |
| r50 | 0.26 | 0.48 | exact too slow |
| r30 | 0.29 | 0.66 | exact too slow |
| r20 | 0.37 | 0.74 | exact too slow |
| r10 | 0.43 | 0.95 | exact too slow |
| r5 | 0.58 | **2.16** | exact too slow |

So v1 computes:

- **r20, r10 and r5, which are raising ranges: exact, at 2–3 players only.** Raised and 3-bet pots rarely go wider, and exact dealing is cheap there. The 4–6-way columns don't exist for these ranges.
- **r90, r70, r50 and r30: sequential, at every size.** In the sample, the largest observed difference is about 0.5–0.7 points where it can be measured. Other hands may differ by more. Beyond the table (6-way for every range, 5-way for r50 and r30), exact dealing can't reach, so the bias there is **unknown**.

**Multiway result that needs explaining (full pass 2, `afd0594`).** The average hero hand's equity, weighted by combos, should fall as opponents tighten. It does at 3–4 players, but not at 5–6:

| Players | r90 | r70 | r50 | r30 |
|---|---|---|---|---|
| 4 | 24.37% | 23.61% | 23.09% | 22.74% |
| 5 | 19.48 | 18.90 | 18.65 | **18.75** |
| 6 | 16.22 | 15.78 | 15.78 | **16.38** |

This isn't proof of an error. Hands are ranked by 4-way equity against random hands, and that order needn't hold against tight ranges that block each other at a full table. Card competition happens under exact dealing too: five opponents can't all hold the same aces. What's specific to sequential dealing is that early opponents get their hands without regard to how many compatible hands remain for later ones, which shifts the weight of whole lineups. Sequential-dealing bias is the suspected cause, but only an exact or independently checked reference for the same spots can confirm it.

So every scenario falls into one of four tiers. `build_dataset` assigns them and records each in the dataset metadata and the web manifest:

| Tier | Scenarios | Use |
|---|---|---|
| Exact | r100 at every size; every range heads-up (with one opponent, redrawing that hand is the same as rejecting the deal); r20, r10 and r5 at 3 (exact dealing) | Supported; error is sampling noise only |
| Approximate | r90 and r70 at 3–5 players; r50 and r30 at 3–4 | Supported, labeled approximate |
| Unvalidated | r90 and r70 at 6 players; r50 at 5–6 | Supported, labeled **unvalidated multiway estimate** |
| Excluded | r30 at 5–6 players | Kept in the research CSV. The web files leave them out, so rankings, lineup blending and drill grading can't use them. Reason: **unvalidated multiway estimates; sequential-dealing bias suspected** |

**The UI must say so.** Approximate and unvalidated scenarios carry a note on the rankings page and in the drill. Their `se_` covers sampling noise only, not the dealing bias, so a hand's error is larger than `se_` says. The rankings page and drill label these cells. Hands whose scores differ by less than the bias shouldn't be graded as clearly different. The seven-hand comparison doesn't certify every hand, even within the approximate tier.

A method that is exact at every size exists: deal the board first, then each opponent sequentially, and weight each deal by how many range hands each opponent could have held. It's deferred; see Open questions.

**Lineup blending** (e.g. a 90, a 70 and a 30 behind you) is approximated in the UI by averaging the relevant columns at the lineup's table size. Equity against a mixed lineup cannot in general be recovered by averaging equity against uniform lineups, so the UI labels blended numbers as approximate. A lineup that includes r20, r10 or r5 can only be blended at 2–3 players, because those columns don't exist wider. A lineup that includes r30 can only be blended at 2–4 players, because its 5–6-way columns are excluded. The Phase 2 WASM calculator simulates the actual lineup and replaces the approximation.

**Shared deals (pass 1 only).** One deal of five opponents and a board serves every table size: k-way equity uses the first k−1 opponents. That is 6 showdown evaluations per deal instead of 2+3+4+5+6 = 20. Each column is still an unbiased estimate with a valid measured SE, but columns for the same hand at different table sizes are correlated. Never combine `se_` values *across* table sizes as if independent; a cross-size difference or blend needs the covariance. (Blending a lineup stays within one table size, so it's unaffected.)

Pass 2 can't share deals this way. A tight range removes cards unevenly, for example extra aces, so a board dealt around five range hands is skewed for the smaller tables. Each table size gets its own deals, so pass-2 columns for one hand are independent of each other.

**Compute budget (measured).** All runs are on the M5 with 10 threads and 20k deals per hand per column.

- **Pass 1** (r100, 2–6 way) took **143.5 s**: 534 ns per deal per thread, about 89 ns per player evaluation. With the nut check, the full run (`afd0594`) took **147.4 s**.
- **Pass 2** (the scope above) was projected at **~135–140 min** from a 300-hand sample (about 1.2 µs per accepted deal). The full run (`afd0594`) took **164 min**, but the laptop was on battery and throttled for part of it; before that it was tracking the projection. 53.5% of attempted deals were accepted, and every hand × range × size cell reached its full 20k. It costs more than pass 1 because every table size needs its own deals.

## Dataset schema

One row per canonical hand:

```
hand            string   canonical form
combos          int      raw combos in this class
eq_2w_r100      float    equity, heads-up vs random
eq_3w_r100      float    equity, 3-way vs random
eq_4w_r100 … eq_6w_r100  float
eq_2w_r90 … eq_6w_r30    equity vs the wide ranges, 2–6 way
eq_2w_r20 … eq_3w_r5     equity vs the raising ranges, 2–3 way only (see Pass-2 scope)
nut_freq        float    board-relative nut frequency (see Engine §4)
suit_pattern    string   cards per suit, largest first: 2111, 221, 311, 32, 41 or 5
double_suited   bool     two suits with 2+ cards each (221, 32)
nut_suit        bool     holds the ace of a suit it holds another card of
connected_count int      most distinct ranks inside one five-rank straight window (A plays high and low), 1–5
top_rank        char     highest rank
pair_rank       char     highest rank held 2+ times, empty if none
has_trips       bool     a rank held 3+ times
danglers        int      cards sharing no suit, no rank and no straight window with another card
```

Five cards in four suits always repeat a suit, so a PLO5 hand is never rainbow. "Single-suited" in the UI means not double-suited.

Plus one metadata record for the whole dataset:

```
dataset_version   string   bumped whenever parameters or engine change
engine_commit     string   git SHA of plo-engine that produced it
seed              int      RNG seed
trials_per_hand   int      default per scenario (per-hand counts live in n_<scenario> when they vary)
range_columns     list     the X% values; range_classes, range_combos and range_cutoffs
                           (pass-1 eq_4w_r100 of the last class in) define them
ranking           object   pass 2 only: the pass-1 CSV's SHA-256 and its metadata, embedded
created_at        string   ISO timestamp, UTC
csv_sha256        string   hash of the CSV this record describes
```

The metadata is written after its CSV. Its `csv_sha256` is how a reader knows the pair belongs together and the run finished. Pass 2 refuses a ranking file unless it lists every class exactly once, with matching hand strings and equities in [0, 1], and unless its pass-1 metadata says it was a full run whose hash matches.

**Standard error is measured, not assumed.** A trial's payout is 0, 1 or a split share (1/2, 1/3, …), not a win/loss, so √(p(1−p)/n) is only an upper bound. (Payouts lie in [0, 1], so their variance is at most p(1−p); at 20k trials that bound is ~0.35 points of equity.) The simulation accumulates payout sum and sum of squares per hand per scenario, and the full dataset stores `se_<scenario>` next to each `eq_<scenario>` column. Pass 2 also stores `n_<scenario>`, the number of deals that landed. It's normally the full 20k. It falls short only when hero's cards leave the range almost nothing to deal, for example hero holding the aces a tight range needs, and the run caps attempts at 200 per wanted deal. Because pass 2 deals each table size separately, the count can differ across sizes. Pass 1 always reaches its full count. The browser files drop the per-hand `se_` and `n_` columns. For each scenario the manifest carries `se_max`, the largest measured SE of any hand, and `se_bound`, √(0.25/n) at the smallest deal count, a conservative bound rather than a measured SE.

**Near-ties.** The page bounds each hand's score SE as `w_eq × se_max + w_nut × √(p(1−p)/n)`, where p is its nut frequency and n the pass-1 deals. The sum of the two parts bounds the SE whatever their correlation. Under each hand's Top % it shows the range the hand could land in if its score moved ±2 of those SEs. A wide range means many hands are within noise of each other. This is sampling noise only: approximate and unvalidated scenarios can be off by more.

**Milestone 4 writes two CSVs, pass 1 and pass 2, each with its metadata.** `build_dataset --pass1 … --pass2 … --out DIR` joins them (milestone 5). It refuses unless both runs' metadata matches its CSV, pass 2 was cut from this pass 1, and the two share engine commit, seed, trial count and dataset version. It writes:

- `dataset.csv` + `dataset.meta.json`: one row per hand, every column above (102 MB; 25 MB gzipped). The metadata lists each scenario's tier, largest SE and smallest `n`, and embeds both runs' metadata.
- `web/`, what the page loads. Equities and nut frequency are stored as u16 in steps of 0.0001 (0.01 points, far under the sampling error).
  - `hands.bin`: 14 bytes per hand (cards, combos, features, nut frequency). 1.9 MB; 0.6 MB gzipped.
  - `eq_<k>w_r<pct>.bin`: one per served scenario, 269 KB each (~0.2 MB gzipped). 29 files; excluded scenarios get none.
  - `manifest.json`, written last: format version, the tier, `se_max`, `se_bound` and SHA-256 of each file. The page checks every file's hash before using it.

A first visit loads `hands.bin` and one equity file: 2.15 MB, or about 0.8 MB if the host compresses `.bin` files. Each other scenario is fetched when first chosen. The page checks every file against the manifest's SHA-256, and refuses a manifest whose `dataset_version` isn't the one the site build names.

**Hosting (decided in milestone 5).**

- The web files go to **Vercel Blob** under `plo5/<dataset_version>/`, uploaded by `packages/plo-engine/scripts/upload_web.sh`. A version is uploaded once and never overwritten; a fix is a new version. The site names the version and the store's URL in `apps/visualize-ev/app/poker/dataset.ts`.
- Blob over committing the files: each version is ~10 MB of binaries that would stay in the public repo's history forever. Blob over R2: the Hobby plan's free allowance (1 GB stored, 10 GB transferred a month) blocks access when exceeded instead of billing, so it can't cost money.
- The research CSV (`dataset.csv` + metadata, 25 MB gzipped) is attached to a GitHub Release for its dataset version.
- Local dev reads copies in `apps/visualize-ev/public/poker/data/`, which git ignores.

## Ranking formula

`score = w_eq * equity_vs_selected_range + w_nut * nut_freq`

- **100bb:** weight toward equity (e.g. `w_eq 0.7 / w_nut 0.3`).
- **200bb:** weight toward nut frequency (e.g. `w_eq 0.4 / w_nut 0.6`).
- Weights are config, not hard-coded; tune after real use. The rankings page starts from these defaults for the chosen stack depth and has a slider for the nut weight (equity weight = 1 − nut weight).
- The stack-depth toggle is a heuristic: deeper stacks reward making the nuts, so nut frequency gets more weight. It does not simulate 200bb play.
- Percentile = cumulative combo-weighted rank of `score`.

## Facing action (milestone 7)

The drill shows prior action and each player's type explicitly, e.g. *"UTG (90/10) limps, CO (50/5) raises pot — you're on the BTN with ___."* The strategy's answer depends on **both** the action and who took it.

**Player types** (editable presets). VPIP sets how wide a player's *limp/call* range is; PFR sets how wide their *raising* range is, and a 3-bet comes from a narrower slice again:

| Preset | VPIP/PFR | Limp/call column | Raise column | 3-bet column |
|---|---|---|---|---|
| Station | 90/10 | r90 | r10 | r5 |
| Loose | 70/30 | r70 | r30 | r10 |
| Maniac | 70/50+ | r70 | r50 | r30 |
| Tight-passive | 50/5 | r50 | r5 | r5 |
| TAG | 30/20 | r30 | r20 | r10 |

A raise is graded against the raiser's *raise* column, not their VPIP. A maniac's pot raise is a wide range; a 50/5's is close to the top 5% of hands and should be respected.

Simplifications, all editable:
- The limp column includes the hands the player would have raised. Their real limp range is VPIP minus PFR, so the column is slightly too strong.
- Raise first in, iso-raise over limpers and 3-bet all use the columns above. Players who iso much wider than they open need a custom preset.
- PFR is an unconditional stat, so mapping it straight to a column is an approximation. Adjust presets from real results.

**Scenarios**

| Scenario | Players | Hero options | Grading notes |
|---|---|---|---|
| Open (unopened pot) | by position | fold / limp / raise | existing thresholds |
| Facing limps | 3–6w | fold / overlimp / iso-raise | wide limp columns; nut-heavy hands overlimp in position, high-equity hands iso |
| Facing a raise | 2–3w | fold / call / 3-bet | raiser's raise column; 3-bet zone = top of range vs that column |
| Raise + caller(s) | 3–6w | fold / call / 3-bet | columns for the expected table size; favors calling nut-heavy hands over 3-betting. **v1:** 4-way spots only deal raisers whose raise column is r30 or wider (Loose, Maniac), and 5–6-way spots only r50 or wider (Maniac), since r30 at 5–6 players is excluded (see Pass-2 scope). r20/r10/r5 have no 4–6-way columns, so tighter raisers (Station, Tight-passive, TAG) appear only in 3-way raise + caller spots. |
| Facing a 3-bet | 2w | fold / call / 4-bet | 2w columns vs the 3-bettor's 3-bet column |
| BvB | 2w | SB: fold / complete / raise; BB: check / raise vs complete, fold / call / 3-bet vs raise | 2w columns, SB out of position penalty |
| Heads-up | 2w | same as BvB by role | 2w columns |

**3-bet guidance vs maniacs:** widen 3-bets for value with hands that hold up heads-up (AA-hands, KK with suited ace, high ds rundowns); fold more of the low rundowns / speculative hands that need multiway pots and cheap flops.

Thresholds per scenario are config, defaulting to: 3-bet = top 25% of the opener's range column; call = next ~30%, lower for out-of-position seats.

## Frontend (`/poker`)

**Rankings browser**
- Controls: table size (2–6-way), opponent range width, stack depth (100/200bb). The **lineup picker** (a mix of VPIPs, blended as in Pass-2 scope and labeled approximate) is deferred to a follow-up: it needs its own design for choosing player types and labeling the blend.
- Searchable table, sortable by score, equity or nut frequency; filter by feature (double-suited, nut suit, rundown, paired/unpaired, no danglers). Search takes any five cards in any suits, or a set of ranks (`AAK`).
- "Top X%" slider that shows example hands at the cutoff edge.

**Drill**
- Deal a random canonical hand + position (UTG/MP/CO/BTN/SB/BB). Hands are drawn in proportion to combo count, so frequencies match real dealing. The review queue can switch to uniform-by-class to drill rare hand types.
- User picks Fold / Call / Raise.
- Grade against position thresholds on the current ranking (defaults: raise ≈ top 8% UTG → top 20% BTN; play ≈ top 22% UTG → top 55% BTN; configurable). Results read "matches strategy" / "off strategy" (see Goal).
- Show the hand's percentile, equity, nut freq, and which features drove it.
- Track accuracy by position and by hand type in localStorage; "missed hands" review queue.

## Milestones

1. Evaluator + exactly-2 rule + tests.
2. Canonicalization + counts test.
3. Monte Carlo vs random (pass 1), timing benchmark on M5.
4. Range-width pass 2 + nut freq; write dataset.
5. Rankings browser page.
6. Drill page (opens) + localStorage stats.
7. Facing-action drill: player-type presets, limps, raises, 3-bets, BvB, heads-up.
8. (Phase 2) WASM build + live lineup calculator.

OBS clip analysis / hand-history reconstruction is a separate later project, not part of this spec.

## Open questions

- Position thresholds: start from the defaults above, then adjust from actual table results.
- ~~Validate pass-1 order against a public PLO5 ranking table.~~ No published PLO5 equity-vs-random table turned up (searched 2026-11-27). The PLO Mastermind spot checks (Engine §5) stand in for it.
- Exact pass-2 dealing at every size (board first, then weighted sequential opponents). It would add the r20/r10/r5 columns at 4–6 way and remove the ≤0.7-point bias from the wide ranges. The estimated cost is 1–3 hours of compute plus a day of work. It's also the way to settle the 5–6-way result in Pass-2 scope, and to bring r30 at 5–6 players back if the bias turns out small. Weighted deals need weight-aware uncertainty: ordinary payout SE doesn't carry over, so each cell must report its effective sample size as well as an SE that accounts for the weights.
- Pass 2 needs a check against an outside calculator that accepts ranges.
- Player-type presets: the raise and 3-bet columns are first guesses from PFR. Check them against how real 90/10 and 50/5 players' raises actually look before trusting facing-raise grades.
- Does the 6-way column pay for itself? 6-way showdowns cost the most to simulate; drop it if 5-way is close enough in practice.
