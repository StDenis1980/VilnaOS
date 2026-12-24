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

/// A folder or file name of the archive: letters, digits, `-`, `_`, `.`.
fn plain_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 64
        && !name.starts_with('.')
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'))
}

/// A regular file that is not reached through a symbolic link.
fn plain_file(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|m| m.is_file())
}

/// The saved kernel logs under `dir`, as (name for the list, path). The
/// archive of `systemd-pstore` has more than one shape: `<id>/dmesg.txt`,
/// `<id>/<number>/dmesg.txt` (EFI) and flat `dmesg-ramoops-0` (ramoops).
fn logs(dir: &Path) -> std::io::Result<Vec<(String, std::path::PathBuf)>> {
    let mut out = Vec::new();
    for entry in fs::read_dir(dir)?.flatten() {
        let Ok(name) = entry.file_name().into_string() else {
            continue;
        };
        if !plain_name(&name) {
            continue;
        }
        let Ok(kind) = entry.file_type() else {
            continue;
        };
        if kind.is_file() && name.starts_with("dmesg") {
            out.push((name, entry.path()));
        } else if kind.is_dir() {
            let direct = entry.path().join("dmesg.txt");
            if plain_file(&direct) {
                out.push((format!("{name}/dmesg.txt"), direct));
            }
            let Ok(inner) = fs::read_dir(entry.path()) else {
                continue;
            };
            for sub in inner.flatten() {
                let Ok(sub_name) = sub.file_name().into_string() else {
                    continue;
                };
                let file = sub.path().join("dmesg.txt");
                if plain_name(&sub_name)
                    && sub.file_type().is_ok_and(|t| t.is_dir())
                    && plain_file(&file)
                {
                    out.push((format!("{name}/{sub_name}/dmesg.txt"), file));
                }
            }
        }
    }
    Ok(out)
}

/// FNV-1a: the same on every run and every Rust version, unlike `DefaultHasher`.
fn fnv(text: &str) -> u64 {
    text.bytes().fold(0xcbf2_9ce4_8422_2325, |h, b| {
        (h ^ u64::from(b)).wrapping_mul(0x0100_0000_01b3)
    })
}

/// Send each new saved log with `send` (at most `MAX_LOGS`, newest names
/// first) and remember it in `seen_file`. The key is the name plus the hash of
/// what was sent: `dmesg-ramoops-0` is overwritten by the next panic, and the
/// new content is a new log. A log that `send` refuses is not remembered, so
/// the next boot tries again. Returns how many were sent.
pub fn scan(
    dir: &Path,
    seen_file: &Path,
    mut send: impl FnMut(&str) -> Result<(), String>,
) -> Result<usize, String> {
    let mut found = match logs(dir) {
        Ok(f) => f,
        // No folder: nothing was ever saved.
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(0),
        Err(e) => return Err(format!("{}: {e}", dir.display())),
    };
    found.sort();
    found.reverse();
    let mut seen = read_seen(seen_file);
    // Logs that are gone are forgotten, so the list stays as small as the archive.
    let names: BTreeSet<&str> = found.iter().map(|(name, _)| name.as_str()).collect();
    seen.retain(|key| key.split_once('|').is_some_and(|(n, _)| names.contains(n)));
    drop(names);
    let mut sent = 0;
    for (name, path) in found {
        let Ok(text) = tail(&path) else {
            continue;
        };
        let key = format!("{name}|{:016x}", fnv(&text));
        if seen.contains(&key) {
            continue;
        }
        if let Err(e) = send(&text) {
            // Keep what was already forwarded, so it is not sent again.
            if sent > 0 {
                remember(seen_file, &seen)?;
            }
            return Err(e);
        }
        // One key per file: an overwritten log replaces the old one.
        seen.retain(|k| k.split_once('|').is_none_or(|(n, _)| n != name));
        seen.insert(key);
        sent += 1;
        if sent >= MAX_LOGS {
            break;
        }
    }
    if sent > 0 {
        remember(seen_file, &seen)?;
    }
    Ok(sent)
}

/// Write the remembered keys: at most one for each log in the archive.
fn remember(seen_file: &Path, seen: &BTreeSet<String>) -> Result<(), String> {
    let text: String = seen.iter().map(|key| format!("{key}\n")).collect();
    fs::write(seen_file, text).map_err(|e| format!("{}: {e}", seen_file.display()))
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
    fn a_large_archive_is_sent_once_in_full() {
        let root = dir();
        for i in 0..MAX_LOGS * 6 {
            log(&root, &format!("{i:04}"), "Kernel panic - not syncing: x");
        }
        let seen = root.join("seen");
        let mut total = 0;
        for _ in 0..7 {
            total += scan(&root, &seen, |_| Ok(())).unwrap();
        }
        assert_eq!(total, MAX_LOGS * 6);
        assert_eq!(scan(&root, &seen, |_| Ok(())).unwrap(), 0);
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
        let evil = root.join("evil name");
        fs::create_dir_all(&evil).unwrap();
        fs::write(evil.join("dmesg.txt"), "nope").unwrap();
        let mut lens = Vec::new();
        scan(&root, &root.join("seen"), |t| {
            lens.push((t.len(), t.ends_with("END")));
            Ok(())
        })
        .unwrap();
        assert_eq!(lens, [(TAIL_BYTES as usize, true)]);
    }

    #[test]
    fn every_archive_shape_is_found_and_an_overwritten_file_counts_as_new() {
        let root = dir();
        log(&root, "boot1", "Kernel panic - not syncing: a"); // <id>/dmesg.txt
        let efi = root.join("boot2/168");
        fs::create_dir_all(&efi).unwrap();
        fs::write(efi.join("dmesg.txt"), "Kernel panic - not syncing: b").unwrap();
        fs::write(
            root.join("dmesg-ramoops-0"),
            "Kernel panic - not syncing: c",
        )
        .unwrap();
        fs::write(root.join("console-ramoops-0"), "not a dmesg").unwrap();
        let seen = root.join("seen");
        let mut got = Vec::new();
        let n = scan(&root, &seen, |t| {
            got.push(t.to_owned());
            Ok(())
        })
        .unwrap();
        assert_eq!(n, 3, "{got:?}");
        assert_eq!(scan(&root, &seen, |_| Ok(())).unwrap(), 0);
        // The next panic overwrites the same file name.
        fs::write(
            root.join("dmesg-ramoops-0"),
            "Kernel panic - not syncing: d",
        )
        .unwrap();
        assert_eq!(scan(&root, &seen, |_| Ok(())).unwrap(), 1);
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
