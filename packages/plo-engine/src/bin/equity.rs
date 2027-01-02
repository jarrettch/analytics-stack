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

use plo_engine::{Card, exact_equity, parse_cards};
use serde_json::{Value, json};
use std::io::{self, BufRead, BufWriter, Write};
use std::process::ExitCode;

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

fn answer(request: &Value) -> Result<Value, String> {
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
    let e = exact_equity(&hands, &board, &dead, &pots).map_err(|e| e.to_string())?;
    Ok(json!({"shares": e.shares, "runouts": e.runouts}))
}

fn main() -> ExitCode {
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
            Ok(request) => (request.get("id").cloned().unwrap_or(Value::Null), answer(&request)),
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
