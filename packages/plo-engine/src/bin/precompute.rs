//! Pass 1 precompute: equity of every hand class against random opponents
//! at 2–6 players, written as CSV plus a metadata JSON.
//!
//! ```text
//! cargo run --release --bin precompute -- --out PATH [--trials N] [--seed S] [--sample N]
//! ```
//!
//! `--out` is required, so a run never lands somewhere by accident (and a
//! benchmark can't overwrite a full dataset). `--sample N` runs N evenly
//! spaced classes instead of all 134,459 and prints a projection for the
//! full run: the milestone 3 benchmark.

use plo_engine::sim::{Rng, TABLE_SIZES, VsRandom, vs_random};
use plo_engine::{CLASS_COUNT, Classes};
use rayon::prelude::*;
use std::fmt::Write as _;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

/// Commit the binary was built from (`-dirty` with uncommitted crate
/// changes), captured by build.rs.
const ENGINE_COMMIT: &str = env!("PLO_ENGINE_COMMIT");

const USAGE: &str = "usage: precompute --out PATH [--trials N] [--seed S] [--sample N]";

struct Args {
    trials: u32,
    seed: u64,
    sample: Option<usize>,
    out: PathBuf,
}

enum Parsed {
    Run(Args),
    Help,
}

fn parse_args() -> Result<Parsed, String> {
    let (mut trials, mut seed, mut sample, mut out) = (20_000u32, 1u64, None, None);
    let mut it = std::env::args().skip(1);
    while let Some(flag) = it.next() {
        let mut value = || it.next().ok_or_else(|| format!("{flag} needs a value"));
        match flag.as_str() {
            "--trials" => trials = value()?.parse().map_err(|e| format!("--trials: {e}"))?,
            "--seed" => seed = value()?.parse().map_err(|e| format!("--seed: {e}"))?,
            "--sample" => sample = Some(value()?.parse().map_err(|e| format!("--sample: {e}"))?),
            "--out" => out = Some(PathBuf::from(value()?)),
            "-h" | "--help" => return Ok(Parsed::Help),
            other => return Err(format!("unknown argument {other}")),
        }
    }
    if trials < 2 {
        return Err("--trials must be at least 2".into());
    }
    if sample == Some(0) {
        return Err("--sample must be at least 1".into());
    }
    let out = out.ok_or("--out is required")?;
    Ok(Parsed::Run(Args { trials, seed, sample, out }))
}

