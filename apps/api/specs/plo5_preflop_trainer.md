# PLO5 Preflop Trainer — v1 Spec

Part of visualize-ev.gg (`/poker`). Study tool only — never used during live sessions.

## Goal

Learn what a good PLO5 preflop range looks like in **loose, multiway games** (lots of 90/10 and 70/30 players) by drilling against rankings computed from real simulation, not heuristics.

## Non-goals (v1)

- No solver / GTO / CFR. No postflop strategy.
- No PFR modeling — opponents are defined by VPIP only.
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
5. **Correctness tests.**
   - Exactly-2-hole-cards rule (board flush with one suited hole card ≠ flush).
   - Known-equity spot checks vs a published PLO5 equity calculator.
   - Canonicalization round-trip: every raw combo maps to one class; counts sum to C(52,5).

## Scenarios (precompute grid)

| Dimension | Values |
|---|---|
| Players at showdown | 2 (BvB / heads-up / 3-bet pots), 3, 4 |
| Opponent range | random (100%), top 90%, 70%, 50%, 30% |

Opponent ranges are defined as "top X% of hands by the **pass 1** ranking" (equity vs random, 4-way). Pass 2 computes equity vs those ranges. Weighted by combo count.

Lineup blending (e.g. two 90s, one 70, one 30) is approximated in the UI by averaging the relevant columns — not simulated per lineup in v1.

## Dataset schema

One row per canonical hand:

```
hand            string   canonical form
combos          int      raw combos in this class
eq_2w_r100      float    equity, heads-up vs random
eq_3w_r100      float    equity, 3-way vs random
eq_4w_r100      float
eq_2w_r90 … eq_4w_r30    equity vs range widths
nut_2w, nut_3w, nut_4w  float    nut frequency vs random
features        object   suitedness (ds/ss/rainbow), nut_suit (bool), connected_count,
                         top_rank, pair_rank, danglers, has_trips
```

Format: Parquet or gzipped JSON (~134k rows; well under a few MB compressed). Frontend loads a slimmed JSON.

## Ranking formula

`score = w_eq * equity_vs_selected_range + w_nut * nut_freq`

- **100bb:** weight toward equity (e.g. `w_eq 0.7 / w_nut 0.3`).
- **200bb:** weight toward nut frequency (e.g. `w_eq 0.4 / w_nut 0.6`).
- Weights are config, not hard-coded; tune after real use.
- Percentile = cumulative combo-weighted rank of `score`.

## Facing action (milestone 7)

The drill shows prior action and each player's type explicitly, e.g. *"UTG (90/10) limps, CO (50/5) raises pot — you're on the BTN with ___."* The correct answer depends on **both** the action and who took it.

**Player types** (editable presets; VPIP drives range width, PFR is only a label for how wide their *raising* range is):

| Preset | VPIP/PFR | Limp range column | Raise range column |
|---|---|---|---|
| Station | 90/10 | r90 | r50 |
| Loose | 70/30 | r70 | r50 |
| Maniac | 70/50+ | r70 | r70–r90 |
| Tight-passive | 50/5 | r50 | r30 |
| TAG | 30/20 | r30 | r30 |

A raise is graded against the raiser's *raise* column, not their VPIP — a maniac's pot raise is a wide range, a 50/5's is not.

**Scenarios**

| Scenario | Players | Hero options | Grading notes |
|---|---|---|---|
| Open (unopened pot) | by position | fold / limp / raise | existing thresholds |
| Facing limps | 3–4w | fold / overlimp / iso-raise | wide limp columns; nut-heavy hands overlimp in position, high-equity hands iso |
| Facing a raise | 2–3w | fold / call / 3-bet | raiser's raise column; 3-bet zone = top of range vs that column |
| Raise + caller(s) | 3–4w | fold / call / 3-bet | 4w columns; favors calling nut-heavy hands over 3-betting |
| Facing a 3-bet | 2w | fold / call / 4-bet | 2w columns vs the 3-bettor's raise column |
| BvB | 2w | SB: fold / complete / raise; BB: check / raise vs complete, fold / call / 3-bet vs raise | 2w columns, SB out of position penalty |
| Heads-up | 2w | same as BvB by role | 2w columns |

**3-bet guidance vs maniacs:** widen 3-bets for value with hands that hold up heads-up (AA-hands, KK with suited ace, high ds rundowns); fold more of the low rundowns / speculative hands that need multiway pots and cheap flops.

Thresholds per scenario are config, defaulting to: 3-bet = top 25% of the opener's range column; call = next ~30%, lower for out-of-position seats.

## Frontend (`/poker`)

**Rankings browser**
- Controls: table size (2/3/4-way), opponent range width (or lineup picker of VPIPs), stack depth (100/200bb).
- Searchable, sortable table; filter by feature (double-suited, nut suit, rundown, pair).
- "Top X%" slider that shows example hands at the cutoff edge.

**Drill**
- Deal a random canonical hand + position (UTG/MP/CO/BTN/SB/BB).
- User picks Fold / Call / Raise.
- Grade against position thresholds on the current ranking (defaults: raise ≈ top 8% UTG → top 20% BTN; play ≈ top 22% UTG → top 55% BTN; configurable).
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
