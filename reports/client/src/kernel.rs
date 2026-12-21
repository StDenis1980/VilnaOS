// SPDX-License-Identifier: GPL-3.0-or-later
//! A report from the kernel log that `systemd-pstore` saved after a crash
//! (ADR 0018, alpha stage): a kernel panic, an oops, a `BUG:` or a hung task.
//! The machine had no chance to write a core dump or a journal entry, so this
//! is the only trace.
//!
//! Only three things are read from the text: what kind of failure it was
//! (`panic`, `oops`, `bug`, `hung-task`), the kernel version from the
//! "Tainted" line, and the function names (with the module in brackets) of the
//! call trace. Never the panic message itself, the hardware name, process
//! names, addresses, register values or any other line of the log.

use serde_json::{Value, json};
use vilna_reports_protocol::{Crash, CrashWire, Invalid, MAX_FRAMES};

use crate::coredump::Device;

/// What this log says: `panic`, `oops`, `bug` or `hung-task`, if any.
fn failure(text: &str) -> Option<&'static str> {
    let has = |needle: &str| text.lines().any(|l| l.contains(needle));
    if has("Kernel panic - not syncing") {
        Some("panic")
    } else if has("Oops:") || has("Oops ") && has("SMP") {
        Some("oops")
    } else if has("BUG:") {
        Some("bug")
    } else if has("blocked for more than") {
        Some("hung-task")
    } else {
        None
    }
}

/// `6.12.0-1-default` from `... Not tainted 6.12.0-1-default #1 ...` or
/// `Tainted: G W 6.12...`.
fn version(text: &str) -> Option<String> {
    for line in text.lines() {
        let rest = line
            .split_once("Not tainted ")
            .or_else(|| line.split_once(" Tainted: "))
            .map(|(_, r)| r);
        let Some(rest) = rest else { continue };
        let found = rest
            .split_whitespace()
            .find(|t| t.starts_with(|c: char| c.is_ascii_digit()) && t.contains('.'));
        if let Some(v) = found {
            return Some(v.to_owned());
        }
    }
    None
}

/// Frames of the first call trace: ` func+0x1a/0x90 [module]`. A line with
/// ` ? ` is a guess of the unwinder and is skipped.
fn frames(text: &str) -> Vec<Value> {
    let mut out = Vec::new();
    let mut in_trace = false;
    for line in text.lines() {
        if line.contains("Call Trace:") || line.contains("Call trace:") {
            if !out.is_empty() {
                break;
            }
            in_trace = true;
            continue;
        }
        if !in_trace {
            continue;
        }
        // The kernel prefixes lines with `[  12.3] ` and a space-indent.
        let body = line.rsplit_once("] ").map_or(line, |(_, b)| b);
        let mut words = body.split_whitespace();
        let Some(first) = words.next() else {
            if !out.is_empty() {
                break;
            }
            continue;
        };
        if first == "?" {
            continue;
        }
        let Some((name, rest)) = first.split_once("+0x") else {
            if !out.is_empty() {
                break;
            }
            continue;
        };
        let ok = name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
            && name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'.')
            && rest.contains('/');
        if !ok {
            continue;
        }
        let module = words
            .next()
            .and_then(|w| w.strip_prefix('[')?.strip_suffix(']'))
            .filter(|m| {
                m.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
            });
        out.push(match module {
            Some(m) => json!({"function": name, "module": m}),
            None => json!({"function": name, "module": "vmlinux"}),
        });
        if out.len() >= MAX_FRAMES {
            break;
        }
    }
    out
}

/// The report for the text of one saved kernel log, checked by the same
/// rules as on the server. `Ok(None)`: the log holds no failure of the kinds
/// above.
pub fn report(text: &str, device: &Device, id: &str) -> Result<Option<Crash>, Invalid> {
    let Some(reason) = failure(text) else {
        return Ok(None);
    };
    let wire = json!({
        "schema": vilna_reports_protocol::SCHEMA,
        "id": id,
        "program": {"name": "linux", "version": version(text), "packaging": "other"},
        "image": device.image,
        "kind": "kernel",
        "reason": reason,
        "frames": frames(text),
        "locale": device.locale,
        "arch": device.arch,
        "memory_gb": device.memory_gb,
    });
    let wire: CrashWire = serde_json::from_value(wire).map_err(|_| Invalid {
        field: "log",
        why: "could not be read",
    })?;
    Crash::from_wire(wire).map(Some)
}

