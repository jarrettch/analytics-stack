//! Joins a pass-1 and a pass-2 run into the one-row-per-hand dataset, adds
//! hand features, and writes the files the browser loads.
//!
//! ```text
//! build_dataset --pass1 DIR/pass1.csv --pass2 DIR/pass2.csv --out DIR/dataset
//! ```
//!
//! Writes, under `--out`:
//!
//! - `dataset.csv` + `dataset.meta.json`: every column of both passes plus
//!   features, and each scenario's tier. For research; never served as is.
//! - `web/`: what the rankings page loads. `hands.bin` holds each hand's
//!   cards, features and nut frequency; `eq_<k>w_r<pct>.bin` holds one
//!   scenario's equities. Excluded scenarios get no file, and data files left
//!   over from an earlier build are removed. `manifest.json` describes them
//!   all, with hashes, and is written last.
//!
//! Both runs' metadata must say they finished, match their CSVs, and come
//! from the same engine, seed and dataset version, with pass 2 cut from this
//! pass 1. See the spec's Dataset schema.

use plo_engine::card::RANK_CHARS;
use plo_engine::features::SUIT_PATTERNS;
use plo_engine::meta::{check_run_meta, now_iso, sha256_hex, write_files};
use plo_engine::{CLASS_COUNT, Classes, Features};
use serde_json::{Map, Value, json};
use std::fmt::Write as _;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

const USAGE: &str = "usage: build_dataset --pass1 PASS1.csv --pass2 PASS2.csv --out DIR";

/// Bumped whenever the web files' layout changes; the page refuses others.
const WEB_FORMAT: u32 = 1;

/// Equities and nut frequency are stored as `round(value × SCALE)` in a u16:
/// steps of 0.01 points, well under the ~0.2–0.35-point sampling error.
const SCALE: f64 = 10_000.0;

/// Bytes per hand in `hands.bin`; the layout is in `hands_record`.
const HAND_RECORD_BYTES: usize = 14;

/// Largest table size the dealing comparison measured for each sequentially
/// dealt range (spec: Pass-2 scope). Beyond it a scenario is unvalidated.
const MEASURED_MAX_PLAYERS: [(u32, usize); 4] = [(90, 5), (70, 5), (50, 4), (30, 4)];

/// Scenarios (range, players) kept in the CSV for research but left out of
/// the web files.
const EXCLUDED: [(u32, usize); 2] = [(30, 5), (30, 6)];
const EXCLUDED_REASON: &str = "unvalidated multiway estimates; sequential-dealing bias suspected";

#[derive(Clone, Copy, PartialEq, Debug)]
enum Dealing {
    /// Pass 1: opponents hold random hands.
    Random,
    /// Pass 2, whole deal rejected on any collision.
    Exact,
    /// Pass 2, each opponent redrawn until it fits.
    Sequential,
}

impl Dealing {
    fn parse(s: &str) -> Result<Dealing, String> {
        match s {
            "exact" => Ok(Dealing::Exact),
            "sequential" => Ok(Dealing::Sequential),
            other => Err(format!("unknown range_dealing {other:?}")),
        }
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum Tier {
    /// Unbiased sampling: random opponents, one opponent, or exact dealing.
    Exact,
    /// Sequential dealing at a size the comparison measured.
    Approximate,
    /// Sequential dealing past what was measured.
    Unvalidated,
    Excluded,
}

impl Tier {
    fn name(self) -> &'static str {
        match self {
            Tier::Exact => "exact",
            Tier::Approximate => "approximate",
            Tier::Unvalidated => "unvalidated",
            Tier::Excluded => "excluded",
        }
    }
}

fn tier(pct: u32, players: usize, dealing: Dealing) -> Tier {
    // With one opponent, redrawing just that hand is the same as rejecting
    // the whole deal, so sequential dealing is exact heads-up.
    if dealing != Dealing::Sequential || players == 2 {
        return Tier::Exact;
    }
    if EXCLUDED.contains(&(pct, players)) {
        return Tier::Excluded;
    }
    let measured = MEASURED_MAX_PLAYERS.iter().find(|m| m.0 == pct).map_or(0, |m| m.1);
    if players <= measured { Tier::Approximate } else { Tier::Unvalidated }
}

fn main() -> ExitCode {
    match parse_args().and_then(|a| build(&a)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("{e}");
            ExitCode::FAILURE
        }
    }
}