fn main() -> ExitCode {
    let args = match parse_args() {
        Ok(Parsed::Run(args)) => args,
        Ok(Parsed::Help) => {
            println!("{USAGE}");
            return ExitCode::SUCCESS;
        }
        Err(e) => {
            eprintln!("{e}\n{USAGE}");
            return ExitCode::FAILURE;
        }
    };

    let classes = Classes::build();
    let ids: Vec<u32> = match args.sample {
        Some(n) if n < CLASS_COUNT => (0..n).map(|i| (i * CLASS_COUNT / n) as u32).collect(),
        _ => (0..CLASS_COUNT as u32).collect(),
    };
    let sampled = ids.len() < CLASS_COUNT;

    let threads = rayon::current_num_threads();
    eprintln!(
        "pass 1: {} classes × {} trials, seed {}, {threads} threads, engine {ENGINE_COMMIT}",
        ids.len(),
        args.trials,
        args.seed
    );

    let start = Instant::now();
    let done = AtomicUsize::new(0);
    let step = (ids.len() / 20).max(1);
    let results: Vec<VsRandom> = ids
        .par_iter()
        .map(|&id| {
            let hand = classes.get(id).expect("id in range").cards();
            let r = vs_random(hand, args.trials, &mut Rng::for_class(args.seed, id))
                .expect("canonical hands have distinct cards");
            let n = done.fetch_add(1, Ordering::Relaxed) + 1;
            if n.is_multiple_of(step) {
                let secs = start.elapsed().as_secs_f64();
                let eta = secs / n as f64 * (ids.len() - n) as f64;
                eprintln!("  {n}/{} classes, {secs:.0}s elapsed, ~{eta:.0}s left", ids.len());
            }
            r
        })
        .collect();
    let elapsed = start.elapsed().as_secs_f64();

    let total_trials = ids.len() as f64 * args.trials as f64;
    eprintln!(
        "done in {elapsed:.1}s: {:.1}M trials/s, {:.0} ns per trial per thread",
        total_trials / elapsed / 1e6,
        elapsed * threads as f64 / total_trials * 1e9
    );
    if sampled {
        let full = elapsed / ids.len() as f64 * CLASS_COUNT as f64;
        eprintln!(
            "projected full pass 1 ({CLASS_COUNT} classes × {} trials): {:.1} min",
            args.trials,
            full / 60.0
        );
    }

    let mut csv = String::from("id,hand,combos");
    for k in TABLE_SIZES {
        write!(csv, ",eq_{k}w_r100,se_{k}w_r100").unwrap();
    }
    csv.push('\n');
    for (&id, r) in ids.iter().zip(&results) {
        let class = classes.get(id).expect("id in range");
        write!(csv, "{id},{class},{}", class.combos()).unwrap();
        for t in &r.tallies {
            write!(csv, ",{:.6},{:.6}", t.equity(), t.std_error()).unwrap();
        }
        csv.push('\n');
    }

    // Hand-built JSON: every value is a number, a bool, or a string we
    // control (git SHA, crate version) that never needs escaping. Switch to
    // serde if a free-text field is ever added.
    let meta = format!(
        concat!(
            "{{\n",
            "  \"pass\": 1,\n",
            "  \"engine_version\": \"{}\",\n",
            "  \"engine_commit\": \"{}\",\n",
            "  \"seed\": {},\n",
            "  \"trials_per_hand\": {},\n",
            "  \"classes\": {},\n",
            "  \"sampled\": {},\n",
            "  \"threads\": {},\n",
            "  \"elapsed_secs\": {:.1},\n",
            "  \"created_at_unix\": {}\n",
            "}}\n"
        ),
        env!("CARGO_PKG_VERSION"),
        ENGINE_COMMIT,
        args.seed,
        args.trials,
        ids.len(),
        sampled,
        threads,
        elapsed,
        SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0),
    );

    let meta_path = args.out.with_extension("meta.json");
    match write_pair(&args.out, &csv, &meta_path, &meta) {
        Ok(()) => {
            eprintln!("wrote {} and {}", args.out.display(), meta_path.display());
            ExitCode::SUCCESS
        }
        Err(e) => {
            eprintln!("{e}");
            ExitCode::FAILURE
        }
    }
}

/// Writes both files to temporary names, then renames them into place, so a
/// failure never leaves a CSV without its metadata (or an old one beside a
/// new one). Errors name the file that failed.
fn write_pair(csv_path: &Path, csv: &str, meta_path: &Path, meta: &str) -> Result<(), String> {
    if let Some(dir) = csv_path.parent().filter(|d| !d.as_os_str().is_empty()) {
        std::fs::create_dir_all(dir).map_err(|e| format!("creating {}: {e}", dir.display()))?;
    }
    let tmp = |p: &Path| p.with_extension(format!("{}.tmp", p.extension().unwrap_or_default().display()));
    let (csv_tmp, meta_tmp) = (tmp(csv_path), tmp(meta_path));
    for (path, contents) in [(&csv_tmp, csv), (&meta_tmp, meta)] {
        std::fs::write(path, contents).map_err(|e| format!("writing {}: {e}", path.display()))?;
    }
    for (from, to) in [(&meta_tmp, meta_path), (&csv_tmp, csv_path)] {
        std::fs::rename(from, to).map_err(|e| format!("moving {} into place: {e}", to.display()))?;
    }
    Ok(())
}
