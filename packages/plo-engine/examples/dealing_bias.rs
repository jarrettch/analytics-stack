//! Measures `Dealing::Sequential` against `Dealing::Exact` where exact is
//! still affordable: the spec's pass-2 error table.
//!
//! ```text
//! cargo run --release --example dealing_bias -- PASS1.csv
//! ```
//!
//! For each range and test hand, runs both dealings at 100k deals per table
//! size and prints the difference in equity (sequential − exact) and how many
//! combined standard errors it is. Exact dealing is capped; a size where it
//! couldn't land 1,000 deals is reported as unmeasurable.

use plo_engine::range::{Range, Ranking};
use plo_engine::sim::{Dealing, RangeRun, Rng, vs_range};
use plo_engine::{Classes, parse_exact};
use rayon::prelude::*;

const HANDS: [&str; 7] = ["AsAhJdTsTh", "AsAhKsQhJd", "KsKhQsJh2d", "JsTh9s8h7d", "8s7h6s5h4d", "9s7h5d3c2s", "AsKhQdJc9s"];
const RANGES: [u32; 7] = [90, 70, 50, 30, 20, 10, 5];
const TRIALS: u32 = 100_000;
const EXACT_ATTEMPT_CAP: u64 = 600_000_000;

/// Largest table worth trying exact dealing at: past this, it can't land
/// enough deals within the cap.
fn largest_measurable(pct: u32) -> usize {
    if pct >= 70 { 5 } else { 4 }
}

fn main() {
    let path = std::env::args().nth(1).expect("usage: dealing_bias PASS1.csv");
    let text = std::fs::read_to_string(&path).expect("read pass-1 CSV");
    let classes = Classes::build();
    let ranking = Ranking::from_csv(&text, "eq_4w_r100", &classes).expect("valid pass-1 CSV");
    let ranges: Vec<Range> = RANGES.iter().map(|&pct| Range::top(&classes, &ranking.order, pct as f64 / 100.0)).collect();

    let jobs: Vec<(usize, &str)> = (0..RANGES.len()).flat_map(|r| HANDS.iter().map(move |&h| (r, h))).collect();
    jobs.par_iter().for_each(|&(r, hand)| {
        let (pct, range) = (RANGES[r], &ranges[r]);
        let hero = parse_exact(hand).unwrap();
        let max_players = largest_measurable(pct);
        let run = |dealing| RangeRun { trials: TRIALS, max_attempts: EXACT_ATTEMPT_CAP, max_players, dealing };
        let exact = vs_range(&hero, range, &run(Dealing::Exact), &mut Rng::new(1)).unwrap();
        let sequential = vs_range(&hero, range, &run(Dealing::Sequential), &mut Rng::new(2)).unwrap();
        let mut line = format!("r{pct} {hand}:");
        for players in 3..=max_players {
            let (e, s) = (exact.at(players).unwrap(), sequential.at(players).unwrap());
            if e.trials < 1_000 {
                line += &format!("  {players}w exact landed only {} deals", e.trials);
                continue;
            }
            let diff = s.equity() - e.equity();
            let se = (e.std_error().powi(2) + s.std_error().powi(2)).sqrt();
            line += &format!("  {players}w n={} diff {diff:+.4} ({:+.1} se)", e.trials, diff / se);
        }
        println!("{line}");
    });
}
