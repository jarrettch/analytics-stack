//! Precompute the PLO5 dataset, one pass at a time, as CSV plus metadata JSON.
//!
//! ```text
//! precompute --out PATH [--trials N] [--seed S] [--sample N]
//! precompute --out PATH --ranking PASS1.csv [--trials N] [--seed S] [--sample N] [--ranges 90,70,...]
//! ```
//!
//! Without `--ranking`: pass 1, equity of every hand class against random
//! opponents at 2–6 players, plus how often it makes the nuts.
//!
//! With `--ranking`: pass 2, equity against opponents holding the top X% of
//! hands, ranked by the pass-1 file's 4-way equity. One column group per
//! range, each with its own random stream, so a column's numbers don't
//! depend on which other columns ran. Tight ranges (r20 and under) cover
//! 2–3 players only; see `run_for`.
//!
//! `--out` is required, so a run never lands somewhere by accident (and a
//! benchmark can't overwrite a full dataset). `--sample N` runs N evenly
//! spaced classes instead of all 134,459 and prints a projection for the
//! full run.

use plo_engine::range::{Range, Ranking};
use plo_engine::sim::{Dealing, RangeRun, Rng, TABLE_SIZES, Tally, vs_random, vs_range};
use plo_engine::{CLASS_COUNT, Classes};
use rayon::prelude::*;
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::fmt::Write as _;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

/// Commit the binary was built from (`-dirty` with uncommitted crate
/// changes), captured by build.rs.
const ENGINE_COMMIT: &str = env!("PLO_ENGINE_COMMIT");

const USAGE: &str = "usage: precompute --out PATH [--ranking PASS1.csv] [--ranges 90,70,...] \
                     [--dataset-version V] [--trials N] [--seed S] [--sample N]";

/// Pass-2 range columns (percent), per the spec. r100 is pass 1.
const DEFAULT_RANGES: [u32; 7] = [90, 70, 50, 30, 20, 10, 5];

/// The pass-1 column that ranks hands for the ranges (spec: 4-way equity).
const RANKING_COLUMN: &str = "eq_4w_r100";

/// Pass 2 tries at most this many deals per accepted trial before giving up
/// on a size, so a hand the range can barely be dealt around can't stall
/// the run. The shortfall shows in that column's `n_`.
const MAX_ATTEMPTS_PER_TRIAL: u64 = 200;

/// Ranges this tight or tighter are raising ranges: dealt exactly, at 2–3
/// players only (raised pots rarely go wider, and exact dealing can't reach
/// past 3–4). Wider ranges are dealt sequentially at every size. See the
/// spec's pass-2 scope.
const TIGHT_RANGE_MAX_PCT: u32 = 20;
const TIGHT_RANGE_MAX_PLAYERS: usize = 3;

fn run_for(pct: u32, trials: u32) -> RangeRun {
    let max_attempts = trials as u64 * MAX_ATTEMPTS_PER_TRIAL;
    if pct <= TIGHT_RANGE_MAX_PCT {
        RangeRun { trials, max_attempts, max_players: TIGHT_RANGE_MAX_PLAYERS, dealing: Dealing::Exact }
    } else {
        RangeRun { trials, max_attempts, max_players: TABLE_SIZES[TABLE_SIZES.len() - 1], dealing: Dealing::Sequential }
    }
}

struct Args {
    trials: u32,
    seed: u64,
    sample: Option<usize>,
    out: PathBuf,
    ranking: Option<PathBuf>,
    ranges: Vec<u32>,
    dataset_version: String,
}

enum Parsed {
    Run(Args),
    Help,
}