struct Args {
    pass1: PathBuf,
    pass2: PathBuf,
    out: PathBuf,
}

fn parse_args() -> Result<Args, String> {
    let (mut pass1, mut pass2, mut out) = (None, None, None);
    let mut it = std::env::args().skip(1);
    while let Some(flag) = it.next() {
        let mut value = || it.next().map(PathBuf::from).ok_or_else(|| format!("{flag} needs a value\n{USAGE}"));
        match flag.as_str() {
            "--pass1" => pass1 = Some(value()?),
            "--pass2" => pass2 = Some(value()?),
            "--out" => out = Some(value()?),
            other => return Err(format!("unknown argument {other}\n{USAGE}")),
        }
    }
    let need = |p: Option<PathBuf>, name: &str| p.ok_or_else(|| format!("{name} is required\n{USAGE}"));
    Ok(Args { pass1: need(pass1, "--pass1")?, pass2: need(pass2, "--pass2")?, out: need(out, "--out")? })
}

/// One precompute run's CSV, checked against its metadata and the class list.
struct PassCsv {
    meta: Map<String, Value>,
    sha: String,
    header: Vec<String>,
    /// `rows[id]` holds that class's fields, in header order.
    rows: Vec<Vec<String>>,
}

impl PassCsv {
    fn load(csv: &Path, pass: u64, classes: &Classes) -> Result<PassCsv, String> {
        let text = std::fs::read_to_string(csv).map_err(|e| format!("reading {}: {e}", csv.display()))?;
        let sha = sha256_hex(text.as_bytes());
        let meta_path = csv.with_extension("meta.json");
        let meta = std::fs::read_to_string(&meta_path)
            .map_err(|e| e.to_string())
            .and_then(|m| check_run_meta(&m, pass, &sha))
            .map_err(|e| format!("{}: {e}", meta_path.display()))?;

        let mut lines = text.lines();
        let header: Vec<String> = lines.next().unwrap_or_default().split(',').map(String::from).collect();
        if header.get(..3) != Some(&["id".to_string(), "hand".into(), "combos".into()][..]) {
            return Err(format!("{}: header must start id,hand,combos", csv.display()));
        }
        let mut rows = Vec::with_capacity(CLASS_COUNT);
        for (i, line) in lines.enumerate() {
            let fields: Vec<String> = line.split(',').map(String::from).collect();
            let class = classes.get(i as u32).ok_or(format!("{}: more than {CLASS_COUNT} rows", csv.display()))?;
            if fields.len() != header.len() || fields[0] != i.to_string() || fields[1] != class.to_string() {
                return Err(format!(
                    "{}: line {}: expected class {i} ({class}) with {} fields",
                    csv.display(),
                    i + 2,
                    header.len()
                ));
            }
            rows.push(fields);
        }
        if rows.len() != CLASS_COUNT {
            return Err(format!("{}: {} rows, need {CLASS_COUNT}", csv.display(), rows.len()));
        }
        Ok(PassCsv { meta, sha, header, rows })
    }

    fn column(&self, name: &str) -> Result<usize, String> {
        self.header.iter().position(|h| h == name).ok_or(format!("no {name} column"))
    }

    fn meta_field(&self, key: &str) -> Result<&Value, String> {
        self.meta.get(key).ok_or(format!("run metadata has no {key}"))
    }

    fn trials_per_hand(&self) -> Result<u64, String> {
        self.meta_field("trials_per_hand")?.as_u64().filter(|&n| n > 0).ok_or("bad trials_per_hand".into())
    }

