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
data/plo5/                    Generated dataset (committed or uploaded; see Data)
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
   - **Cost:** checking every two-card pair against the board costs ~100× a showdown, which would blow the compute budget. Work out the nut hand once per board from its texture (flush possible, straight possible, paired), or check only when hero's hand could plausibly be the nuts. Benchmark before milestone 4 relies on it.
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

The narrow columns (r20, r10, r5) exist for **raising** ranges. A player's raise is graded against a range about as wide as their PFR, not their VPIP (see Facing action).

Opponent ranges are defined as "top X% of hands by the **pass 1** ranking" (equity vs random, 4-way). Pass 2 computes equity vs those ranges. Opponent hands are dealt as physical cards from the remaining deck (card removal is real), with each class weighted by its combo count.

**Lineup blending** (e.g. a 90, a 70 and a 30 behind you) is approximated in the UI by averaging the relevant columns at the lineup's table size. Equity against a mixed lineup cannot in general be recovered by averaging equity against uniform lineups, so the UI labels blended numbers as approximate. The Phase 2 WASM calculator simulates the actual lineup and replaces the approximation.

**Shared deals.** One deal of five opponents and a board serves every table size: k-way equity uses the first k−1 opponents. That is 6 showdown evaluations per deal instead of 2+3+4+5+6 = 20. Each column is still an unbiased estimate with a valid measured SE, but columns for the same hand at different table sizes are correlated. Never combine `se_` values *across* table sizes as if independent; a cross-size difference or blend needs the covariance. (Blending a lineup stays within one table size, so it's unaffected.)

**Compute budget (measured, milestone 3).** Pass 1 (r100, all 134,459 classes × 20k deals, 2–6 way) took **143.5 s** on the M5 (10 threads): 534 ns per deal per thread, about 89 ns per player evaluation. The full grid is 8 range columns × 134,459 × 20k ≈ 21.5 billion deals, so roughly **20 minutes of showdown work**. That excludes two costs not yet measured: sampling opponents from a restricted range (pass 2) and the nut check (milestone 4). Benchmark both on a sample before the full run. If either runs long, cut trials for hands far from any decision threshold.

## Dataset schema

One row per canonical hand:

```
hand            string   canonical form
combos          int      raw combos in this class
eq_2w_r100      float    equity, heads-up vs random
eq_3w_r100      float    equity, 3-way vs random
eq_4w_r100 … eq_6w_r100  float
eq_2w_r90 … eq_6w_r5     equity vs range widths
nut_freq        float    board-relative nut frequency (see Engine §4)
features        object   suitedness (ds/ss/rainbow), nut_suit (bool), connected_count,
                         top_rank, pair_rank, danglers, has_trips
```

Plus one metadata record for the whole dataset:

```
dataset_version   string   bumped whenever parameters or engine change
engine_commit     string   git SHA of plo-engine that produced it
seed              int      RNG seed
trials_per_hand   int      default per scenario (per-hand counts live in n_<scenario> when they vary)
range_columns     list     the X% values and the pass-1 cutoffs that define them
created_at        string   ISO timestamp
```

**Standard error is measured, not assumed.** A trial's payout is 0, 1 or a split share (1/2, 1/3, …), not a win/loss, so √(p(1−p)/n) is only an upper bound. (Payouts lie in [0, 1], so their variance is at most p(1−p); at 20k trials that bound is ~0.35 points of equity.) The simulation accumulates payout sum and sum of squares per hand per scenario, and the full dataset stores `se_<scenario>` next to each `eq_<scenario>` column. If trial counts vary, it also stores `n_<range>` per hand and range column; all table sizes share one set of deals, so the count never differs across sizes. The slimmed frontend JSON may drop these columns. If it does, its metadata carries a single value labeled as a *conservative standard-error bound*, √(0.25/n) using the smallest trial count included, not a measured SE. The UI uses SE to flag hands whose scores are within error of each other.

Format: Parquet or gzipped JSON (~134k rows; well under a few MB compressed). Frontend loads a slimmed JSON.

## Ranking formula

`score = w_eq * equity_vs_selected_range + w_nut * nut_freq`

- **100bb:** weight toward equity (e.g. `w_eq 0.7 / w_nut 0.3`).
- **200bb:** weight toward nut frequency (e.g. `w_eq 0.4 / w_nut 0.6`).
- Weights are config, not hard-coded; tune after real use.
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
| Raise + caller(s) | 3–6w | fold / call / 3-bet | columns for the expected table size; favors calling nut-heavy hands over 3-betting |
| Facing a 3-bet | 2w | fold / call / 4-bet | 2w columns vs the 3-bettor's 3-bet column |
| BvB | 2w | SB: fold / complete / raise; BB: check / raise vs complete, fold / call / 3-bet vs raise | 2w columns, SB out of position penalty |
| Heads-up | 2w | same as BvB by role | 2w columns |

**3-bet guidance vs maniacs:** widen 3-bets for value with hands that hold up heads-up (AA-hands, KK with suited ace, high ds rundowns); fold more of the low rundowns / speculative hands that need multiway pots and cheap flops.

Thresholds per scenario are config, defaulting to: 3-bet = top 25% of the opener's range column; call = next ~30%, lower for out-of-position seats.

## Frontend (`/poker`)

**Rankings browser**
- Controls: table size (2–6-way), opponent range width (or lineup picker of VPIPs, labeled approximate), stack depth (100/200bb).
- Searchable, sortable table; filter by feature (double-suited, nut suit, rundown, pair).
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

- Commit the dataset to the repo vs host it (Vercel static / object storage)?
- Position thresholds: start from the defaults above, then adjust from actual table results.
- Validate pass-1 order against a public PLO5 ranking table before trusting pass 2.
- Player-type presets: the raise and 3-bet columns are first guesses from PFR. Check them against how real 90/10 and 50/5 players' raises actually look before trusting facing-raise grades.
- Does the 6-way column pay for itself? 6-way showdowns cost the most to simulate; drop it if 5-way is close enough in practice.