fn parse_args() -> Result<Parsed, String> {
    let (mut trials, mut seed, mut sample, mut out, mut ranking) = (20_000u32, 1u64, None, None, None);
    let mut ranges = DEFAULT_RANGES.to_vec();
    let mut dataset_version = String::from("dev");
    let mut it = std::env::args().skip(1);
    while let Some(flag) = it.next() {
        let mut value = || it.next().ok_or_else(|| format!("{flag} needs a value"));
        match flag.as_str() {
            "--trials" => trials = value()?.parse().map_err(|e| format!("--trials: {e}"))?,
            "--seed" => seed = value()?.parse().map_err(|e| format!("--seed: {e}"))?,
            "--sample" => sample = Some(value()?.parse().map_err(|e| format!("--sample: {e}"))?),
            "--out" => out = Some(PathBuf::from(value()?)),
            "--ranking" => ranking = Some(PathBuf::from(value()?)),
            "--dataset-version" => {
                dataset_version = value()?;
                // Ends up in file and release names, so keep it to safe characters.
                if dataset_version.is_empty()
                    || !dataset_version.chars().all(|c| c.is_ascii_alphanumeric() || "._-".contains(c))
                {
                    return Err("--dataset-version: letters, digits, '.', '_' and '-' only".into());
                }
            }
            "--ranges" => {
                ranges = value()?
                    .split(',')
                    .map(|r| r.trim().parse::<u32>().map_err(|e| format!("--ranges: {e}")))
                    .collect::<Result<_, _>>()?;
                if ranges.iter().any(|&r| r == 0 || r >= 100) {
                    return Err("--ranges: each must be 1..99 (r100 is pass 1)".into());
                }
            }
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
    Ok(Parsed::Run(Args { trials, seed, sample, out, ranking, ranges, dataset_version }))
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
    match run(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("{e}");
            ExitCode::FAILURE
        }
    }
}

fn run(args: &Args) -> Result<(), String> {
    let classes = Classes::build();
    let ids: Vec<u32> = match args.sample {
        Some(n) if n < CLASS_COUNT => (0..n).map(|i| (i * CLASS_COUNT / n) as u32).collect(),
        _ => (0..CLASS_COUNT as u32).collect(),
    };
    let sampled = ids.len() < CLASS_COUNT;
    let threads = rayon::current_num_threads();
    let pass = if args.ranking.is_some() { 2 } else { 1 };
    eprintln!(
        "pass {pass}: {} classes × {} trials, seed {}, {threads} threads, engine {ENGINE_COMMIT}",
        ids.len(),
        args.trials,
        args.seed
    );

    let start = Instant::now();
    let (csv, extra_meta, deals) = match &args.ranking {
        None => pass1(args, &classes, &ids, start),
        Some(path) => pass2(args, &classes, &ids, path, start)?,
    };
    let elapsed = start.elapsed().as_secs_f64();

    eprintln!(
        "done in {elapsed:.1}s: {:.1}M deals/s, {:.0} ns per deal per thread",
        deals / elapsed / 1e6,
        elapsed * threads as f64 / deals * 1e9
    );
    if sampled {
        let full = elapsed / ids.len() as f64 * CLASS_COUNT as f64;
        eprintln!("projected full pass {pass} ({CLASS_COUNT} classes): {:.1} min", full / 60.0);
    }

    let mut meta = Map::new();
    meta.insert("pass".into(), json!(pass));
    meta.insert("dataset_version".into(), json!(args.dataset_version));
    meta.insert("engine_version".into(), json!(env!("CARGO_PKG_VERSION")));
    meta.insert("engine_commit".into(), json!(ENGINE_COMMIT));
    meta.insert("seed".into(), json!(args.seed));
    meta.insert("trials_per_hand".into(), json!(args.trials));
    meta.extend(extra_meta);
    meta.insert("classes".into(), json!(ids.len()));
    meta.insert("sampled".into(), json!(sampled));
    meta.insert("threads".into(), json!(threads));
    meta.insert("elapsed_secs".into(), json!((elapsed * 10.0).round() / 10.0));
    let now = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    meta.insert("created_at".into(), json!(iso_utc(now)));
    meta.insert("csv_sha256".into(), json!(sha256_hex(csv.as_bytes())));
    let meta = serde_json::to_string_pretty(&Value::Object(meta)).expect("JSON values serialize") + "\n";

    let meta_path = args.out.with_extension("meta.json");
    write_pair(&args.out, &csv, &meta_path, &meta)?;
    eprintln!("wrote {} and {}", args.out.display(), meta_path.display());
    Ok(())
}

/// Logs progress every 5% of classes.
struct Progress<'a> {
    done: AtomicUsize,
    total: usize,
    start: &'a Instant,
}

