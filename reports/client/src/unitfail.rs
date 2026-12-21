// SPDX-License-Identifier: GPL-3.0-or-later
//! A report from a "unit failed with a result" journal entry (ADR 0018,
//! alpha stage): a packaged systemd service that exited with an error, timed
//! out, hit its watchdog and so on. Such failures leave no core dump, so
//! without this the tester's broken `gdm`, `gloxi` or `vilna-llm` would
//! never reach us.
//!
//! Only two things are read: the unit's name and systemd's one-word result.
//! Never the message text, the command line, the invocation id or any
//! other field. And only units that ship with the system (a unit file under
//! `/usr/lib/systemd/{system,user}`): a unit the person or an installer wrote
//! themselves can carry a name that says something about them.

use std::path::Path;

use serde_json::{Map, Value, json};
use vilna_reports_protocol::{Crash, CrashWire, Invalid};

use crate::coredump::{Device, Found, OWN_REPORTERS, Skip, field};

/// `SD_MESSAGE_UNIT_FAILURE_RESULT`: written by systemd (PID 1 or the user
/// manager) when a unit ends in failure, with `UNIT_RESULT`.
pub const UNIT_FAILURE_RESULT_ID: &str = "d9b373ed55a64feb8242e02dbe79a49c";

/// Results that are no new failure: a crash with a core dump has its own,
/// better report (the stack); "exec-condition" and "skipped" are not errors.
const NOT_REPORTED: &[&str] = &["core-dump", "exec-condition", "skipped", "success"];

/// The unit file of `unit` (`getty@tty1.service` → `getty@.service`) in the
/// vendor folders under `root`.
fn ships_with_system(root: &Path, unit: &str) -> bool {
    let template = unit.split_once('@').and_then(|(name, rest)| {
        rest.rsplit_once('.')
            .map(|(_, suffix)| format!("{name}@.{suffix}"))
    });
    ["usr/lib/systemd/system", "usr/lib/systemd/user"]
        .iter()
        .any(|dir| {
            let dir = root.join(dir);
            dir.join(unit).is_file() || template.as_ref().is_some_and(|t| dir.join(t).is_file())
        })
}

/// The report for one journal entry. `root` is `/` on a real system.
pub fn report(
    entry: &Map<String, Value>,
    device: &Device,
    id: &str,
    root: &Path,
) -> Result<Found, Skip> {
    if field(entry, "MESSAGE_ID").as_deref() != Some(UNIT_FAILURE_RESULT_ID) {
        return Err(Skip::NotACrash);
    }
    // Written by the service manager itself; the journal sets `_COMM`.
    if field(entry, "_COMM").is_some_and(|c| c != "systemd") {
        return Err(Skip::NotACrash);
    }
    let unit = field(entry, "UNIT")
        .or_else(|| field(entry, "USER_UNIT"))
        .ok_or(Skip::NotACrash)?;
    let result = field(entry, "UNIT_RESULT").ok_or(Skip::NotACrash)?;
    if NOT_REPORTED.contains(&result.as_str()) || !unit.ends_with(".service") {
        return Err(Skip::NotACrash);
    }
    if !ships_with_system(root, &unit) {
        return Err(Skip::NotACrash);
    }
    let name = unit
        .trim_end_matches(".service")
        .split('@')
        .next()
        .unwrap_or_default()
        .to_owned();
    if OWN_REPORTERS.contains(&name.as_str()) {
        return Err(Skip::NotACrash);
    }
    let wire = json!({
        "schema": vilna_reports_protocol::SCHEMA,
        "id": id,
        "program": {"name": name, "packaging": "rpm"},
        "image": device.image,
        "kind": "service",
        "reason": result,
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
    let uid = field(entry, "_UID").and_then(|u| u.trim().parse().ok());
    // A system service is the system's (uid 0 → shown to everybody's
    // window like other system reports, which use `None`).
    let uid = uid.filter(|u| *u >= 1000);
    let when_us = field(entry, "__REALTIME_TIMESTAMP").and_then(|t| t.trim().parse().ok());
    Ok(Found {
        crash,
        uid,
        when_us,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const ID: &str = "3f2b8c1e-9a4d-4e7f-8b21-0c5d6e7f8a9b";

    fn root(units: &[&str]) -> std::path::PathBuf {
        let dir = crate::spool::tests::temp_dir("unitfail");
        let system = dir.join("usr/lib/systemd/system");
        std::fs::create_dir_all(&system).unwrap();
        for u in units {
            std::fs::write(system.join(u), "[Service]\n").unwrap();
        }
        dir
    }

    fn entry(unit: &str, result: &str) -> Map<String, Value> {
        let v = json!({
            "MESSAGE_ID": UNIT_FAILURE_RESULT_ID, "_COMM": "systemd", "_UID": "0",
            "UNIT": unit, "UNIT_RESULT": result,
            "MESSAGE": "gdm.service: Failed with result 'exit-code'. anna@example.org",
            "__REALTIME_TIMESTAMP": "1766300000000000",
        });
        v.as_object().cloned().unwrap_or_default()
    }

    #[test]
    fn a_packaged_service_failure_becomes_a_report_without_message_text() {
        let found = report(
            &entry("gdm.service", "exit-code"),
            &Device::default(),
            ID,
            &root(&["gdm.service"]),
        )
        .unwrap();
        assert_eq!(found.crash.program, "gdm");
        assert_eq!(found.crash.reason.as_deref(), Some("exit-code"));
        assert!(found.crash.title().contains("service failed"));
        assert!(!found.crash.to_wire().to_string().contains("example.org"));
        assert_eq!(found.uid, None);
    }

    #[test]
    fn a_template_instance_is_found_by_its_template_and_loses_its_instance() {
        let found = report(
            &entry("getty@tty1.service", "timeout"),
            &Device::default(),
            ID,
            &root(&["getty@.service"]),
        )
        .unwrap();
        assert_eq!(found.crash.program, "getty");
    }

    #[test]
    fn a_unit_the_system_does_not_ship_is_not_reported() {
        let r = report(
            &entry("backup-anna.service", "exit-code"),
            &Device::default(),
            ID,
            &root(&["gdm.service"]),
        );
        assert_eq!(r, Err(Skip::NotACrash));
    }

    #[test]
    fn core_dumps_and_non_errors_have_no_service_report() {
        for result in ["core-dump", "exec-condition", "skipped"] {
            let r = report(
                &entry("gdm.service", result),
                &Device::default(),
                ID,
                &root(&["gdm.service"]),
            );
            assert_eq!(r, Err(Skip::NotACrash), "{result}");
        }
    }

    #[test]
    fn a_hostile_unit_or_result_gives_no_report_and_no_panic() {
        let units = [
            "../../etc/passwd.service",
            "a b.service",
            ".service",
            "@.service",
        ];
        for unit in units {
            let _ = report(
                &entry(unit, "exit-code"),
                &Device::default(),
                ID,
                &root(&[]),
            );
        }
        let long = "x".repeat(5000);
        let _ = report(
            &entry("gdm.service", &long),
            &Device::default(),
            ID,
            &root(&["gdm.service"]),
        );
    }
}