    /// A column of numbers in [0, 1].
    fn probabilities(&self, name: &str) -> Result<Vec<f64>, String> {
        let col = self.column(name)?;
        self.rows
            .iter()
            .enumerate()
            .map(|(id, r)| match r[col].parse::<f64>() {
                Ok(v) if (0.0..=1.0).contains(&v) => Ok(v),
                _ => Err(format!("class {id}: {name} = {:?}, not in [0, 1]", r[col])),
            })
            .collect()
    }

    /// A column of deal counts, each in 1..=`max`.
    fn counts(&self, name: &str, max: u64) -> Result<Vec<u64>, String> {
        let col = self.column(name)?;
        self.rows
            .iter()
            .enumerate()
            .map(|(id, r)| match r[col].parse::<u64>() {
                Ok(n) if (1..=max).contains(&n) => Ok(n),
                _ => Err(format!("class {id}: {name} = {:?}, not in 1..={max}", r[col])),
            })
            .collect()
    }
}

/// One table size against one range.
struct Scenario {
    players: usize,
    pct: u32,
    tier: Tier,
    /// Pass-2 scenarios also have an `n_` column.
    pass2: bool,
}

impl Scenario {
    fn key(&self) -> String {
        format!("{}w_r{}", self.players, self.pct)
    }

    /// This scenario's columns, in the order the research CSV lists them.
    fn columns(&self) -> Vec<String> {
        let k = self.key();
        let mut names = vec![format!("eq_{k}"), format!("se_{k}")];
        if self.pass2 {
            names.push(format!("n_{k}"));
        }
        names
    }
}

/// What the dataset records about each scenario's numbers.
struct ScenarioStats {
    /// Largest standard error of any hand.
    se_max: f64,
    /// Fewest deals any hand got.
    n_min: u64,
}

