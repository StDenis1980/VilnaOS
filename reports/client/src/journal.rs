// SPDX-License-Identifier: GPL-3.0-or-later
//! New `systemd-coredump` entries from the journal, through `journalctl`.
//!
//! `--cursor-file` remembers where the last read stopped, so each crash is
//! read once, across restarts. The first time (no cursor yet) only the last
//! day is read: crashes from before the person answered are not dug up.

use std::io::{BufRead, BufReader, Read};
use std::path::Path;
use std::process::{Command, Stdio};

use serde_json::{Map, Value};

use crate::coredump::COREDUMP_MESSAGE_ID;

/// Entries read in one go; the rest waits for the next round.
pub const MAX_ENTRIES: usize = 200;
/// A coredump entry with its stack is a few KiB; this bounds a broken one.
const MAX_LINE: u64 = 1024 * 1024;

/// Read journal lines (`journalctl -o json`) into entries, at most `MAX_ENTRIES`.
pub fn entries(output: impl Read) -> Vec<Map<String, Value>> {
    let mut out = Vec::new();
    let mut reader = BufReader::new(output);
    while out.len() < MAX_ENTRIES {
        // Bytes, not text: a cut inside a character ended the reading and
        // lost every entry after it.
        let mut line = Vec::new();
        match (&mut reader).take(MAX_LINE).read_until(b'\n', &mut line) {
            Ok(0) | Err(_) => break,
            Ok(_) => {}
        }
        // A line over the limit is dropped whole: its tail is not a line of
        // its own and must not be read as an entry.
        if line.len() as u64 == MAX_LINE && !line.ends_with(b"\n") {
            if reader.skip_until(b'\n').is_err() {
                break;
            }
            continue;
        }
        if let Ok(Value::Object(entry)) = serde_json::from_str(&String::from_utf8_lossy(&line)) {
            out.push(entry);
        }
    }
    out
}

/// The coredump entries written since the last call.
pub fn new_crashes(cursor_file: &Path) -> Result<Vec<Map<String, Value>>, String> {
    let mut cmd = Command::new("journalctl");
    cmd.args(["--output=json", "--no-pager", "--quiet"])
        .arg(format!("--cursor-file={}", cursor_file.display()))
        .arg(format!("MESSAGE_ID={COREDUMP_MESSAGE_ID}"))
        // Written by systemd-coredump itself: the journal sets these fields,
        // a program that logs with the same MESSAGE_ID cannot.
        .arg("_UID=0")
        .arg("_COMM=systemd-coredum");
    if !cursor_file.exists() {
        cmd.arg("--since=-1d");
    }
    let mut child = cmd
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("journalctl did not start: {e}"))?;
    let found = child.stdout.take().map(entries).unwrap_or_default();
    let _ = child.wait();
    Ok(found)
}

/// The "unit failed with a result" entries written since the last call
/// (`cursor_file` of its own). Written by the service manager, so only
/// entries of `_COMM=systemd` count.
pub fn new_unit_failures(cursor_file: &Path) -> Result<Vec<Map<String, Value>>, String> {
    let mut cmd = Command::new("journalctl");
    cmd.args(["--output=json", "--no-pager", "--quiet"])
        .arg(format!("--cursor-file={}", cursor_file.display()))
        .arg(format!(
            "MESSAGE_ID={}",
            crate::unitfail::UNIT_FAILURE_RESULT_ID
        ))
        .arg("_COMM=systemd");
    if !cursor_file.exists() {
        cmd.arg("--since=-1d");
    }
    let mut child = cmd
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("journalctl did not start: {e}"))?;
    let found = child.stdout.take().map(entries).unwrap_or_default();
    let _ = child.wait();
    Ok(found)
}

/// Run `journalctl` with `matches` since the cursor in `cursor_file`.
fn read_since(cursor_file: &Path, matches: &[&str]) -> Result<Vec<Map<String, Value>>, String> {
    let mut cmd = Command::new("journalctl");
    cmd.args(["--output=json", "--no-pager", "--quiet"])
        .arg(format!("--cursor-file={}", cursor_file.display()))
        .args(matches);
    if !cursor_file.exists() {
        cmd.arg("--since=-1d");
    }
    let mut child = cmd
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("journalctl did not start: {e}"))?;
    let found = child.stdout.take().map(entries).unwrap_or_default();
    let _ = child.wait();
    Ok(found)
}

/// Out-of-memory kills since the last call: the kernel's OOM killer lines
/// (`kernel.cursor`) and `systemd-oomd` entries (`oomd.cursor`) in `state`.
pub fn new_oom_kills(state: &Path) -> Vec<Map<String, Value>> {
    let mut out = Vec::new();
    let oomd = format!("MESSAGE_ID={}", crate::oom::OOMD_KILL_ID);
    let sources: [(&str, Vec<&str>); 2] = [
        ("oomd.cursor", vec![oomd.as_str(), "_COMM=systemd-oomd"]),
        (
            "kernel.cursor",
            vec!["_TRANSPORT=kernel", "--grep=Out of memory: Killed process"],
        ),
    ];
    for (cursor, matches) in sources {
        match read_since(&state.join(cursor), &matches) {
            Ok(mut found) => out.append(&mut found),
            Err(e) => eprintln!("vilna-reportd: {e}"),
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn json_lines_become_entries_and_junk_is_skipped() {
        let text = "{\"MESSAGE_ID\":\"x\"}\nnot json\n[1]\n{\"A\":\"b\"}\n";
        let found = entries(text.as_bytes());
        assert_eq!(found.len(), 2);
    }

    #[test]
    fn at_most_max_entries_at_once() {
        let text = "{\"A\":\"b\"}\n".repeat(MAX_ENTRIES + 10);
        assert_eq!(entries(text.as_bytes()).len(), MAX_ENTRIES);
    }
}