impl Progress<'_> {
    fn tick(&self) {
        let n = self.done.fetch_add(1, Ordering::Relaxed) + 1;
        if n.is_multiple_of((self.total / 20).max(1)) {
            let secs = self.start.elapsed().as_secs_f64();
            let eta = secs / n as f64 * (self.total - n) as f64;
            eprintln!("  {n}/{} classes, {secs:.0}s elapsed, ~{eta:.0}s left", self.total);
        }
    }
}

fn write_tally(csv: &mut String, t: &Tally) {
    write!(csv, ",{:.6},{:.6}", t.equity(), t.std_error()).unwrap();
}

/// Returns the CSV, extra metadata lines, and the number of deals run.
fn pass1(args: &Args, classes: &Classes, ids: &[u32], start: Instant) -> (String, Map<String, Value>, f64) {
    let progress = Progress { done: AtomicUsize::new(0), total: ids.len(), start: &start };
    let results: Vec<_> = ids
        .par_iter()
        .map(|&id| {
            let hand = classes.get(id).expect("id in range").cards();
            let r = vs_random(hand, args.trials, &mut Rng::for_class(args.seed, id))
                .expect("canonical hands have distinct cards");
            progress.tick();
            r
        })
        .collect();

    let mut csv = String::from("id,hand,combos");
    for k in TABLE_SIZES {
        write!(csv, ",eq_{k}w_r100,se_{k}w_r100").unwrap();
    }
    csv.push_str(",nut_freq\n");
    for (&id, r) in ids.iter().zip(&results) {
        let class = classes.get(id).expect("id in range");
        write!(csv, "{id},{class},{}", class.combos()).unwrap();
        r.tallies.iter().for_each(|t| write_tally(&mut csv, t));
        writeln!(csv, ",{:.6}", r.nut_freq()).unwrap();
    }
    (csv, Map::new(), ids.len() as f64 * args.trials as f64)
}

