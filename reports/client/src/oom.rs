// SPDX-License-Identifier: GPL-3.0-or-later
//! A report from an out-of-memory kill found in the journal (ADR 0018,
//! alpha stage): the kernel's OOM killer (`Out of memory: Killed process 42
//! (name)`) or `systemd-oomd` ("killed one or more processes in unit X").
//! Low memory is the most likely trouble on the 8 GB machines of the alpha,
//! and such a kill leaves no core dump.
//!
//! Only the program's name is read: the process name between the brackets of
//! the kernel line, or the unit name of the oomd entry (a packaged service,
//! or an `app-…` scope that names an application). Never the rest of the
//! message, the process id, sizes or other fields.

use std::path::Path;

use serde_json::{Map, Value, json};
use vilna_reports_protocol::{Crash, CrashWire, Invalid};

use crate::coredump::{Device, Found, OWN_REPORTERS, Skip, absent_or, field};

/// `SD_MESSAGE_UNIT_OOMD_KILL`: written by `systemd-oomd`, field `UNIT`.
pub const OOMD_KILL_ID: &str = "d989611b15e44c9dbf31e3c81256e4ed";

/// The name in `Out of memory: Killed process 4242 (firefox) total-vm:…`.
fn kernel_victim(message: &str) -> Option<String> {
    // Only the kernel's own wording, from the start of the line.
    let rest = message.strip_prefix("Out of memory: Killed process ")?;
    let (pid, rest) = rest.split_once(" (")?;
    if pid.is_empty() || !pid.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let name = rest.split_once(") ")?.0;
    Some(name.to_owned())
}

/// `app-gnome-firefox-1234.scope` → `firefox`;
/// `app-flatpak-org.mozilla.firefox-1234.scope` → `org.mozilla.firefox`.
fn app_of_scope(unit: &str) -> Option<String> {
    let rest = unit.strip_prefix("app-")?.strip_suffix(".scope")?;
    let (rest, number) = rest.rsplit_once('-')?;
    if number.is_empty() || !number.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let name = rest
        .strip_prefix("flatpak-")
        .or_else(|| rest.strip_prefix("gnome-"))
        .or_else(|| rest.strip_prefix("kde-"))
        .unwrap_or(rest);
    // A launcher may add its own instance id after the name (`name@abc`).
    Some(name.split('@').next().unwrap_or_default().to_owned())
}

fn ships_with_system(root: &Path, unit: &str) -> bool {
    ["usr/lib/systemd/system", "usr/lib/systemd/user"]
        .iter()
        .any(|dir| root.join(dir).join(unit).is_file())
}

/// Who was killed and how, from one journal entry.
fn victim(entry: &Map<String, Value>, root: &Path) -> Option<(String, &'static str)> {
    if field(entry, "MESSAGE_ID").as_deref() == Some(OOMD_KILL_ID) {
        if !absent_or(entry, "_COMM", "systemd-oomd") {
            return None;
        }
        let unit = field(entry, "UNIT").or_else(|| field(entry, "USER_UNIT"))?;
        // A unit name is never a path.
        if unit.contains('/') {
            return None;
        }
        let name = if unit.ends_with(".scope") {
            app_of_scope(&unit)?
        } else if unit.ends_with(".service") && ships_with_system(root, &unit) {
            unit.trim_end_matches(".service").to_owned()
        } else {
            return None;
        };
        return Some((name, "oomd-kill"));
    }
    // The kernel's own line: the journal sets the transport, not the writer.
    if field(entry, "_TRANSPORT").as_deref() == Some("kernel") {
        let message = field(entry, "MESSAGE")?;
        return Some((kernel_victim(&message)?, "oom-kill"));
    }
    None
}

