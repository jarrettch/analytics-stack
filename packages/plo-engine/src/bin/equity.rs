//! Exact equity for known hands, one JSON request per line on stdin and one
//! answer per line on stdout, in the same order.
//!
//! ```text
//! {"id": 7, "hands": ["AsAhKsKh2c", "QdQcJdJc3h"], "board": "Ad8c7h", "dead": "", "pots": [[0, 1]]}
//! {"id": 7, "shares": [[0.8123, 0.1877]], "runouts": 820}
//! ```
//!
//! Cards are strings like `"AsKd"` or lists like `["As", "Kd"]`. `board` is
//! 0, 3, 4 or 5 cards; `dead` (cards known to be out of the deck) and `pots`
//! (the hands in each pot, by index; default one pot among every hand) are
//! optional. `id` is echoed back. A request that can't be answered gets
//! `{"id": ..., "error": "..."}` and the run goes on.
//!
//! With `"ranged": N`, N more opponents are dealt from the top `range`
//! fraction of hands (default 0.5) by the pass-1 ranking given as
//! `--ranking PASS1.csv` (its 4-way column, as the trainer's ranges are cut),
//! and the answer is Monte Carlo:
//!
//! ```text
//! {"id": 8, "hands": ["AhKh7c6d2s"], "board": "9s4h2h", "ranged": 2, "range": 0.5, "trials": 20000, "seed": 1}
//! {"id": 8, "known": [0.31], "ranged": 0.69, "std_error": [0.003], "trials": 20000}
//! ```

use plo_engine::range::{Range, Ranking};
use plo_engine::sim::{Rng, vs_range_spot};
use plo_engine::{Card, Classes, exact_equity, parse_cards};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::io::{self, BufRead, BufWriter, Write};
use std::process::ExitCode;

const USAGE: &str = "usage: equity [--ranking PASS1.csv] < requests.jsonl";
const RANK_COLUMN: &str = "eq_4w_r100";

/// The pass-1 ranking and the ranges cut from it, loaded on first use.
struct Ranges {
    path: Option<String>,
    loaded: Option<(Classes, Ranking)>,
    cut: HashMap<u64, Range>,
}

impl Ranges {
    fn get(&mut self, fraction: f64) -> Result<&Range, String> {
        if !(fraction > 0.0 && fraction <= 1.0) {
            return Err(format!("range: a fraction in (0, 1], not {fraction}"));
        }
        if self.loaded.is_none() {
            let path = self.path.as_ref().ok_or("ranged opponents need --ranking PASS1.csv")?;
            let text = std::fs::read_to_string(path).map_err(|e| format!("{path}: {e}"))?;
            let classes = Classes::build();
            let ranking = Ranking::from_csv(&text, RANK_COLUMN, &classes).map_err(|e| format!("{path}: {e}"))?;
            self.loaded = Some((classes, ranking));
        }
        let (classes, ranking) = self.loaded.as_ref().expect("just loaded");
        Ok(self.cut.entry(fraction.to_bits()).or_insert_with(|| Range::top(classes, &ranking.order, fraction)))
    }
}

fn cards(value: Option<&Value>, what: &str) -> Result<Vec<Card>, String> {
    let text = match value {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Array(items)) => items
            .iter()
            .map(|c| c.as_str().map(str::to_owned).ok_or_else(|| format!("{what}: cards are strings")))
            .collect::<Result<Vec<_>, _>>()?
            .join(""),
        Some(_) => return Err(format!("{what}: a string or a list of cards")),
    };
    parse_cards(&text).map_err(|e| format!("{what}: {e}"))
}

fn answer(request: &Value, ranges: &mut Ranges) -> Result<Value, String> {
    let hands = request
        .get("hands")
        .and_then(Value::as_array)
        .ok_or("hands: a list of five-card hands")?
        .iter()
        .enumerate()
        .map(|(i, h)| {
            let what = format!("hand {i}");
            let got = cards(Some(h), &what)?;
            <[Card; 5]>::try_from(got).map_err(|g| format!("{what}: five cards, not {}", g.len()))
        })
        .collect::<Result<Vec<_>, _>>()?;
    let board = cards(request.get("board"), "board")?;
    let dead = cards(request.get("dead"), "dead")?;
    let pots = match request.get("pots") {
        None | Some(Value::Null) => Vec::new(),
        Some(p) => p
            .as_array()
            .ok_or("pots: a list of lists of hand indexes")?
            .iter()
            .map(|pot| {
                pot.as_array()
                    .ok_or("pots: a list of lists of hand indexes")?
                    .iter()
                    .map(|i| i.as_u64().map(|i| i as usize).ok_or("pots: hand indexes are whole numbers"))
                    .collect::<Result<Vec<_>, _>>()
            })
            .collect::<Result<Vec<_>, _>>()?,
    };
    if let Some(ranged) = request.get("ranged") {
        let ranged = ranged.as_u64().ok_or("ranged: a whole number of opponents")? as usize;
        let fraction = request.get("range").map_or(Some(0.5), Value::as_f64).ok_or("range: a number")?;
        let trials = request.get("trials").map_or(Some(20_000), Value::as_u64).ok_or("trials: a whole number")?;
        let seed = request.get("seed").map_or(Some(1), Value::as_u64).ok_or("seed: a whole number")?;
        let range = ranges.get(fraction)?;
        let trials = u32::try_from(trials).map_err(|_| "trials: too many")?;
        let spot = vs_range_spot(&hands, &board, &dead, range, ranged, trials, &mut Rng::new(seed))
            .map_err(|e| e.to_string())?;
        if spot.ranged.trials < 2 {
            return Err("too few deals fitted the range around the known cards".into());
        }
        return Ok(json!({
            "known": spot.known.iter().map(|t| t.equity()).collect::<Vec<_>>(),
            "ranged": spot.ranged.equity(),
            "std_error": spot.known.iter().map(|t| t.std_error()).collect::<Vec<_>>(),
            "trials": spot.ranged.trials,
        }));
    }
    let e = exact_equity(&hands, &board, &dead, &pots).map_err(|e| e.to_string())?;
    Ok(json!({"shares": e.shares, "runouts": e.runouts}))
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let path = match args.as_slice() {
        [] => None,
        [flag, path] if flag == "--ranking" => Some(path.clone()),
        _ => {
            eprintln!("{USAGE}");
            return ExitCode::FAILURE;
        }
    };
    let mut ranges = Ranges { path, loaded: None, cut: HashMap::new() };
    let stdin = io::stdin();
    let mut out = BufWriter::new(io::stdout().lock());
    for line in stdin.lock().lines() {
        let line = match line {
            Ok(l) => l,
            Err(e) => {
                eprintln!("equity: reading stdin: {e}");
                return ExitCode::FAILURE;
            }
        };
        if line.trim().is_empty() {
            continue;
        }
        let (id, result) = match serde_json::from_str::<Value>(&line) {
            Ok(request) => (request.get("id").cloned().unwrap_or(Value::Null), answer(&request, &mut ranges)),
            Err(e) => (Value::Null, Err(format!("not JSON: {e}"))),
        };
        let mut reply = match result {
            Ok(v) => v,
            Err(e) => json!({"error": e}),
        };
        let mut body = serde_json::Map::new();
        body.insert("id".into(), id);
        body.append(reply.as_object_mut().expect("replies are objects"));
        if writeln!(out, "{}", Value::Object(body)).and_then(|_| out.flush()).is_err() {
            return ExitCode::FAILURE; // the reader went away
        }
    }
    ExitCode::SUCCESS
}