fn pass2(
    args: &Args,
    classes: &Classes,
    ids: &[u32],
    ranking: &Path,
    start: Instant,
) -> Result<(String, Map<String, Value>, f64), String> {
    let text = std::fs::read_to_string(ranking).map_err(|e| format!("reading {}: {e}", ranking.display()))?;
    let order = Ranking::from_csv(&text, RANKING_COLUMN, classes).map_err(|e| format!("{}: {e}", ranking.display()))?;
    // The pass-1 run's own metadata, embedded so a pass-2 file names the
    // exact ranking it was cut from (with the CSV's hash).
    let ranking_meta_path = ranking.with_extension("meta.json");
    let ranking_sha = sha256_hex(text.as_bytes());
    let ranking_meta = std::fs::read_to_string(&ranking_meta_path)
        .map_err(|e| format!("reading {}: {e}", ranking_meta_path.display()))
        .and_then(|meta| check_ranking_meta(&meta, &ranking_sha))
        .map_err(|e| format!("{}: {e}", ranking_meta_path.display()))?;
    let ranges: Vec<Range> =
        args.ranges.iter().map(|&pct| Range::top(classes, &order.order, pct as f64 / 100.0)).collect();
    for (pct, r) in args.ranges.iter().zip(&ranges) {
        eprintln!("  r{pct}: {} classes, {} combos, cutoff {RANKING_COLUMN} {:.6}", r.len(), r.combos(), order.cutoff(r));
    }
    let runs: Vec<RangeRun> = args.ranges.iter().map(|&pct| run_for(pct, args.trials)).collect();

    let progress = Progress { done: AtomicUsize::new(0), total: ids.len(), start: &start };
    let results: Vec<Vec<_>> = ids
        .par_iter()
        .map(|&id| {
            let hand = classes.get(id).expect("id in range").cards();
            let row = ranges
                .iter()
                .zip(&runs)
                .zip(&args.ranges)
                .map(|((range, run), &pct)| {
                    // Scenario 0 is pass 1; each range is keyed by its percent,
                    // so a column's stream doesn't depend on which others ran.
                    let mut rng = Rng::for_scenario(args.seed, id, pct);
                    vs_range(hand, range, run, &mut rng).expect("distinct cards")
                })
                .collect();
            progress.tick();
            row
        })
        .collect();

    let mut csv = String::from("id,hand,combos");
    for (pct, run) in args.ranges.iter().zip(&runs) {
        for k in TABLE_SIZES.iter().filter(|&&k| k <= run.max_players) {
            write!(csv, ",eq_{k}w_r{pct},se_{k}w_r{pct},n_{k}w_r{pct}").unwrap();
        }
    }
    csv.push('\n');
    let (mut accepted, mut attempted, mut short) = (0u64, 0u64, 0usize);
    for (&id, row) in ids.iter().zip(&results) {
        let class = classes.get(id).expect("id in range");
        write!(csv, "{id},{class},{}", class.combos()).unwrap();
        for (r, run) in row.iter().zip(&runs) {
            for (t, &a) in r.tallies.iter().zip(&r.attempts).take(run.max_players - 1) {
                write_tally(&mut csv, t);
                write!(csv, ",{}", t.trials).unwrap();
                accepted += t.trials as u64;
                attempted += a;
                short += (t.trials < args.trials) as usize;
            }
        }
        csv.push('\n');
    }
    eprintln!(
        "  deals accepted: {:.1}% of {attempted} tried; {short} hand × range × size cells short of {} trials",
        100.0 * accepted as f64 / attempted as f64,
        args.trials
    );

    let mut extra = Map::new();
    extra.insert("ranking_column".into(), json!(RANKING_COLUMN));
    extra.insert("ranking_csv_sha256".into(), json!(ranking_sha));
    extra.insert("ranking_meta".into(), Value::Object(ranking_meta));
    extra.insert("range_columns".into(), json!(args.ranges));
    extra.insert("range_classes".into(), json!(ranges.iter().map(Range::len).collect::<Vec<_>>()));
    extra.insert("range_combos".into(), json!(ranges.iter().map(Range::combos).collect::<Vec<_>>()));
    extra.insert("range_cutoffs".into(), json!(ranges.iter().map(|r| order.cutoff(r)).collect::<Vec<_>>()));
    extra.insert(
        "range_dealing".into(),
        json!(runs.iter().map(|r| format!("{:?}", r.dealing).to_lowercase()).collect::<Vec<_>>()),
    );
    extra.insert("range_max_players".into(), json!(runs.iter().map(|r| r.max_players).collect::<Vec<_>>()));
    extra.insert("max_attempts_per_trial".into(), json!(MAX_ATTEMPTS_PER_TRIAL));
    extra.insert("cells_short".into(), json!(short));
    Ok((csv, extra, accepted as f64))
}

/// Writes both files to temporary names, then renames them into place: the
/// CSV first, the metadata last. Two renames can't be one atomic step, so a
/// crash between them can leave a new CSV beside old metadata. The metadata
/// carries the CSV's SHA-256, so a reader detects that; metadata whose hash
/// matches its CSV marks a complete run. Errors name the file that failed.
fn write_pair(csv_path: &Path, csv: &str, meta_path: &Path, meta: &str) -> Result<(), String> {
    if let Some(dir) = csv_path.parent().filter(|d| !d.as_os_str().is_empty()) {
        std::fs::create_dir_all(dir).map_err(|e| format!("creating {}: {e}", dir.display()))?;
    }
    let tmp = |p: &Path| p.with_extension(format!("{}.tmp", p.extension().unwrap_or_default().display()));
    let (csv_tmp, meta_tmp) = (tmp(csv_path), tmp(meta_path));
    for (path, contents) in [(&csv_tmp, csv), (&meta_tmp, meta)] {
        std::fs::write(path, contents).map_err(|e| format!("writing {}: {e}", path.display()))?;
    }
    for (from, to) in [(&csv_tmp, csv_path), (&meta_tmp, meta_path)] {
        std::fs::rename(from, to).map_err(|e| format!("moving {} into place: {e}", to.display()))?;
    }
    Ok(())
}