fn build(args: &Args) -> Result<(), String> {
    let classes = Classes::build();
    let p1 = PassCsv::load(&args.pass1, 1, &classes)?;
    let p2 = PassCsv::load(&args.pass2, 2, &classes)?;
    if p2.meta_field("ranking_csv_sha256")?.as_str() != Some(p1.sha.as_str()) {
        return Err("pass 2 wasn't cut from this pass 1 (ranking_csv_sha256 differs)".into());
    }
    for key in ["dataset_version", "engine_version", "engine_commit", "seed", "trials_per_hand"] {
        let (a, b) = (p1.meta_field(key)?, p2.meta_field(key)?);
        if a != b {
            return Err(format!("pass 1 and pass 2 differ in {key}: {a} vs {b}"));
        }
    }
    let trials = p1.trials_per_hand()?;
    let source = |s: &Scenario| if s.pass2 { &p2 } else { &p1 };

    let list = |key: &str| -> Result<Vec<Value>, String> {
        p2.meta_field(key)?.as_array().cloned().ok_or(format!("pass 2 meta: {key} isn't a list"))
    };
    let (pcts, max_players, dealing) = (list("range_columns")?, list("range_max_players")?, list("range_dealing")?);
    if pcts.len() != max_players.len() || pcts.len() != dealing.len() {
        return Err("pass 2 meta: range lists differ in length".into());
    }
    let mut scenarios: Vec<Scenario> = (2..=6)
        .map(|players| Scenario { players, pct: 100, tier: tier(100, players, Dealing::Random), pass2: false })
        .collect();
    for ((pct, max), deal) in pcts.iter().zip(&max_players).zip(&dealing) {
        let pct = pct.as_u64().filter(|&p| p < 100).ok_or("bad range_columns")? as u32;
        let max = max.as_u64().filter(|&m| (2..=6).contains(&m)).ok_or("bad range_max_players")? as usize;
        let deal = Dealing::parse(deal.as_str().ok_or("bad range_dealing")?)?;
        scenarios.extend((2..=max).map(|players| Scenario { players, pct, tier: tier(pct, players, deal), pass2: true }));
    }

    let features: Vec<Features> = classes.iter().map(|c| Features::of(c.cards())).collect();
    let nut_freq = p1.probabilities("nut_freq")?;
    let mut equities = Vec::with_capacity(scenarios.len());
    let mut stats = Vec::with_capacity(scenarios.len());
    for s in &scenarios {
        let run = source(s);
        let eq = run.probabilities(&format!("eq_{}", s.key()))?;
        let se = run.probabilities(&format!("se_{}", s.key()))?;
        let n_min = if s.pass2 {
            run.counts(&format!("n_{}", s.key()), trials)?.into_iter().min().unwrap_or(0)
        } else {
            trials
        };
        stats.push(ScenarioStats { se_max: se.iter().copied().fold(0.0, f64::max), n_min });
        equities.push(eq);
    }

    // The research CSV: both runs' columns side by side, then features.
    let mut csv = String::from("id,hand,combos");
    let mut cells: Vec<(&PassCsv, usize)> = Vec::new();
    for s in &scenarios {
        for name in s.columns() {
            write!(csv, ",{name}").unwrap();
            cells.push((source(s), source(s).column(&name)?));
        }
    }
    csv.push_str(",nut_freq,suit_pattern,double_suited,nut_suit,connected_count,top_rank,pair_rank,has_trips,danglers\n");
    let nut_col = p1.column("nut_freq")?;
    let rank = |r: u8| char::from(RANK_CHARS[r as usize]);
    for (id, f) in features.iter().enumerate() {
        csv.push_str(&p1.rows[id][..3].join(","));
        for &(run, col) in &cells {
            write!(csv, ",{}", run.rows[id][col]).unwrap();
        }
        writeln!(
            csv,
            ",{},{},{},{},{},{},{},{},{}",
            p1.rows[id][nut_col],
            f.suit_pattern(),
            f.double_suited as u8,
            f.nut_suit as u8,
            f.connected_count,
            rank(f.top_rank),
            f.pair_rank.map(rank).map(String::from).unwrap_or_default(),
            f.has_trips as u8,
            f.danglers,
        )
        .unwrap();
    }

    let scenario_meta: Vec<Value> = scenarios
        .iter()
        .zip(&stats)
        .map(|(s, st)| {
            json!({
                "key": s.key(), "players": s.players, "range": s.pct, "tier": s.tier.name(),
                "se_max": (st.se_max * 1e6).round() / 1e6, "n_min": st.n_min,
            })
        })
        .collect();
    let mut meta = Map::new();
    meta.insert("kind".into(), json!("dataset"));
    for key in ["dataset_version", "engine_version", "engine_commit", "seed", "trials_per_hand"] {
        meta.insert(key.into(), p1.meta_field(key)?.clone());
    }
    meta.insert("builder_commit".into(), json!(env!("PLO_ENGINE_COMMIT")));
    meta.insert("classes".into(), json!(CLASS_COUNT));
    meta.insert("scenarios".into(), Value::Array(scenario_meta.clone()));
    meta.insert("excluded_reason".into(), json!(EXCLUDED_REASON));
    meta.insert("pass1".into(), json!({ "csv_sha256": p1.sha, "meta": p1.meta }));
    meta.insert("pass2".into(), json!({ "csv_sha256": p2.sha, "meta": p2.meta }));
    meta.insert("created_at".into(), json!(now_iso()));
    meta.insert("csv_sha256".into(), json!(sha256_hex(csv.as_bytes())));
    let dataset_meta = serde_json::to_string_pretty(&Value::Object(meta.clone())).unwrap() + "\n";

    // The web files.
    let web = args.out.join("web");
    let hands = hands_record(&classes, &features, &nut_freq);
    let mut files: Vec<(PathBuf, Vec<u8>)> = vec![(web.join("hands.bin"), hands)];
    let mut web_scenarios = Vec::new();
    for ((s, eq), meta) in scenarios.iter().zip(&equities).zip(&scenario_meta) {
        if s.tier == Tier::Excluded {
            continue;
        }
        let name = format!("eq_{}.bin", s.key());
        let bytes: Vec<u8> = eq.iter().flat_map(|&v| quantize(v).to_le_bytes()).collect();
        let mut m = meta.as_object().unwrap().clone();
        // A conservative bound on any hand's SE, from the smallest deal count.
        m.insert("se_bound".into(), json!(((0.25 / m["n_min"].as_f64().unwrap()).sqrt() * 1e6).round() / 1e6));
        m.insert("file".into(), json!(name));
        m.insert("bytes".into(), json!(bytes.len()));
        m.insert("sha256".into(), json!(sha256_hex(&bytes)));
        web_scenarios.push(Value::Object(m));
        files.push((web.join(name), bytes));
    }
    let ranges: Vec<Value> = pcts
        .iter()
        .enumerate()
        .map(|(i, pct)| {
            let at = |key: &str| p2.meta.get(key).and_then(|v| v.get(i)).cloned().unwrap_or(Value::Null);
            json!({ "pct": pct, "classes": at("range_classes"), "combos": at("range_combos"),
                    "cutoff": at("range_cutoffs"), "dealing": at("range_dealing") })
        })
        .collect();
    let excluded: Vec<Value> = scenarios
        .iter()
        .filter(|s| s.tier == Tier::Excluded)
        .map(|s| json!({ "key": s.key(), "players": s.players, "range": s.pct }))
        .collect();
    let manifest = json!({
        "format": WEB_FORMAT,
        "dataset_version": meta["dataset_version"],
        "engine_commit": meta["engine_commit"],
        "dataset_csv_sha256": meta["csv_sha256"],
        "created_at": meta["created_at"],
        "classes": CLASS_COUNT,
        "scale": SCALE,
        "hands": {
            "file": "hands.bin",
            "record_bytes": HAND_RECORD_BYTES,
            "bytes": files[0].1.len(),
            "sha256": sha256_hex(&files[0].1),
            "suit_patterns": SUIT_PATTERNS,
            // Nut frequency comes from the pass-1 deals.
            "nut_trials": trials,
        },
        "ranking_column": p2.meta_field("ranking_column")?,
        "ranges": ranges,
        "scenarios": web_scenarios,
        "excluded": excluded,
        "excluded_reason": EXCLUDED_REASON,
    });
    let manifest = serde_json::to_string_pretty(&manifest).unwrap() + "\n";

    // Data files first, each set's vouching record last.
    let (csv_path, meta_path) = (args.out.join("dataset.csv"), args.out.join("dataset.meta.json"));
    files.push((web.join("manifest.json"), manifest.into_bytes()));
    let mut ordered: Vec<(&Path, &[u8])> = vec![(&csv_path, csv.as_bytes()), (&meta_path, dataset_meta.as_bytes())];
    ordered.extend(files.iter().map(|(p, b)| (p.as_path(), b.as_slice())));
    write_files(&ordered)?;
    let removed = remove_stale(&web, &files)?;

    let web_bytes: usize = files.iter().map(|f| f.1.len()).sum();
    eprintln!(
        "wrote {} ({:.1} MB) and {} web files ({:.1} MB) under {}",
        csv_path.display(),
        csv.len() as f64 / 1e6,
        files.len(),
        web_bytes as f64 / 1e6,
        args.out.display()
    );
    for name in removed {
        eprintln!("  removed stale {name}");
    }
    for s in scenarios.iter().filter(|s| s.tier != Tier::Exact) {
        eprintln!("  {}: {}", s.key(), s.tier.name());
    }
    Ok(())
}

