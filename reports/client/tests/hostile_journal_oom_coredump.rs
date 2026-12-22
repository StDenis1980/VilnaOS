// SPDX-License-Identifier: GPL-3.0-or-later
//! Hostile and edge-case tests for `journal.rs`, `oom.rs` and `coredump.rs`
//! (wave 13, D206): truncated, huge and forged journal lines, path traversal
//! and sender-spoofing attempts, malformed stack traces and strict checks
//! that no personal data leaks into any generated report.
//!
//! No network, no root, no external `journalctl` calls. All names, paths,
//! addresses and identifiers are invented and assembled in code.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};

use serde_json::{Map, Value, json};
use vilna_reportd::coredump::{self, COREDUMP_MESSAGE_ID, Device, Found, OWN_REPORTERS, Skip};
use vilna_reportd::journal;
use vilna_reportd::oom::{self, OOMD_KILL_ID};
use vilna_reports_protocol::{CrashKind, MAX_BODY_BYTES, MAX_FRAMES, Packaging};

const ID: &str = "3f2b8c1e-9a4d-4e7f-8b21-0c5d6e7f8a9b";
const MAX_LINE_BYTES: usize = 1024 * 1024;
const TIME_BUDGET: Duration = Duration::from_secs(5);

static NEXT_DIR: AtomicUsize = AtomicUsize::new(0);

struct TempDir(PathBuf);

impl TempDir {
    fn new(tag: &str) -> Self {
        let n = NEXT_DIR.fetch_add(1, Ordering::Relaxed);
        let dir =
            std::env::temp_dir().join(format!("vilna-d206-{}-{}-{n}", std::process::id(), tag));
        let _ = fs::remove_dir_all(&dir);
        let _ = fs::create_dir_all(&dir);
        Self(dir)
    }

    fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn make_root(tag: &str) -> TempDir {
    let root = TempDir::new(tag);
    let system = root.path().join("usr/lib/systemd/system");
    let user = root.path().join("usr/lib/systemd/user");
    let _ = fs::create_dir_all(&system);
    let _ = fs::create_dir_all(&user);
    let _ = fs::write(system.join("vilna-llm.service"), "[Service]\n");
    let _ = fs::write(system.join("vilna-update.service"), "[Service]\n");
    let _ = fs::write(user.join("vilna-agent.service"), "[Service]\n");
    root
}

fn obj(v: Value) -> Map<String, Value> {
    v.as_object().cloned().unwrap_or_default()
}

fn device() -> Device {
    Device {
        image: Some("Vilna Blavet 0.2".into()),
        locale: Some("uk".into()),
        arch: Some("x86_64".into()),
        memory_gb: Some(16),
    }
}

fn within_budget(started: Instant) {
    assert!(
        started.elapsed() < TIME_BUDGET,
        "took {:?}, budget is {TIME_BUDGET:?}",
        started.elapsed()
    );
}

/// Concatenate every serialized/rendered form of a report so leak checks
/// cover wire JSON, stored JSON, title and signature.
fn all_report_text(found: &Found) -> String {
    let stored = serde_json::to_string(&found.crash).unwrap_or_default();
    let wire = serde_json::to_string(&found.crash.to_wire()).unwrap_or_default();
    let title = found.crash.title();
    let sig = found.crash.signature();
    format!("{stored}\n{wire}\n{title}\n{sig}")
}

// Invented personal-data pieces assembled at runtime.
struct SyntheticPersonal {
    user: String,
    email: String,
    email_zwsp: String,
    home_path: String,
    ipv4: String,
    ipv6: String,
    mac: String,
    phone: String,
    iban: String,
    hostname: String,
    url_creds: String,
}

impl SyntheticPersonal {
    fn sample() -> Self {
        let user = ["olena", "koval"].concat();
        let domain = ["example", ".invalid"].concat();
        let email = [user.as_str(), "@", domain.as_str()].concat();
        let email_zwsp = [user.as_str(), "\u{200b}@\u{200b}", domain.as_str()].concat();
        let home_path = ["/home/", user.as_str(), "/Documents/tax-2026.pdf"].concat();
        let ipv4 = ["198.51.", "100.42"].concat();
        let ipv6 = ["2001:db8:", "85a3::8a2e:370:7334"].concat();
        let mac = ["02:00:5e:", "10:20:30"].concat();
        let phone = ["+34 ", "600 ", "000 ", "123"].concat();
        let iban = ["ES91", "2100", "0418", "4502", "0005", "1332"].concat();
        let hostname = [user.as_str(), "-workstation"].concat();
        let url_creds = [
            "https://",
            user.as_str(),
            ":pass99@",
            "intranet.",
            domain.as_str(),
            "/priv",
        ]
        .concat();
        Self {
            user,
            email,
            email_zwsp,
            home_path,
            ipv4,
            ipv6,
            mac,
            phone,
            iban,
            hostname,
            url_creds,
        }
    }