/// Parses a ranking file's metadata and checks its own top-level fields (not
/// any record nested inside it): a full pass-1 run whose `csv_sha256` is
/// `csv_sha`. Returns the parsed object to embed in pass 2's metadata.
fn check_ranking_meta(text: &str, csv_sha: &str) -> Result<Map<String, Value>, String> {
    let Value::Object(meta) = serde_json::from_str(text).map_err(|e| format!("not valid JSON: {e}"))? else {
        return Err("not a JSON object".into());
    };
    if meta.get("pass") != Some(&json!(1)) {
        return Err(format!("pass is {}, need a pass-1 run", meta.get("pass").unwrap_or(&Value::Null)));
    }
    if meta.get("sampled") != Some(&json!(false)) {
        return Err("not a full pass-1 run (sampled isn't false)".into());
    }
    if meta.get("csv_sha256").and_then(Value::as_str) != Some(csv_sha) {
        return Err("csv_sha256 is missing or doesn't match the ranking CSV".into());
    }
    Ok(meta)
}

fn sha256_hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes).iter().map(|b| format!("{b:02x}")).collect()
}

/// `2026-11-27T21:30:00Z` from Unix seconds (Howard Hinnant's days-to-civil).
fn iso_utc(unix: u64) -> String {
    let (days, secs) = ((unix / 86_400) as i64, unix % 86_400);
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + (month <= 2) as i64;
    format!("{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z", secs / 3600, secs / 60 % 60, secs % 60)
}

#[cfg(test)]
mod tests {
    use super::*;

    const SHA: &str = "ab12";

    #[test]
    fn ranking_meta_accepts_a_full_pass_1_in_any_layout() {
        let pretty = format!("{{\n  \"pass\": 1,\n  \"sampled\": false,\n  \"csv_sha256\": \"{SHA}\"\n}}\n");
        let compact = format!(r#"{{"pass":1,"sampled":false,"csv_sha256":"{SHA}"}}"#);
        assert!(check_ranking_meta(&pretty, SHA).is_ok());
        assert!(check_ranking_meta(&compact, SHA).is_ok());
    }

    /// Pass-2 metadata embeds its pass-1 parent, whose fields would match a
    /// text search. Only the top level counts.
    #[test]
    fn ranking_meta_ignores_nested_records() {
        let pass2 = format!(
            r#"{{"pass":2,"sampled":false,"csv_sha256":"other","ranking_meta":{{"pass":1,"sampled":false,"csv_sha256":"{SHA}"}}}}"#
        );
        assert!(check_ranking_meta(&pass2, SHA).is_err());
    }

    #[test]
    fn ranking_meta_rejects_bad_records() {
        for bad in [
            "not json".to_string(),
            "[1, 2]".to_string(),
            format!(r#"{{"pass":1,"sampled":true,"csv_sha256":"{SHA}"}}"#),
            format!(r#"{{"pass":1,"csv_sha256":"{SHA}"}}"#),
            r#"{"pass":1,"sampled":false,"csv_sha256":"different"}"#.to_string(),
            r#"{"pass":1,"sampled":false}"#.to_string(),
            format!(r#"{{"pass":"1","sampled":false,"csv_sha256":"{SHA}"}}"#),
        ] {
            assert!(check_ranking_meta(&bad, SHA).is_err(), "{bad}");
        }
    }

    #[test]
    fn iso_utc_matches_known_dates() {
        assert_eq!(iso_utc(0), "1970-01-01T00:00:00Z");
        assert_eq!(iso_utc(951_782_400), "2000-02-29T00:00:00Z");
        assert_eq!(iso_utc(1_795_825_830), "2026-11-28T00:30:30Z");
    }
}