#[cfg(test)]
mod tests {
    use super::*;

    const ID: &str = "3f2b8c1e-9a4d-4e7f-8b21-0c5d6e7f8a9b";

    const PANIC: &str = "\
Oops#1 Part1
<4>[  412.1] CPU: 2 PID: 1234 Comm: anna-secret-job Not tainted 6.12.0-1-default #1 openSUSE
<4>[  412.1] Hardware name: Acme Anna's Laptop X1/ABC, BIOS 1.2 03/04/2025
<0>[  412.2] Kernel panic - not syncing: Fatal exception in interrupt anna@example.org
<4>[  412.1] Call Trace:
<4>[  412.1]  <TASK>
<4>[  412.1]  dump_stack_lvl+0x5d/0x80
<4>[  412.1]  ? hid_input_report+0x10/0x20
<4>[  412.1]  amdgpu_job_run+0x2a/0x1c0 [amdgpu]
<4>[  412.1]  drm_sched_main+0x1f0/0x4a0 [gpu_sched]
<4>[  412.1]  </TASK>
";

    #[test]
    fn a_panic_gives_kind_version_and_function_names_only() {
        let c = report(PANIC, &Device::default(), ID).unwrap().unwrap();
        assert_eq!(c.kind.as_str(), "kernel");
        assert_eq!(c.reason.as_deref(), Some("panic"));
        assert_eq!(c.version.as_deref(), Some("6.12.0-1-default"));
        let names: Vec<_> = c.frames.iter().filter_map(|f| f.function.clone()).collect();
        assert_eq!(
            names,
            ["dump_stack_lvl", "amdgpu_job_run", "drm_sched_main"]
        );
        let wire = c.to_wire().to_string();
        for secret in ["anna", "Acme", "example.org", "1234"] {
            assert!(!wire.contains(secret), "{secret}");
        }
        assert!(c.title().starts_with("linux: kernel panic"));
    }

    #[test]
    fn a_log_without_a_failure_gives_no_report() {
        let calm = "<6>[ 1.0] Linux version 6.12\n<6>[ 2.0] usb 1-1: new device\n";
        assert_eq!(report(calm, &Device::default(), ID).unwrap(), None);
        // A harmless warning is not a failure.
        let warn = "WARNING: CPU: 1 PID: 5 at foo.c:12\nCall Trace:\n bar+0x1/0x2\n";
        assert_eq!(report(warn, &Device::default(), ID).unwrap(), None);
    }

    #[test]
    fn the_same_failure_has_the_same_signature_across_reboots() {
        let a = report(PANIC, &Device::default(), ID).unwrap().unwrap();
        let later = PANIC.replace("412", "977").replace("1234", "88");
        let b = report(
            &later,
            &Device::default(),
            "4f2b8c1e-9a4d-4e7f-8b21-0c5d6e7f8a9b",
        )
        .unwrap()
        .unwrap();
        assert_eq!(a.signature(), b.signature());
    }

    #[test]
    fn hostile_logs_give_no_panic() {
        let long =
            "Kernel panic - not syncing\nCall Trace:\n".to_owned() + &" a+0x1/0x2\n".repeat(5000);
        let junk = [
            "",
            "\0\0\0",
            "Call Trace:",
            "BUG:\nCall Trace:\n ?+0x/\n +0x1/ [\n",
            long.as_str(),
        ];
        for text in junk {
            let _ = report(text, &Device::default(), ID);
        }
        let c = report(&long, &Device::default(), ID).unwrap().unwrap();
        assert!(c.frames.len() <= MAX_FRAMES);
    }
}