/// Deletes `.bin` files in `web` that this build didn't write, so a folder
/// synced to hosting can't keep serving a scenario that is now excluded.
fn remove_stale(web: &Path, written: &[(PathBuf, Vec<u8>)]) -> Result<Vec<String>, String> {
    let mut removed = Vec::new();
    let entries = std::fs::read_dir(web).map_err(|e| format!("reading {}: {e}", web.display()))?;
    for entry in entries {
        let path = entry.map_err(|e| e.to_string())?.path();
        let stale = path.extension().is_some_and(|x| x == "bin") && !written.iter().any(|(p, _)| *p == path);
        if stale {
            std::fs::remove_file(&path).map_err(|e| format!("removing {}: {e}", path.display()))?;
            removed.push(path.file_name().unwrap_or_default().to_string_lossy().into_owned());
        }
    }
    Ok(removed)
}

fn quantize(v: f64) -> u16 {
    (v * SCALE).round() as u16
}

/// `hands.bin`: one 14-byte record per class, in id order.
///
/// | Bytes | Field |
/// |---|---|
/// | 0–4 | card indices (rank × 4 + suit, suits `c d h s`), canonical order |
/// | 5 | combos |
/// | 6 | suit pattern, index into `SUIT_PATTERNS` |
/// | 7 | flags: 1 double-suited, 2 nut suit, 4 trips |
/// | 8 | top rank (0 = deuce … 12 = ace) |
/// | 9 | pair rank, 255 if none |
/// | 10 | connected count |
/// | 11 | danglers |
/// | 12–13 | nut frequency × `SCALE`, u16 little-endian |
fn hands_record(classes: &Classes, features: &[Features], nut_freq: &[f64]) -> Vec<u8> {
    let mut out = Vec::with_capacity(CLASS_COUNT * HAND_RECORD_BYTES);
    for ((class, f), &nut) in classes.iter().zip(features).zip(nut_freq) {
        out.extend(class.cards().iter().map(|c| c.index()));
        out.extend([class.combos() as u8, f.suit_pattern_index(), f.flags()]);
        out.extend([f.top_rank, f.pair_rank.unwrap_or(255), f.connected_count, f.danglers]);
        out.extend(quantize(nut).to_le_bytes());
    }
    debug_assert_eq!(out.len(), CLASS_COUNT * HAND_RECORD_BYTES);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tiers_follow_the_spec() {
        use Dealing::*;
        assert_eq!(tier(100, 6, Random), Tier::Exact);
        assert_eq!(tier(30, 2, Sequential), Tier::Exact);
        assert_eq!(tier(10, 3, Exact), Tier::Exact);
        assert_eq!(tier(90, 5, Sequential), Tier::Approximate);
        assert_eq!(tier(90, 6, Sequential), Tier::Unvalidated);
        assert_eq!(tier(50, 4, Sequential), Tier::Approximate);
        assert_eq!(tier(50, 5, Sequential), Tier::Unvalidated);
        assert_eq!(tier(30, 4, Sequential), Tier::Approximate);
        assert_eq!(tier(30, 5, Sequential), Tier::Excluded);
        assert_eq!(tier(30, 6, Sequential), Tier::Excluded);
        // A range the comparison never covered.
        assert_eq!(tier(40, 3, Sequential), Tier::Unvalidated);
    }

    #[test]
    fn dealing_names_parse() {
        assert_eq!(Dealing::parse("exact"), Ok(Dealing::Exact));
        assert_eq!(Dealing::parse("sequential"), Ok(Dealing::Sequential));
        assert!(Dealing::parse("Exact").is_err());
    }

    #[test]
    fn quantize_round_trips_within_half_a_step() {
        for v in [0.0, 0.123456, 0.5, 0.99995, 1.0] {
            assert!((quantize(v) as f64 / SCALE - v).abs() <= 0.5 / SCALE);
        }
    }

    #[test]
    fn stale_bins_are_removed_and_others_kept() {
        let dir = std::env::temp_dir().join(format!("plo5-stale-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        for name in ["eq_2w_r100.bin", "eq_6w_r30.bin", "manifest.json"] {
            std::fs::write(dir.join(name), b"x").unwrap();
        }
        let written = vec![(dir.join("eq_2w_r100.bin"), vec![])];
        assert_eq!(remove_stale(&dir, &written).unwrap(), vec!["eq_6w_r30.bin".to_string()]);
        assert!(dir.join("eq_2w_r100.bin").exists() && dir.join("manifest.json").exists());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