/// The report for one journal entry. `root` is `/` on a real system.
pub fn report(
    entry: &Map<String, Value>,
    device: &Device,
    id: &str,
    root: &Path,
) -> Result<Found, Skip> {
    let (name, reason) = victim(entry, root).ok_or(Skip::NotACrash)?;
    if OWN_REPORTERS.contains(&name.as_str()) {
        return Err(Skip::OwnReporter(name));
    }
    let wire = json!({
        "schema": vilna_reports_protocol::SCHEMA,
        "id": id,
        "program": {"name": name, "packaging": "other"},
        "image": device.image,
        "kind": "oom",
        "reason": reason,
        "locale": device.locale,
        "arch": device.arch,
        "memory_gb": device.memory_gb,
    });
    let wire: CrashWire = serde_json::from_value(wire).map_err(|_| {
        Skip::Invalid(Invalid {
            field: "entry",
            why: "could not be read",
        })
    })?;
    let crash = Crash::from_wire(wire).map_err(Skip::Invalid)?;
    let when_us = field(entry, "__REALTIME_TIMESTAMP").and_then(|t| t.trim().parse().ok());
    // The kill is the system's business: it is shown to everybody's window.
    Ok(Found {
        crash,
        uid: None,
        when_us,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const ID: &str = "3f2b8c1e-9a4d-4e7f-8b21-0c5d6e7f8a9b";

    fn root() -> std::path::PathBuf {
        let dir = crate::spool::tests::temp_dir("oom");
        let system = dir.join("usr/lib/systemd/system");
        std::fs::create_dir_all(&system).unwrap();
        std::fs::write(system.join("vilna-llm.service"), "[Service]\n").unwrap();
        dir
    }

    fn entry(v: Value) -> Map<String, Value> {
        v.as_object().cloned().unwrap_or_default()
    }

    #[test]
    fn the_kernel_line_gives_the_program_name_and_nothing_else() {
        let e = entry(json!({
            "_TRANSPORT": "kernel",
            "MESSAGE": "Out of memory: Killed process 4242 (llama-server) total-vm:9999kB, anon-rss:1kB, UID:1000 pgtables:5kB oom_score_adj:200 anna@example.org"
        }));
        let f = report(&e, &Device::default(), ID, &root()).unwrap();
        assert_eq!(f.crash.program, "llama-server");
        assert_eq!(f.crash.reason.as_deref(), Some("oom-kill"));
        assert!(!f.crash.to_wire().to_string().contains("example.org"));
        assert!(f.crash.title().contains("out of memory"));
    }

    #[test]
    fn a_line_that_only_looks_like_the_kernels_is_no_report() {
        let e = entry(json!({
            "_TRANSPORT": "journal",
            "MESSAGE": "Out of memory: Killed process 1 (init) total-vm:1kB, x"
        }));
        assert_eq!(
            report(&e, &Device::default(), ID, &root()),
            Err(Skip::NotACrash)
        );
    }

    #[test]
    fn oomd_names_a_packaged_service_or_an_application_scope() {
        let svc = entry(json!({"MESSAGE_ID": OOMD_KILL_ID, "UNIT": "vilna-llm.service"}));
        let f = report(&svc, &Device::default(), ID, &root()).unwrap();
        assert_eq!(f.crash.program, "vilna-llm");
        assert_eq!(f.crash.reason.as_deref(), Some("oomd-kill"));
        let scope = entry(
            json!({"MESSAGE_ID": OOMD_KILL_ID, "USER_UNIT": "app-flatpak-org.mozilla.firefox-4711.scope"}),
        );
        let f = report(&scope, &Device::default(), ID, &root()).unwrap();
        assert_eq!(f.crash.program, "org.mozilla.firefox");
    }

    #[test]
    fn oomd_units_that_name_a_session_or_a_custom_service_are_not_reported() {
        for unit in [
            "session-3.scope",
            "backup-anna.service",
            "app-.scope",
            "app-x.scope",
        ] {
            let e = entry(json!({"MESSAGE_ID": OOMD_KILL_ID, "UNIT": unit}));
            assert!(
                report(&e, &Device::default(), ID, &root()).is_err(),
                "{unit}"
            );
        }
    }

    #[test]
    fn hostile_kernel_lines_give_no_panic() {
        let long = format!("Out of memory: Killed process 1 ({}) x", "é".repeat(4000));
        for m in [
            "Out of memory: Killed process ",
            "Out of memory: Killed process 1 (",
            "Out of memory: Killed process 1 () x",
            "Out of memory: Killed process 1 (a b\nc) x",
            long.as_str(),
        ] {
            let e = entry(json!({"_TRANSPORT": "kernel", "MESSAGE": m}));
            let _ = report(&e, &Device::default(), ID, &root());
        }
    }
}