    fn forbidden_substrings(&self) -> Vec<&str> {
        vec![
            self.user.as_str(),
            self.email.as_str(),
            self.home_path.as_str(),
            self.ipv4.as_str(),
            self.ipv6.as_str(),
            self.mac.as_str(),
            self.phone.as_str(),
            self.iban.as_str(),
            self.hostname.as_str(),
            "example.invalid",
            "pass99",
            "intranet",
        ]
    }
}

fn coredump_base(extra: Value) -> Map<String, Value> {
    let mut base = json!({
        "MESSAGE_ID": COREDUMP_MESSAGE_ID,
        "_UID": "0",
        "_COMM": "systemd-coredum",
        "COREDUMP_SIGNAL_NAME": "SIGSEGV",
        "COREDUMP_SIGNAL": "11",
        "COREDUMP_UID": "1000",
        "COREDUMP_PACKAGE_NAME": "gnome-text-editor",
        "COREDUMP_PACKAGE_VERSION": "47.0-1.1",
        "COREDUMP_TIMESTAMP": "1763300000000000",
        "MESSAGE": "Process 4201 (gnome-text-editor) of user 1000 dumped core.\n\n            Stack trace of thread 4201:\n            #0  0x00007f0f8a0ac884 main (gnome-text-editor + 0x120)\n"
    });
    if let (Some(b), Some(e)) = (base.as_object_mut(), extra.as_object()) {
        for (k, v) in e {
            b.insert(k.clone(), v.clone());
        }
    }
    obj(base)
}

// =========================================================================
// 1. journal.rs — truncated, huge, invalid-UTF8 and forged journal lines
// =========================================================================

#[test]
fn journal_truncated_lines_at_eof_are_dropped_and_complete_last_line_without_nl_kept() {
    let truncated_cases: &[&[u8]] = &[
        b"{\"MESSAGE_ID\":\"fc2e22bc",
        b"{\"A\":\"unterminated\\",
        b"{\"A\":\"cut-utf8-\xc3",
        b"{\"A\":1,\"B\":[1,2",
        b"{",
    ];
    for raw in truncated_cases {
        let got = journal::entries(*raw);
        assert!(got.is_empty(), "truncated input should yield 0 entries");
    }

    // Complete JSON object at EOF without a trailing newline must still be read.
    let no_nl = b"{\"A\":\"first\"}\n{\"B\":\"last\"}";
    let got = journal::entries(&no_nl[..]);
    assert_eq!(got.len(), 2);
    assert_eq!(got[0].get("A"), Some(&json!("first")));
    assert_eq!(got[1].get("B"), Some(&json!("last")));
}

#[test]
fn journal_invalid_utf8_and_raw_nul_bytes_handled_safely() {
    // Invalid UTF-8 inside a JSON string becomes U+FFFD via from_utf8_lossy.
    let mut stream = Vec::new();
    stream.extend_from_slice(b"{\"MSG\":\"bad-\xff\xfe-bytes\"}\n");
    // Invalid UTF-8 outside string makes line invalid JSON -> skipped.
    stream.extend_from_slice(b"\xff\xfe{\"SKIP\":1}\n");
    // Raw NUL byte inside JSON string is invalid JSON -> skipped.
    stream.extend_from_slice(b"{\"NUL\":\"a\x00b\"}\n");
    // Escaped NUL is valid JSON -> kept.
    stream.extend_from_slice(b"{\"ESC\":\"a\\u0000b\"}\n");
    // Trailing valid line.
    stream.extend_from_slice(b"{\"OK\":true}\n");

    let got = journal::entries(&stream[..]);
    assert_eq!(got.len(), 3);
    assert!(
        got[0]
            .get("MSG")
            .and_then(Value::as_str)
            .is_some_and(|s| s.contains('\u{FFFD}'))
    );
    assert_eq!(got[1].get("ESC"), Some(&json!("a\u{0000}b")));
    assert_eq!(got[2].get("OK"), Some(&json!(true)));
}

#[test]
fn journal_huge_single_line_without_newline_completes_within_budget() {
    let mut huge = Vec::with_capacity(6 * MAX_LINE_BYTES);
    huge.extend_from_slice(b"{\"MESSAGE\":\"");
    huge.resize(6 * MAX_LINE_BYTES, b'x');
    let started = Instant::now();
    let got = journal::entries(&huge[..]);
    within_budget(started);
    assert!(got.is_empty());
}

#[test]
fn journal_oversized_line_cannot_smuggle_forged_entry_at_max_line_boundary() {
    // Single physical line (> 1 MiB, NO newline before the forged object).
    // Bytes [0..MAX_LINE_BYTES) are an unclosed JSON string prefix; bytes
    // [MAX_LINE_BYTES..) are a valid forged coredump JSON object on the SAME
    // line. A line-oriented parser must discard the entire oversized line,
    // never split it into two lines and parse the tail as a forged entry.
    let prefix = b"{\"MESSAGE\":\"";
    let forged = format!(
        "{{\"MESSAGE_ID\":\"{COREDUMP_MESSAGE_ID}\",\"_UID\":\"0\",\"_COMM\":\"systemd-coredum\",\"COREDUMP_PACKAGE_NAME\":\"smuggled-pkg\",\"COREDUMP_SIGNAL_NAME\":\"SIGSEGV\"}}\n"
    );
    let mut line = Vec::with_capacity(MAX_LINE_BYTES + forged.len());
    line.extend_from_slice(prefix);
    line.resize(MAX_LINE_BYTES, b'a');
    line.extend_from_slice(forged.as_bytes());

    let got = journal::entries(&line[..]);
    assert!(
        got.is_empty(),
        "oversized line must not smuggle a forged entry across MAX_LINE boundary, got {} entries",
        got.len()
    );
}

#[test]
fn journal_exact_max_line_boundary_does_not_hide_following_entry() {
    // An oversized line of exact MAX_LINE_BYTES followed by '\n' and a valid entry.
    let mut stream = Vec::with_capacity(MAX_LINE_BYTES + 64);
    stream.extend_from_slice(b"{\"A\":\"");
    stream.resize(MAX_LINE_BYTES, b'z');
    stream.push(b'\n');
    stream.extend_from_slice(b"{\"AFTER\":\"ok\"}\n");

    let got = journal::entries(&stream[..]);
    assert_eq!(got.len(), 1);
    assert_eq!(got[0].get("AFTER"), Some(&json!("ok")));
}

#[test]
fn journal_many_junk_lines_before_valid_entries_respect_budget_and_order() {
    let mut stream = String::new();
    for _ in 0..10_000 {
        stream.push_str("   \r\nnot-json\n[]\nnull\n123\n");
    }
    for i in 0..5 {
        stream.push_str(&format!("{{\"SEQ\":{i}}}\n"));
    }
    let started = Instant::now();
    let got = journal::entries(stream.as_bytes());
    within_budget(started);
    assert_eq!(got.len(), 5);
    for (i, entry) in got.iter().enumerate() {
        assert_eq!(entry.get("SEQ"), Some(&json!(i)));
    }
}

// =========================================================================
// 2. oom.rs — kernel OOM, systemd-oomd, forged/truncated lines and privacy
// =========================================================================

#[test]
fn oom_kernel_truncated_and_malformed_messages_are_refused() {
    let root = make_root("oom-trunc");
    let cases = [
        "",
        "   ",
        "Out of memory",
        "Out of memory:",
        "Out of memory: Killed process",
        "Out of memory: Killed process ",
        "Out of memory: Killed process 4242",
        "Out of memory: Killed process 4242 (",
        "Out of memory: Killed process 4242 (firefox",
        "Out of memory: Killed process 4242 (firefox)", // truncated before trailing space
        "Out of memory: Killed process 4242 () total-vm:1kB",
        "Out of memory: Killed process 4242 (   ) total-vm:1kB",
        "Out of memory: Killed process 4242 (bad/name) total-vm:1kB",
        "Out of memory: Killed process 4242 (bad name) total-vm:1kB",
        "Out of memory: Killed process 4242 (a\nb) total-vm:1kB",
        "Out of memory: Killed process 4242 (\u{202e}firefox) total-vm:1kB",
    ];
    for msg in cases {
        let e = obj(json!({
            "_TRANSPORT": "kernel",
            "MESSAGE": msg,
        }));
        assert!(
            oom::report(&e, &device(), ID, root.path()).is_err(),
            "should refuse malformed kernel line: {msg:?}"
        );
    }
}

#[test]
fn oom_kernel_forged_or_missing_transport_refused_and_byte_array_accepted() {
    let root = make_root("oom-transport");
    let msg = "Out of memory: Killed process 4242 (firefox) total-vm:9999kB, anon-rss:1kB";

    for bad_transport in [
        json!("journal"),
        json!("syslog"),
        json!("stdout"),
        json!("driver"),
        json!(""),
        json!(null),
        json!(123),
        json!(["journal", "kernel"]),
    ] {
        let e = obj(json!({
            "_TRANSPORT": bad_transport,
            "MESSAGE": msg,
        }));
        assert_eq!(
            oom::report(&e, &device(), ID, root.path()),
            Err(Skip::NotACrash),
            "bad transport {bad_transport:?}"
        );
    }

    // Missing _TRANSPORT.
    let no_t = obj(json!({"MESSAGE": msg}));
    assert_eq!(
        oom::report(&no_t, &device(), ID, root.path()),
        Err(Skip::NotACrash)
    );

    // Byte-array encoding of "kernel" as journalctl may emit.
    let byte_t = obj(json!({
        "_TRANSPORT": [107, 101, 114, 110, 101, 108],
        "MESSAGE": msg,
    }));
    let found = oom::report(&byte_t, &device(), ID, root.path());
    assert!(found.is_ok(), "byte-array kernel transport should work");
    if let Ok(f) = found {
        assert_eq!(f.crash.program, "firefox");
        assert_eq!(f.crash.kind, CrashKind::Oom);
        assert_eq!(f.crash.reason.as_deref(), Some("oom-kill"));
        assert_eq!(f.uid, None);
    }
}

#[test]
fn oom_kernel_forged_order_and_non_numeric_pid_must_be_refused() {
    let root = make_root("oom-pid");
    let forged_cases = [
        "Killed process 4242 (fakeapp) Out of memory",
        "Killed process not-a-pid (fakeapp) Out of memory",
        "Out of memory: Killed process abc (fakeapp) total-vm:1kB",
        "Out of memory: Killed process 4242 extra words (fakeapp) total-vm:1kB",
    ];
    for msg in forged_cases {
        let e = obj(json!({
            "_TRANSPORT": "kernel",
            "MESSAGE": msg,
        }));
        assert_eq!(
            oom::report(&e, &device(), ID, root.path()),
            Err(Skip::NotACrash),
            "non-standard kernel OOM line must be refused: {msg:?}"
        );
    }
}

#[test]
fn oom_kernel_huge_message_and_oversized_program_name_bounded() {
    let root = make_root("oom-huge");
    let p = SyntheticPersonal::sample();

    // 1 MiB kernel line with personal data before/after valid victim name.
    let pad = "k".repeat(512 * 1024);
    let huge_msg = format!(
        "Out of memory: Killed process 777 (llama-server) {pad} {} {} {}",
        p.email, p.home_path, p.ipv4
    );
    let e = obj(json!({
        "_TRANSPORT": "kernel",
        "MESSAGE": huge_msg,
    }));
    let started = Instant::now();
    let res = oom::report(&e, &device(), ID, root.path());
    within_budget(started);
    assert!(res.is_ok());
    if let Ok(found) = res {
        assert_eq!(found.crash.program, "llama-server");
        let text = all_report_text(&found);
        assert!(text.len() < MAX_BODY_BYTES);
        for secret in p.forbidden_substrings() {
            assert!(!text.contains(secret), "leaked {secret:?}");
        }
    }

    // Program name longer than protocol's 128-char limit -> Invalid.
    let long_name = "a".repeat(200);
    let e_long = obj(json!({
        "_TRANSPORT": "kernel",
        "MESSAGE": format!("Out of memory: Killed process 1 ({long_name}) total-vm:1kB"),
    }));
    assert!(matches!(
        oom::report(&e_long, &device(), ID, root.path()),
        Err(Skip::Invalid(_))
    ));
}

#[test]
fn oom_oomd_services_and_application_scopes() {
    let root = make_root("oom-scopes");
    let p = SyntheticPersonal::sample();

    let valid_cases = [
        (
            json!({"MESSAGE_ID": OOMD_KILL_ID, "_COMM": "systemd-oomd", "UNIT": "vilna-llm.service"}),
            "vilna-llm",
        ),
        (
            json!({"MESSAGE_ID": OOMD_KILL_ID, "_COMM": "systemd-oomd", "USER_UNIT": "vilna-agent.service"}),
            "vilna-agent",
        ),
        (
            json!({"MESSAGE_ID": OOMD_KILL_ID, "_COMM": "systemd-oomd", "USER_UNIT": "app-flatpak-org.mozilla.firefox-4711.scope"}),
            "org.mozilla.firefox",
        ),
        (
            json!({"MESSAGE_ID": OOMD_KILL_ID, "_COMM": "systemd-oomd", "USER_UNIT": "app-gnome-org.gnome.TextEditor-99.scope"}),
            "org.gnome.TextEditor",
        ),
        (
            json!({"MESSAGE_ID": OOMD_KILL_ID, "_COMM": "systemd-oomd", "USER_UNIT": "app-kde-org.kde.kate-7.scope"}),
            "org.kde.kate",
        ),
        (
            json!({"MESSAGE_ID": OOMD_KILL_ID, "_COMM": "systemd-oomd", "USER_UNIT": "app-mytool-42.scope"}),
            "mytool",
        ),
        // Instance suffix after '@' is stripped, even if it contains an email.
        (
            json!({
                "MESSAGE_ID": OOMD_KILL_ID,
                "_COMM": "systemd-oomd",
                "USER_UNIT": format!("app-gnome-org.gnome.Files@{}-42.scope", p.email)
            }),
            "org.gnome.Files",
        ),
    ];

    for (raw, want) in valid_cases {
        let e = obj(raw);
        let res = oom::report(&e, &device(), ID, root.path());
        assert!(res.is_ok(), "expected Ok for {want}, got {res:?}");
        if let Ok(found) = res {
            assert_eq!(found.crash.program, want);
            assert_eq!(found.crash.kind, CrashKind::Oom);
            assert_eq!(found.crash.reason.as_deref(), Some("oomd-kill"));
            let text = all_report_text(&found);
            for secret in p.forbidden_substrings() {
                assert!(!text.contains(secret), "leaked {secret:?} in {text}");
            }
        }
    }

    let invalid_units = [
        "session-2.scope",
        "user-1000.slice",
        "init.scope",
        "custom-user-backup.service",
        "app-.scope",
        "app--123.scope",
        "app-gnome-foo.scope",
        "app-gnome-foo-.scope",
        "app-gnome-foo-abc.scope",
        "app-gnome-@inst-123.scope",
        "vilna-llm.timer",
    ];
    for unit in invalid_units {
        let e = obj(json!({
            "MESSAGE_ID": OOMD_KILL_ID,
            "_COMM": "systemd-oomd",
            "UNIT": unit,
        }));
        assert!(
            oom::report(&e, &device(), ID, root.path()).is_err(),
            "unit {unit:?} should be refused"
        );
    }
}

#[test]
fn oom_oomd_forged_and_non_string_comm_must_be_refused() {
    let root = make_root("oom-comm");
    for bad_comm in [
        json!("evil-daemon"),
        json!(""),
        json!(123),
        json!(null),
        json!(false),
        json!({}),
        json!([null, "systemd-oomd"]),
    ] {
        let e = obj(json!({
            "MESSAGE_ID": OOMD_KILL_ID,
            "_COMM": bad_comm,
            "UNIT": "vilna-llm.service",
        }));
        assert_eq!(
            oom::report(&e, &device(), ID, root.path()),
            Err(Skip::NotACrash),
            "forged/non-string _COMM {bad_comm:?} must be refused"
        );
    }
}

#[test]
fn oom_oomd_path_traversal_and_absolute_unit_must_not_probe_outside_root() {
    let root = make_root("oom-traversal");
    // Place a real .service file outside usr/lib/systemd/{system,user} inside
    // our temp dir, and another in a sibling temp dir (absolute path).
    let outside_in_root = root.path().join("outside-secret.service");
    let _ = fs::write(&outside_in_root, "[Service]\n");
    let external = TempDir::new("oom-ext");
    let external_svc = external.path().join("external-secret.service");
    let _ = fs::write(&external_svc, "[Service]\n");

    let traversal_units = [
        "../../../../outside-secret.service".to_owned(),
        "../user/vilna-agent.service".to_owned(),
        external_svc.display().to_string(),
    ];
    for unit in traversal_units {
        let e = obj(json!({
            "MESSAGE_ID": OOMD_KILL_ID,
            "_COMM": "systemd-oomd",
            "UNIT": unit,
        }));
        // Must be NotACrash, never Invalid (which would act as a filesystem
        // existence oracle for paths outside usr/lib/systemd/{system,user}).
        assert_eq!(
            oom::report(&e, &device(), ID, root.path()),
            Err(Skip::NotACrash),
            "traversal/absolute unit {unit:?} must be refused as NotACrash"
        );
    }
}

#[test]
fn oom_own_reporters_never_reported() {
    let root = make_root("oom-own");
    for &name in OWN_REPORTERS {
        let kernel = obj(json!({
            "_TRANSPORT": "kernel",
            "MESSAGE": format!("Out of memory: Killed process 555 ({name}) total-vm:10kB"),
        }));
        assert_eq!(
            oom::report(&kernel, &device(), ID, root.path()),
            Err(Skip::OwnReporter(name.to_owned())),
            "kernel own reporter {name}"
        );

        let scope = obj(json!({
            "MESSAGE_ID": OOMD_KILL_ID,
            "_COMM": "systemd-oomd",
            "USER_UNIT": format!("app-flatpak-{name}-999.scope"),
        }));
        assert_eq!(
            oom::report(&scope, &device(), ID, root.path()),
            Err(Skip::OwnReporter(name.to_owned())),
            "oomd own reporter {name}"
        );
    }
}

#[test]
fn oom_precedence_and_timestamp_edge_cases() {
    let root = make_root("oom-ts");

    // Entry claiming OOMD_KILL_ID with wrong _COMM must not fall through to kernel.
    let both = obj(json!({
        "MESSAGE_ID": OOMD_KILL_ID,
        "_COMM": "spoofed",
        "_TRANSPORT": "kernel",
        "MESSAGE": "Out of memory: Killed process 42 (firefox) total-vm:1kB",
    }));
    assert_eq!(
        oom::report(&both, &device(), ID, root.path()),
        Err(Skip::NotACrash)
    );

    // Timestamp edge cases.
    for (ts, want) in [
        (json!("1763300000123456"), Some(1_763_300_000_123_456u64)),
        (json!("  42  "), Some(42)),
        (json!([49, 50, 51]), Some(123)),
        (json!("-1"), None),
        (json!("99999999999999999999999999999"), None),
        (json!("not-a-ts"), None),
    ] {
        let e = obj(json!({
            "_TRANSPORT": "kernel",
            "MESSAGE": "Out of memory: Killed process 42 (firefox) total-vm:1kB",
            "__REALTIME_TIMESTAMP": ts,
        }));
        let res = oom::report(&e, &device(), ID, root.path());
        assert!(res.is_ok());
        if let Ok(found) = res {
            assert_eq!(found.when_us, want, "ts={ts:?}");
        }
    }
}

#[test]
fn oom_personal_data_never_leaks_into_report() {
    let root = make_root("oom-privacy");
    let p = SyntheticPersonal::sample();

    let entries = [
        obj(json!({
            "_TRANSPORT": "kernel",
            "_HOSTNAME": p.hostname,
            "_CMDLINE": format!("app --user {} --file {}", p.email, p.home_path),
            "_EXE": p.home_path,
            "SYSLOG_IDENTIFIER": p.email,
            "COREDUMP_ENVIRON": format!("HOME=/home/{} API={}", p.user, p.url_creds),
            "MESSAGE": format!(
                "Out of memory: Killed process 9100 (firefox) total-vm:9kB {} {} {} {} {} {} {}",
                p.email, p.home_path, p.ipv4, p.ipv6, p.mac, p.phone, p.iban
            ),
        })),
        obj(json!({
            "MESSAGE_ID": OOMD_KILL_ID,
            "_COMM": "systemd-oomd",
            "_HOSTNAME": p.hostname,
            "UNIT": "vilna-llm.service",
            "MESSAGE": format!(
                "Killed process in vilna-llm.service owned by {} at {} ({}, {}, {}, {})",
                p.email, p.home_path, p.ipv4, p.ipv6, p.phone, p.iban
            ),
        })),
    ];

    for e in entries {
        let res = oom::report(&e, &device(), ID, root.path());
        assert!(res.is_ok());
        if let Ok(found) = res {
            let text = all_report_text(&found);
            for secret in p.forbidden_substrings() {
                assert!(
                    !text.contains(secret),
                    "personal data {secret:?} leaked: {text}"
                );
            }
        }
    }

    // If the kernel victim name itself is an email, path or URL -> refused.
    for bad_victim in [p.email.as_str(), p.home_path.as_str(), p.url_creds.as_str()] {
        let e = obj(json!({
            "_TRANSPORT": "kernel",
            "MESSAGE": format!("Out of memory: Killed process 9100 ({bad_victim}) total-vm:1kB"),
        }));
        assert!(oom::report(&e, &device(), ID, root.path()).is_err());
    }
}

// =========================================================================
// 3. coredump.rs — forged fields, field() / flatpak_id(), stacks, privacy
// =========================================================================

#[test]
fn coredump_forged_uid_and_comm_with_non_string_types_must_be_refused() {
    for (key, val) in [
        ("_UID", json!(1000)),
        ("_UID", json!(null)),
        ("_UID", json!(false)),
        ("_UID", json!({})),
        ("_UID", json!([null])),
        ("_COMM", json!(0)),
        ("_COMM", json!(null)),
        ("_COMM", json!(true)),
        ("_COMM", json!({})),
        ("_COMM", json!([null, "systemd-coredum"])),
    ] {
        let e = coredump_base(json!({ key: val }));
        assert_eq!(
            coredump::report(&e, &device(), ID),
            Err(Skip::NotACrash),
            "forged {key}={val:?} must be refused"
        );
    }
}

#[test]
fn coredump_field_empty_array_is_none_and_allows_signal_fallback() {
    // Empty array [] must be None (not Some("")), so fallbacks still work.
    let empty = obj(json!({"X": []}));
    assert_eq!(
        coredump::field(&empty, "X"),
        None,
        "empty array [] must return None, not Some(\"\")"
    );

    // Because COREDUMP_SIGNAL_NAME is [], signal() must fall back to COREDUMP_SIGNAL="11".
    let e = coredump_base(json!({
        "COREDUMP_SIGNAL_NAME": [],
        "COREDUMP_SIGNAL": "11",
    }));
    let res = coredump::report(&e, &device(), ID);
    assert!(res.is_ok());
    if let Ok(found) = res {
        assert_eq!(found.crash.signal.as_deref(), Some("SIGSEGV"));
    }
}

#[test]
fn coredump_flatpak_id_edge_cases_and_empty_pid_refused() {
    assert_eq!(
        coredump::flatpak_id("/user.slice/app-flatpak-org.gnome.Calculator-12345.scope"),
        Some("org.gnome.Calculator".to_owned())
    );
    assert_eq!(
        coredump::flatpak_id("/app.slice/app-flatpak-org.foo.bar-baz-9.scope"),
        Some("org.foo.bar-baz".to_owned())
    );
    // Empty PID after '-' must be refused (matches oom::app_of_scope).
    assert_eq!(
        coredump::flatpak_id("/user.slice/app-flatpak-org.gnome.Calculator-.scope"),
        None,
        "empty PID in flatpak cgroup scope must be refused"
    );
    for bad in [
        "",
        "/user.slice/app-flatpak--123.scope",
        "/user.slice/app-flatpak-org.gnome.App-abc.scope",
        "/user.slice/app-gnome-org.gnome.App-123.scope",
        "/user.slice/app-flatpak-org.gnome.App-123.service",
    ] {
        assert_eq!(coredump::flatpak_id(bad), None, "bad cgroup: {bad:?}");
    }
}

#[test]
fn coredump_signal_numbers_and_forged_signal_names() {
    let known = [
        ("3", "SIGQUIT"),
        ("4", "SIGILL"),
        ("5", "SIGTRAP"),
        ("6", "SIGABRT"),
        ("7", "SIGBUS"),
        ("8", "SIGFPE"),
        ("11", "SIGSEGV"),
        ("24", "SIGXCPU"),
        ("25", "SIGXFSZ"),
        ("31", "SIGSYS"),
    ];
    for (num, want) in known {
        let mut e = coredump_base(json!({"COREDUMP_SIGNAL": num}));
        e.remove("COREDUMP_SIGNAL_NAME");
        let res = coredump::report(&e, &device(), ID);
        assert!(res.is_ok(), "signal {num}");
        if let Ok(found) = res {
            assert_eq!(found.crash.signal.as_deref(), Some(want));
        }
    }

    for unknown in ["0", "1", "2", "9", "15", "99", "-1", "abc"] {
        let mut e = coredump_base(json!({"COREDUMP_SIGNAL": unknown}));
        e.remove("COREDUMP_SIGNAL_NAME");
        let res = coredump::report(&e, &device(), ID);
        assert!(res.is_ok());
        if let Ok(found) = res {
            assert_eq!(found.crash.signal, None, "unknown signal {unknown}");
        }
    }

    let p = SyntheticPersonal::sample();
    for forged in [
        "SIGSEGV\nforged",
        "../../etc/passwd",
        p.email.as_str(),
        "SIG12345678901234567890",
    ] {
        let e = coredump_base(json!({"COREDUMP_SIGNAL_NAME": forged}));
        let res = coredump::report(&e, &device(), ID);
        assert!(res.is_ok());
        if let Ok(found) = res {
            assert_eq!(found.crash.signal, None, "forged signal {forged:?}");
            assert!(!all_report_text(&found).contains(forged));
        }
    }
}

#[test]
fn coredump_truncated_and_huge_stacks_and_package_json_bounded() {
    // Truncated messages must never panic.
    let truncated_messages = [
        "",
        "Process 1 (app) of user 1000 dumped core.",
        "Stack trace of thread 1:\n",
        "Stack trace of thread 1:\n#0",
        "Stack trace of thread 1:\n#0 0x1234",
        "Stack trace of thread 1:\n#0 0x1234 fn (lib",
        "Stack trace of thread 1:\n#0 0x1234 fn (lib +",
        "Module /usr/lib64/libc.so.6 with build-id",
    ];
    for msg in truncated_messages {
        let e = coredump_base(json!({"MESSAGE": msg}));
        let res = coredump::report(&e, &device(), ID);
        assert!(res.is_ok(), "truncated message failed: {msg:?}");
    }

    // Huge stack (500 frames across multiple threads) + huge invalid package JSON.
    let mut huge_msg = String::from("Stack trace of thread 1:\n");
    for i in 0..500 {
        huge_msg.push_str(&format!(
            "#{i} 0x00007f000000{i:04x} func_{i} (libdemo.so.1 + 0x{i:x})\n"
        ));
    }
    huge_msg.push_str("\nStack trace of thread 2:\n#0 0x1111 other_thread_fn (libc.so.6 + 0x1)\n");

    let huge_pkg_json = format!("{{\"broken\":\"{}\"", "x".repeat(512 * 1024));
    let e = coredump_base(json!({
        "MESSAGE": huge_msg,
        "COREDUMP_PACKAGE_JSON": huge_pkg_json,
    }));
    let started = Instant::now();
    let res = coredump::report(&e, &device(), ID);
    within_budget(started);
    assert!(res.is_ok());
    if let Ok(found) = res {
        assert_eq!(found.crash.frames.len(), MAX_FRAMES);
        assert!(
            !found
                .crash
                .frames
                .iter()
                .any(|f| f.function.as_deref() == Some("other_thread_fn"))
        );
        let wire_bytes = serde_json::to_vec(&found.crash.to_wire()).unwrap_or_default();
        assert!(wire_bytes.len() <= MAX_BODY_BYTES);
    }
}

#[test]
fn coredump_comprehensive_personal_data_never_leaks_from_any_field() {
    let p = SyntheticPersonal::sample();
    let msg = format!(
        "Process 9001 (mytool) of user 1000 dumped core.\n\n         Module /home/{}/lib/libcustom.so with build-id 0123456789abcdef\n         Stack trace of thread 9001:\n         #0  0x00007f0f8a0ac884 load_doc {} {} {} {} {} {} {} {} (/home/{}/lib/libcustom.so + 0x42)\n         #1  0x00007f0f8a0ac999 open_url {} (libc.so.6 + 0x88)\n",
        p.user,
        p.email,
        p.email_zwsp,
        p.home_path,
        p.ipv4,
        p.ipv6,
        p.mac,
        p.phone,
        p.iban,
        p.user,
        p.url_creds,
    );
    let pkg_json = json!({
        format!("/home/{}/lib/libcustom.so", p.user): {
            "type": "rpm",
            "name": "custom",
            "buildId": "aabbccddeeff00112233"
        }
    })
    .to_string();

    let mut e = coredump_base(json!({
        "MESSAGE": msg,
        "COREDUMP_EXE": format!("/home/{}/bin/mytool", p.user),
        "COREDUMP_COMM": "mytool",
        "COREDUMP_CMDLINE": format!("mytool --email {} --file {} --ip {}", p.email, p.home_path, p.ipv4),
        "COREDUMP_ENVIRON": format!("USER={}\0HOME=/home/{}\0TOKEN={}", p.user, p.user, p.url_creds),
        "COREDUMP_CWD": format!("/home/{}/Documents", p.user),
        "COREDUMP_HOSTNAME": p.hostname,
        "COREDUMP_ROOT": format!("/home/{}/chroot", p.user),
        "COREDUMP_OPEN_FDS": format!("3:{}", p.home_path),
        "COREDUMP_PROC_MAPS": format!("00400000 r-xp {}", p.home_path),
        "COREDUMP_PROC_STATUS": "Name: mytool\nUid: 1000",
        "COREDUMP_PACKAGE_JSON": pkg_json,
        "_HOSTNAME": p.hostname,
        "_CMDLINE": p.url_creds,
    }));
    // Remove package name so COREDUMP_EXE path-stripping is exercised.
    e.remove("COREDUMP_PACKAGE_NAME");
    e.remove("COREDUMP_PACKAGE_VERSION");

    let res = coredump::report(&e, &device(), ID);
    assert!(res.is_ok());
    if let Ok(found) = res {
        assert_eq!(found.crash.program, "mytool");
        assert_eq!(found.crash.packaging, Packaging::Other);
        let text = all_report_text(&found);
        for secret in p.forbidden_substrings() {
            assert!(
                !text.contains(secret),
                "personal data {secret:?} leaked into coredump report: {text}"
            );
        }
    }
}

#[test]
fn end_to_end_hostile_journal_stream_produces_only_valid_clean_reports() {
    let root = make_root("e2e");
    let p = SyntheticPersonal::sample();

    let good_core = json!({
        "MESSAGE_ID": COREDUMP_MESSAGE_ID,
        "_UID": "0",
        "_COMM": "systemd-coredum",
        "COREDUMP_PACKAGE_NAME": "gnome-calculator",
        "COREDUMP_PACKAGE_VERSION": "47.1-1.1",
        "COREDUMP_SIGNAL_NAME": "SIGABRT",
        "COREDUMP_CMDLINE": format!("gnome-calculator {}", p.email),
        "COREDUMP_CWD": p.home_path,
        "_HOSTNAME": p.hostname,
        "MESSAGE": format!(
            "Stack trace of thread 1:\n#0 0x1000 calc {} (gnome-calculator + 0x10)\n",
            p.ipv4
        ),
    });
    let forged_core = json!({
        "MESSAGE_ID": COREDUMP_MESSAGE_ID,
        "_UID": "1000",
        "_COMM": "evil",
        "COREDUMP_PACKAGE_NAME": "spoofed-core",
        "COREDUMP_SIGNAL_NAME": "SIGSEGV",
    });
    let good_oom_kernel = json!({
        "_TRANSPORT": "kernel",
        "_HOSTNAME": p.hostname,
        "MESSAGE": format!(
            "Out of memory: Killed process 888 (llama-server) total-vm:8kB {} {}",
            p.email, p.home_path
        ),
    });
    let forged_oom_kernel = json!({
        "_TRANSPORT": "journal",
        "MESSAGE": "Out of memory: Killed process 888 (spoofed-oom) total-vm:8kB",
    });
    let good_oomd = json!({
        "MESSAGE_ID": OOMD_KILL_ID,
        "_COMM": "systemd-oomd",
        "UNIT": "vilna-llm.service",
        "MESSAGE": format!("killed unit for {}", p.phone),
    });

    let mut stream = Vec::new();
    stream.extend_from_slice(b"{\"truncated\":\n");
    stream.extend_from_slice(b"\xff\xfeinvalid\n");
    stream.extend_from_slice(good_core.to_string().as_bytes());
    stream.push(b'\n');
    stream.extend_from_slice(forged_core.to_string().as_bytes());
    stream.push(b'\n');
    // 2 MiB junk line between valid entries.
    stream.extend_from_slice(b"{\"JUNK\":\"");
    stream.resize(stream.len() + 2 * MAX_LINE_BYTES, b'j');
    stream.extend_from_slice(b"\"}\n");
    stream.extend_from_slice(good_oom_kernel.to_string().as_bytes());
    stream.push(b'\n');
    stream.extend_from_slice(forged_oom_kernel.to_string().as_bytes());
    stream.push(b'\n');
    stream.extend_from_slice(good_oomd.to_string().as_bytes());
    stream.push(b'\n');

    let entries = journal::entries(&stream[..]);
    let mut programs = Vec::new();
    for entry in &entries {
        if let Ok(found) = coredump::report(entry, &device(), ID) {
            let text = all_report_text(&found);
            for secret in p.forbidden_substrings() {
                assert!(!text.contains(secret), "coredump leaked {secret:?}");
            }
            programs.push(found.crash.program);
        }
        if let Ok(found) = oom::report(entry, &device(), ID, root.path()) {
            let text = all_report_text(&found);
            for secret in p.forbidden_substrings() {
                assert!(!text.contains(secret), "oom leaked {secret:?}");
            }
            programs.push(found.crash.program);
        }
    }
    assert_eq!(programs, ["gnome-calculator", "llama-server", "vilna-llm"]);
}

#[test]
fn coredump_build_ids_strip_paths_and_ignore_malformed_package_json() {
    let p = SyntheticPersonal::sample();
    let pkg = json!({
        format!("/home/{}/lib/libalpha.so", p.user): { "buildId": "AABBCCDD00112233" },
        "/usr/lib64/libempty.so": { "name": "no-build-id" },
    })
    .to_string();
    let msg = format!(
        "Module /home/{}/lib/libalpha.so with build-id 1111111122222222\n         Module /home/{}/lib/libbeta.so with build-id 99AABBCCDDEEFF00\n         Module broken line without id\n",
        p.user, p.user
    );
    let ids = coredump::build_ids(Some(&pkg), &msg);
    // Package JSON wins over MESSAGE for libalpha.so; keys are file names only.
    assert_eq!(
        ids.get("libalpha.so").map(String::as_str),
        Some("aabbccdd00112233")
    );
    assert_eq!(
        ids.get("libbeta.so").map(String::as_str),
        Some("99aabbccddeeff00")
    );
    assert!(!ids.keys().any(|k| k.contains(&p.user) || k.contains('/')));

    // Malformed / non-object package_json falls back cleanly to MESSAGE.
    for bad in ["not-json", "[1,2,3]", "null", "42", "{"] {
        let ids = coredump::build_ids(Some(bad), &msg);
        assert_eq!(
            ids.get("libalpha.so").map(String::as_str),
            Some("1111111122222222")
        );
    }
}
