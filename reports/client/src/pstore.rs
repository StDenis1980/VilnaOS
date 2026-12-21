// SPDX-License-Identifier: GPL-3.0-or-later
//! `vilna-reportd pstore`: hand the kernel logs that `systemd-pstore` saved
//! after a panic to the running `vilna-reportd` (ADR 0018, alpha stage).
//!
//! `systemd-pstore` moves what the kernel left in the persistent store
//! (`/sys/fs/pstore`) to `/var/lib/systemd/pstore/<boot id>/dmesg.txt`, readable
//! by root only. This runs once per boot as root in a small unit
//! (`vilna-reportd-pstore.service`), sends the end of each new log over the
//! control socket and remembers which it sent. The service that parses,
//! scrubs and keeps the reports is the unprivileged one: this side reads and
//! forwards, nothing else. Nothing is deleted.

use std::collections::BTreeSet;
use std::fs;
use std::io::{Read, Seek, SeekFrom};
use std::path::Path;

/// The end of a log is where the failure is; the rest is not read.
pub const TAIL_BYTES: u64 = 64 * 1024;
/// At most this many saved logs are looked at in one run.
pub const MAX_LOGS: usize = 20;

/// The last `TAIL_BYTES` of a file, as text (invalid UTF-8 replaced).
fn tail(path: &Path) -> std::io::Result<String> {
    let mut file = fs::File::open(path)?;
    if !file.metadata()?.is_file() {
        return Err(std::io::Error::other("not a regular file"));
    }
    let len = file.metadata()?.len();
    file.seek(SeekFrom::Start(len.saturating_sub(TAIL_BYTES)))?;
    let mut bytes = Vec::new();
    file.take(TAIL_BYTES).read_to_end(&mut bytes)?;
    Ok(String::from_utf8_lossy(&bytes).into_owned())
}

fn read_seen(path: &Path) -> BTreeSet<String> {
    fs::read_to_string(path)
        .map(|t| t.lines().map(str::to_owned).collect())
        .unwrap_or_default()
}

/// A saved-log folder name is a boot time or id: letters, digits, `-`, `_`.
fn plain_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 64
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

/// Send each new `<dir>/<name>/dmesg.txt` with `send`, newest folders first
/// (at most `MAX_LOGS`), and remember the names in `seen_file`. A log that
/// `send` refuses is not remembered, so the next boot tries again. Returns
/// how many were sent.
pub fn scan(
    dir: &Path,
    seen_file: &Path,
    mut send: impl FnMut(&str) -> Result<(), String>,
) -> Result<usize, String> {
    let entries = match fs::read_dir(dir) {
        Ok(e) => e,
        // No folder: nothing was ever saved.
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(0),
        Err(e) => return Err(format!("{}: {e}", dir.display())),
    };
    let mut names: Vec<String> = entries
        .flatten()
        .filter(|e| e.file_type().is_ok_and(|t| t.is_dir()))
        .filter_map(|e| e.file_name().into_string().ok())
        .filter(|n| plain_name(n))
        .collect();
    names.sort();
    names.reverse();
    names.truncate(MAX_LOGS);
    let mut seen = read_seen(seen_file);
    let mut sent = 0;
    for name in names {
        if seen.contains(&name) {
            continue;
        }
        let Ok(text) = tail(&dir.join(&name).join("dmesg.txt")) else {
            continue; // no dmesg in this folder (another kind of record)
        };
        send(&text)?;
        seen.insert(name);
        sent += 1;
    }
    if sent > 0 {
        // Names of the last runs only: the folder is bounded, so is this.
        let keep: Vec<&String> = seen.iter().rev().take(MAX_LOGS * 5).collect();
        let text = keep
            .iter()
            .map(|s| s.as_str())
            .collect::<Vec<_>>()
            .join("\n")
            + "\n";
        fs::write(seen_file, text).map_err(|e| format!("{}: {e}", seen_file.display()))?;
    }
    Ok(sent)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dir() -> std::path::PathBuf {
        crate::spool::tests::temp_dir("pstore")
    }

    fn log(root: &Path, name: &str, text: &str) {
        let d = root.join(name);
        fs::create_dir_all(&d).unwrap();
        fs::write(d.join("dmesg.txt"), text).unwrap();
    }

    #[test]
    fn each_log_is_sent_once_across_runs() {
        let root = dir();
        log(&root, "1766300000", "Kernel panic - not syncing: a");
        log(&root, "1766400000", "Kernel panic - not syncing: b");
        let seen = root.join("seen");
        let mut got = Vec::new();
        let n = scan(&root, &seen, |t| {
            got.push(t.to_owned());
            Ok(())
        })
        .unwrap();
        assert_eq!(n, 2);
        assert!(got[0].ends_with(": b"), "newest first");
        assert_eq!(scan(&root, &seen, |_| Ok(())).unwrap(), 0);
        log(&root, "1766500000", "Kernel panic - not syncing: c");
        assert_eq!(scan(&root, &seen, |_| Ok(())).unwrap(), 1);
    }

    #[test]
    fn a_refused_log_is_tried_again_next_time() {
        let root = dir();
        log(&root, "1", "x");
        let seen = root.join("seen");
        assert!(scan(&root, &seen, |_| Err("no daemon".into())).is_err());
        assert_eq!(scan(&root, &seen, |_| Ok(())).unwrap(), 1);
    }

    #[test]
    fn only_the_end_of_a_big_log_is_read_and_odd_names_are_skipped() {
        let root = dir();
        let big = format!("{}END", "x".repeat(300_000));
        log(&root, "2", &big);
        log(&root, "../evil name", "nope");
        let mut lens = Vec::new();
        scan(&root, &root.join("seen"), |t| {
            lens.push((t.len(), t.ends_with("END")));
            Ok(())
        })
        .unwrap();
        assert_eq!(lens, [(TAIL_BYTES as usize, true)]);
    }

    #[test]
    fn no_folder_is_no_logs() {
        let root = dir();
        assert_eq!(
            scan(&root.join("none"), &root.join("seen"), |_| Ok(())).unwrap(),
            0
        );
    }
}
