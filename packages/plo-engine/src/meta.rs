//! Shared by the binaries that write dataset files: hashing, timestamps,
//! checking a run's metadata record, and writing files so a reader can tell
//! a finished set from a partial one.

use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

pub fn sha256_hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes).iter().map(|b| format!("{b:02x}")).collect()
}

/// The current time as `2026-11-27T21:30:00Z`.
pub fn now_iso() -> String {
    iso_utc(SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0))
}

/// `2026-11-27T21:30:00Z` from Unix seconds (Howard Hinnant's days-to-civil).
pub fn iso_utc(unix: u64) -> String {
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

/// Writes every file to a temporary name, then renames them into place in
/// order. Put the record that vouches for the others (the metadata carrying
/// their hashes) last: renames can't be one atomic step, so a crash partway
/// can leave new files beside an old record, and the hashes are how a reader
/// notices. Errors name the file that failed.
pub fn write_files(files: &[(&Path, &[u8])]) -> Result<(), String> {
    for (path, _) in files {
        if let Some(dir) = path.parent().filter(|d| !d.as_os_str().is_empty()) {
            std::fs::create_dir_all(dir).map_err(|e| format!("creating {}: {e}", dir.display()))?;
        }
    }
    let tmp = |p: &Path| p.with_extension(format!("{}.tmp", p.extension().unwrap_or_default().display()));
    for (path, contents) in files {
        let t = tmp(path);
        std::fs::write(&t, contents).map_err(|e| format!("writing {}: {e}", t.display()))?;
    }
    for (path, _) in files {
        std::fs::rename(tmp(path), path).map_err(|e| format!("moving {} into place: {e}", path.display()))?;
    }
    Ok(())
}

/// Parses a precompute run's metadata and checks its own top-level fields
/// (not any record nested inside it): a full run of `pass` whose
/// `csv_sha256` is `csv_sha`. Returns the parsed object.
pub fn check_run_meta(text: &str, pass: u64, csv_sha: &str) -> Result<Map<String, Value>, String> {
    let Value::Object(meta) = serde_json::from_str(text).map_err(|e| format!("not valid JSON: {e}"))? else {
        return Err("not a JSON object".into());
    };
    if meta.get("pass") != Some(&json!(pass)) {
        return Err(format!("pass is {}, need a pass-{pass} run", meta.get("pass").unwrap_or(&Value::Null)));
    }
    if meta.get("sampled") != Some(&json!(false)) {
        return Err(format!("not a full pass-{pass} run (sampled isn't false)"));
    }
    if meta.get("csv_sha256").and_then(Value::as_str) != Some(csv_sha) {
        return Err("csv_sha256 is missing or doesn't match its CSV".into());
    }
    Ok(meta)
}

#[cfg(test)]
mod tests {
    use super::*;

    const SHA: &str = "ab12";

    #[test]
    fn run_meta_accepts_a_full_run_in_any_layout() {
        let pretty = format!("{{\n  \"pass\": 1,\n  \"sampled\": false,\n  \"csv_sha256\": \"{SHA}\"\n}}\n");
        let compact = format!(r#"{{"pass":1,"sampled":false,"csv_sha256":"{SHA}"}}"#);
        assert!(check_run_meta(&pretty, 1, SHA).is_ok());
        assert!(check_run_meta(&compact, 1, SHA).is_ok());
        assert!(check_run_meta(&compact, 2, SHA).is_err());
    }

    /// Pass-2 metadata embeds its pass-1 parent, whose fields would match a
    /// text search. Only the top level counts.
    #[test]
    fn run_meta_ignores_nested_records() {
        let pass2 = format!(
            r#"{{"pass":2,"sampled":false,"csv_sha256":"other","ranking_meta":{{"pass":1,"sampled":false,"csv_sha256":"{SHA}"}}}}"#
        );
        assert!(check_run_meta(&pass2, 1, SHA).is_err());
    }

    #[test]
    fn run_meta_rejects_bad_records() {
        for bad in [
            "not json".to_string(),
            "[1, 2]".to_string(),
            format!(r#"{{"pass":1,"sampled":true,"csv_sha256":"{SHA}"}}"#),
            format!(r#"{{"pass":1,"csv_sha256":"{SHA}"}}"#),
            r#"{"pass":1,"sampled":false,"csv_sha256":"different"}"#.to_string(),
            r#"{"pass":1,"sampled":false}"#.to_string(),
            format!(r#"{{"pass":"1","sampled":false,"csv_sha256":"{SHA}"}}"#),
        ] {
            assert!(check_run_meta(&bad, 1, SHA).is_err(), "{bad}");
        }
    }

    #[test]
    fn iso_utc_matches_known_dates() {
        assert_eq!(iso_utc(0), "1970-01-01T00:00:00Z");
        assert_eq!(iso_utc(951_782_400), "2000-02-29T00:00:00Z");
        assert_eq!(iso_utc(1_795_825_830), "2026-11-28T00:30:30Z");
    }
}
