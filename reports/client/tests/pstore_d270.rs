// SPDX-License-Identifier: GPL-3.0-or-later
//! Edge-case and privacy tests for the kernel panic collector that reads the
//! logs saved by `systemd-pstore` (wave 16, D270): `pstore::scan` (the root
//! side that reads and forwards the end of each saved log) and
//! `kernel::report` / `Collector::kernel` (the unprivileged side that turns
//! a log into a report).
//!
//! Covered: truncated records (empty, one byte, cut headers, cut lines, cut
//! multi-byte UTF-8, no trailing newline, partial traces), huge records (a
//! multi-megabyte file, one very long line, thousands of files, odd names),
//! symbolic links and other non-regular entries, binary garbage (invalid
//! UTF-8, NUL, ANSI escapes, control bytes, compressed-looking files) and
//! personal or secret data in the stack, registers, command line and names.
//!
//! No network, no root, no systemd. Every name, path, address and identifier
//! is invented and assembled from pieces at run time. Tests of known bugs are
//! marked `#[ignore = "D270 known bug: ..."]`, so `cargo test` stays green;
//! `cargo test -- --ignored` shows them.

use std::ffi::OsStr;
use std::fs;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};

use vilna_reportd::collector::Collector;
use vilna_reportd::coredump::Device;
use vilna_reportd::kernel;
use vilna_reportd::pstore::{self, MAX_LOGS, TAIL_BYTES};
use vilna_reportd::send::{Answer, Transport};
use vilna_reportd::spool::Spool;
use vilna_reports_protocol::{Crash, MAX_FRAMES};

const ID: &str = "3f2b8c1e-9a4d-4e7f-8b21-0c5d6e7f8a9b";
const TIME_BUDGET: Duration = Duration::from_secs(10);
/// `String::from_utf8_lossy` turns one invalid byte into U+FFFD (3 bytes).
const LOSSY_GROWTH: usize = 3;

static NEXT_DIR: AtomicUsize = AtomicUsize::new(0);

// ---------------------------------------------------------------- helpers

struct TempDir(PathBuf);

impl TempDir {
    fn new(tag: &str) -> Self {
        let n = NEXT_DIR.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir().join(format!("vilna-d270-{}-{tag}-{n}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        assert!(fs::create_dir_all(&dir).is_ok(), "temp dir");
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

/// A pstore archive folder `<root>/pstore` inside a fresh temp dir.
fn archive(tag: &str) -> (TempDir, PathBuf) {
    let root = TempDir::new(tag);
    let dir = root.path().join("pstore");
    assert!(fs::create_dir_all(&dir).is_ok(), "archive dir");
    (root, dir)
}

/// `<id>/dmesg.txt`, the shape `systemd-pstore` writes for most backends.
fn boot_log(dir: &Path, id: &str, data: &[u8]) -> PathBuf {
    let d = dir.join(id);
    assert!(fs::create_dir_all(&d).is_ok(), "boot dir");
    let file = d.join("dmesg.txt");
    assert!(fs::write(&file, data).is_ok(), "write log");
    file
}

/// Run `scan` and collect what it forwarded, as text.
fn forwarded(dir: &Path, seen: &Path) -> (Result<usize, String>, Vec<String>) {
    let mut got = Vec::new();
    let n = pstore::scan(dir, seen, |text| {
        got.push(text.to_owned());
        Ok(())
    });
    (n, got)
}

fn device() -> Device {
    Device {
        image: Some("Vilna Blavet 0.2".into()),
        locale: Some("uk".into()),
        arch: Some("x86_64".into()),
        memory_gb: Some(16),
    }
}

fn report(text: &str) -> Option<Crash> {
    let r = kernel::report(text, &device(), ID);
    assert!(r.is_ok(), "a kernel log never makes an invalid report");
    r.ok().flatten()
}

/// Every serialized or rendered form of a report: stored JSON, wire JSON,
/// title and signature.
fn all_text(c: &Crash) -> String {
    let stored = serde_json::to_string(c).unwrap_or_default();
    let wire = serde_json::to_string(&c.to_wire()).unwrap_or_default();
    format!("{stored}\n{wire}\n{}\n{}", c.title(), c.signature())
}

fn functions(c: &Crash) -> Vec<String> {
    c.frames.iter().filter_map(|f| f.function.clone()).collect()
}

fn within_budget(started: Instant) {
    assert!(
        started.elapsed() < TIME_BUDGET,
        "took {:?}, budget is {TIME_BUDGET:?}",
        started.elapsed()
    );
}

/// A deterministic byte stream (xorshift64), so a failure can be repeated.
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.0 = x;
        x
    }

    fn bytes(&mut self, len: usize) -> Vec<u8> {
        (0..len).map(|_| (self.next() >> 24) as u8).collect()
    }
}

/// Invented personal and secret data, assembled from pieces at run time.
struct Secrets {
    user: String,
    email: String,
    home: String,
    ipv4: String,
    ipv6: String,
    mac: String,
    ssid: String,
    hostname: String,
    uuid: String,
    token: String,
    serial: String,
    phone: String,
}

impl Secrets {
    fn new() -> Self {
        let user = ["olena", "koval"].concat();
        Self {
            email: [user.as_str(), "@", "example", ".invalid"].concat(),
            home: ["/home/", user.as_str(), "/Documents/tax-2026.pdf"].concat(),
            ipv4: ["198.51.", "100.", "42"].concat(),
            ipv6: ["2001:db8:", "85a3::8a2e:", "370:7334"].concat(),
            mac: ["02:00:", "5e:10:", "20:30"].concat(),
            ssid: ["Koval", "Home", "5G"].concat(),
            hostname: [user.as_str(), "-laptop"].concat(),
            uuid: ["5e8c1f2a-", "3b4d-4c6e-", "9f80-", "1a2b3c4d5e6f"].concat(),
            token: ["tok", "SYNTH", "0123456789", "abcdef"].concat(),
            serial: ["SN", "SYNTH", "99887766"].concat(),
            phone: ["+34", "600", "000", "123"].concat(),
            user,
        }
    }

    /// Pieces that must never show up in a report, with a label for messages.
    fn needles(&self) -> Vec<(&'static str, &str)> {
        vec![
            ("user name", self.user.as_str()),
            ("e-mail", self.email.as_str()),
            ("e-mail domain", "example.invalid"),
            ("home path", self.home.as_str()),
            ("IPv4", self.ipv4.as_str()),
            ("IPv6", self.ipv6.as_str()),
            ("MAC", self.mac.as_str()),
            ("SSID", self.ssid.as_str()),
            ("host name", self.hostname.as_str()),
            ("UUID", self.uuid.as_str()),
            ("token", self.token.as_str()),
            ("serial", self.serial.as_str()),
            ("phone", "600000123"),
        ]
    }
}

/// A realistic x86 panic log with invented personal data in every place a
/// kernel log can carry it: process name, hardware name, panic message,
/// command line, registers, stack dump, network and disk lines.
fn panic_with_secrets(s: &Secrets) -> String {
    [
        "<6>[    0.000000] Command line: BOOT_IMAGE=/boot/vmlinuz root=UUID=".to_owned(),
        s.uuid.clone(),
        " rd.luks.key=".to_owned(),
        s.token.clone(),
        " hostname=".to_owned(),
        s.hostname.clone(),
        "\n<6>[    2.100000] wlan0: connected to SSID ".to_owned(),
        s.ssid.clone(),
        "\n<6>[    2.200000] wlan0: MAC ".to_owned(),
        s.mac.clone(),
        " inet ".to_owned(),
        s.ipv4.clone(),
        " inet6 ".to_owned(),
        s.ipv6.clone(),
        "\n<4>[  412.101010] ------------[ cut here ]------------\n".to_owned(),
        "<4>[  412.101100] WARNING: CPU: 2 PID: 1234 at mm/page_alloc.c:1\n".to_owned(),
        "<4>[  412.101200] Call Trace:\n<4>[  412.101300]  <TASK>\n".to_owned(),
        "<4>[  412.101400]  harmless_warn_fn+0x1/0x2\n<4>[  412.101500]  </TASK>\n".to_owned(),
        "<1>[  412.200000] BUG: kernel NULL pointer dereference, address: 0000000000000000\n"
            .to_owned(),
        "<1>[  412.200100] Oops: 0000 [#1] PREEMPT SMP NOPTI\n".to_owned(),
        "<4>[  412.200200] CPU: 2 PID: 1234 Comm: ".to_owned(),
        s.user.clone(),
        "-job Not tainted 6.12.0-1-default #1\n".to_owned(),
        "<4>[  412.200300] Hardware name: Acme ".to_owned(),
        s.hostname.clone(),
        "/Board SN ".to_owned(),
        s.serial.clone(),
        ", BIOS 1.2 03/04/2025\n".to_owned(),
        "<4>[  412.200400] RIP: 0010:amdgpu_job_run+0x2a/0x1c0 [amdgpu]\n".to_owned(),
        "<4>[  412.200500] RAX: 0000000000000000 RBX: ".to_owned(),
        s.token.clone(),
        "\n<4>[  412.200600] Process ".to_owned(),
        s.user.clone(),
        " (pid: 1234, stack limit = 0x0000000000000000)\n".to_owned(),
        "<4>[  412.200700] Call Trace:\n<4>[  412.200800]  <TASK>\n".to_owned(),
        "<4>[  412.200900]  dump_stack_lvl+0x5d/0x80\n".to_owned(),
        "<4>[  412.201000]  ? ".to_owned(),
        s.user.clone(),
        "_guess+0x10/0x20\n".to_owned(),
        "<4>[  412.201100]  amdgpu_job_run+0x2a/0x1c0 [amdgpu]\n".to_owned(),
        "<4>[  412.201200]  drm_sched_main+0x1f0/0x4a0 [gpu_sched]\n".to_owned(),
        "<4>[  412.201300]  kthread+0xcf/0x100\n<4>[  412.201400]  ret_from_fork+0x31/0x50\n"
            .to_owned(),
        "<4>[  412.201500]  </TASK>\n<4>[  412.201600] Stack:\n".to_owned(),
        "<4>[  412.201700]  ".to_owned(),
        s.home.clone(),
        " ".to_owned(),
        s.email.clone(),
        " ".to_owned(),
        s.phone.clone(),
        "\n<0>[  412.300000] Kernel panic - not syncing: Fatal exception in interrupt, ".to_owned(),
        s.email.clone(),
        " ".to_owned(),
        s.home.clone(),
        "\n<0>[  412.300100] Kernel Offset: 0x1a000000 from 0xffffffff81000000\n".to_owned(),
    ]
    .concat()
}

struct NoServer;

impl Transport for NoServer {
    fn post(&self, _path: &str, _body: &[u8]) -> Answer {
        Answer::Later("no network in tests".into())
    }
}

fn collector(root: &Path) -> Option<Collector> {
    let spool = Spool::open(&root.join("state")).ok()?;
    Some(Collector {
        spool,
        transport: Box::new(NoServer),
        root: root.to_path_buf(),
        device: device(),
    })
}

// ------------------------------------------------------- truncated records

#[test]
fn empty_and_one_byte_records_are_forwarded_once_and_give_no_report() {
    let (root, dir) = archive("empty");
    boot_log(&dir, "1000", b"");
    fs::write(dir.join("dmesg-ramoops-0"), b"K").unwrap_or_else(|e| panic!("{e:?}"));
    let seen = root.path().join("seen");
    let (n, got) = forwarded(&dir, &seen);
    assert_eq!(n, Ok(2));
    let mut sorted = got.clone();
    sorted.sort();
    assert_eq!(sorted, ["", "K"]);
    for text in &got {
        assert_eq!(report(text), None, "{text:?}");
    }
    assert_eq!(
        forwarded(&dir, &seen).0,
        Ok(0),
        "empty logs are remembered too"
    );
}

#[test]
fn a_header_cut_inside_the_failure_marker_gives_no_report() {
    for text in [
        "Kernel pan",
        "Kernel panic - not sync",
        "<0>[  12.0] Kernel panic - not",
        "Oop",
        "BU",
        "INFO: task x:1 blocked for more",
    ] {
        assert_eq!(report(text), None, "{text:?}");
    }
    // One letter more and it is a failure.
    let c = report("Kernel panic - not syncing").unwrap_or_else(|| panic!("missing value"));
    assert_eq!(c.reason.as_deref(), Some("panic"));
}

#[test]
fn a_record_cut_in_the_middle_of_a_line_keeps_the_whole_frames_only() {
    let full = "Kernel panic - not syncing: x\nCPU: 0 Not tainted 6.12.0-1-default #1\nCall Trace:\n <TASK>\n dump_stack_lvl+0x5d/0x80\n vpanic+0x127/0x330\n panic+0x1/0x2\n";
    let cut_after_trace = &full[..full
        .find("vpanic")
        .unwrap_or_else(|| panic!("missing value"))
        + 3];
    let c = report(cut_after_trace).unwrap_or_else(|| panic!("missing value"));
    assert_eq!(functions(&c), ["dump_stack_lvl"]);
    // Cut before the '/' of the offset: the frame is incomplete and left out.
    let cut_in_offset = &full[..full
        .find("0x127")
        .unwrap_or_else(|| panic!("missing value"))
        + 2];
    let c = report(cut_in_offset).unwrap_or_else(|| panic!("missing value"));
    assert_eq!(functions(&c), ["dump_stack_lvl"]);
    let cut_after_slash = &full[..full
        .find("0x127")
        .unwrap_or_else(|| panic!("missing value"))
        + 6];
    let c = report(cut_after_slash).unwrap_or_else(|| panic!("missing value"));
    assert_eq!(functions(&c), ["dump_stack_lvl", "vpanic"]);
    let cut_in_version = &full[..full
        .find("6.12.0")
        .unwrap_or_else(|| panic!("missing value"))
        + 4];
    let c = report(cut_in_version).unwrap_or_else(|| panic!("missing value"));
    assert!(
        c.version
            .as_deref()
            .is_none_or(|v| "6.12.0-1-default".starts_with(v)),
        "{:?}",
        c.version
    );
}

#[test]
fn a_record_cut_inside_a_multibyte_character_is_read_without_panic() {
    let (root, dir) = archive("utf8-cut");
    let head = "Kernel panic - not syncing: ";
    let text = format!("{head}збій pamięć señal\nCall Trace:\n dump_stack_lvl+0x5d/0x80\n");
    let bytes = text.as_bytes();
    // Cut after the first byte of a two-byte character.
    let pos = bytes
        .iter()
        .position(|b| *b >= 0xc0)
        .unwrap_or_else(|| panic!("missing value"))
        + 1;
    boot_log(&dir, "1", &bytes[..pos]);
    let (n, got) = forwarded(&dir, &root.path().join("seen"));
    assert_eq!(n, Ok(1));
    assert!(got[0].starts_with(head));
    assert!(got[0].ends_with('\u{fffd}'), "{:?}", got[0]);
    let c = report(&got[0]).unwrap_or_else(|| panic!("missing value"));
    assert_eq!(c.reason.as_deref(), Some("panic"));
    // Every prefix of the log: never a panic, never more than the frames.
    for end in 0..=bytes.len() {
        let piece = String::from_utf8_lossy(&bytes[..end]).into_owned();
        if let Some(c) = report(&piece) {
            assert!(c.frames.len() <= 1, "{end}");
        }
    }
}

#[test]
fn the_tail_boundary_may_split_a_character_and_stays_bounded() {
    let (root, dir) = archive("tail-split");
    let tail = TAIL_BYTES as usize;
    let mut data = b"HEAD Kernel panic - not syncing: lost\n".to_vec();
    // Place a three-byte character so the tail starts one byte into it.
    data.extend_from_slice("€".as_bytes());
    let end = b"\nKernel panic - not syncing: end\nCall Trace:\n vpanic+0x1/0x2\n";
    // 38 bytes of head, the 3-byte character, filler, the end: the tail then
    // starts at byte 39, one byte into the character.
    data.extend_from_slice(&vec![b'a'; tail - 2 - end.len()]);
    data.extend_from_slice(end);
    assert_eq!(data.len(), tail + 39);
    boot_log(&dir, "1", &data);
    let (n, got) = forwarded(&dir, &root.path().join("seen"));
    assert_eq!(n, Ok(1));
    assert!(!got[0].contains("lost"), "only the end is read");
    assert!(got[0].len() <= tail * LOSSY_GROWTH, "{}", got[0].len());
    assert!(got[0].starts_with('\u{fffd}'), "split character replaced");
    let c = report(&got[0]).unwrap_or_else(|| panic!("missing value"));
    assert_eq!(functions(&c), ["vpanic"]);
}

#[test]
fn a_record_without_a_trailing_newline_is_read_like_any_other() {
    let (root, dir) = archive("no-newline");
    let text = "Kernel panic - not syncing: x\nCPU: 0 Not tainted 6.12.0-1-default #1\nCall Trace:\n <TASK>\n dump_stack_lvl+0x5d/0x80\n vpanic+0x127/0x330";
    boot_log(&dir, "1", text.as_bytes());
    let (_, got) = forwarded(&dir, &root.path().join("seen"));
    assert_eq!(got, [text]);
    let c = report(&got[0]).unwrap_or_else(|| panic!("missing value"));
    assert_eq!(functions(&c), ["dump_stack_lvl", "vpanic"]);
    assert_eq!(c.version.as_deref(), Some("6.12.0-1-default"));
    // Windows line ends are fine too.
    let c = report(&text.replace('\n', "\r\n")).unwrap_or_else(|| panic!("missing value"));
    assert_eq!(functions(&c), ["dump_stack_lvl", "vpanic"]);
}

#[test]
fn a_partial_trace_never_adds_guessed_or_broken_frames() {
    let cases = [
        (
            "Kernel panic - not syncing: x\nCall Trace:\n <TASK>\n dump_st",
            vec![],
        ),
        (
            "Kernel panic - not syncing: x\nCall Trace:\n dump_stack_lvl+",
            vec![],
        ),
        (
            "Kernel panic - not syncing: x\nCall Trace:\n dump_stack_lvl+0x",
            vec![],
        ),
        (
            "Kernel panic - not syncing: x\nCall Trace:\n dump_stack_lvl+0x5d/",
            vec!["dump_stack_lvl"],
        ),
        (
            "Kernel panic - not syncing: x\nCall Trace:\n a+0x1/0x2 [amd",
            vec!["a"],
        ),
        (
            "Kernel panic - not syncing: x\nCall Trace:\n ? guess+0x1/0x2\n b+0x1/0x2",
            vec!["b"],
        ),
        ("Kernel panic - not syncing: x\nCall Tra", vec![]),
    ];
    for (text, want) in cases {
        let c = report(text).unwrap_or_else(|| panic!("missing value"));
        assert_eq!(functions(&c), want, "{text:?}");
    }
}

#[test]
fn a_trace_printed_before_the_panic_line_is_still_read() {
    let text = "Internal error: Oops: 96000004 [#1] SMP\nCall trace:\n dump_backtrace+0x0/0x1\n show_stack+0x1/0x2\n";
    let c = report(text).unwrap_or_else(|| panic!("missing value"));
    assert_eq!(c.reason.as_deref(), Some("oops"));
    assert_eq!(functions(&c), ["dump_backtrace", "show_stack"]);
}

// ------------------------------------------------------------ huge records

#[test]
fn a_multi_megabyte_record_forwards_only_its_bounded_end() {
    let (root, dir) = archive("huge");
    let mut data = "x".repeat(24 * 1024 * 1024);
    data.push_str("\nKernel panic - not syncing: end\nCall Trace:\n vpanic+0x1/0x2\n");
    boot_log(&dir, "1", data.as_bytes());
    let started = Instant::now();
    let (n, got) = forwarded(&dir, &root.path().join("seen"));
    within_budget(started);
    assert_eq!(n, Ok(1));
    assert_eq!(got[0].len() as u64, TAIL_BYTES);
    assert!(got[0].ends_with("vpanic+0x1/0x2\n"));
    let c = report(&got[0]).unwrap_or_else(|| panic!("missing value"));
    assert_eq!(functions(&c), ["vpanic"]);
}

#[test]
fn one_very_long_line_without_newlines_is_bounded_and_fast() {
    let (root, dir) = archive("long-line");
    let mut data = "Kernel panic - not syncing: ".to_owned();
    data.push_str(&"z".repeat(16 * 1024 * 1024));
    boot_log(&dir, "1", data.as_bytes());
    fs::write(dir.join("dmesg-ramoops-0"), "q".repeat(8 * 1024 * 1024))
        .unwrap_or_else(|e| panic!("{e:?}"));
    let started = Instant::now();
    let (n, got) = forwarded(&dir, &root.path().join("seen"));
    assert_eq!(n, Ok(2));
    for text in &got {
        assert_eq!(text.len() as u64, TAIL_BYTES);
        let c = report(text);
        assert!(c.is_none_or(|c| c.frames.is_empty()));
    }
    within_budget(started);
}

#[test]
fn thousands_of_saved_logs_send_at_most_max_logs_newest_first() {
    let (root, dir) = archive("many");
    for i in 0..3000 {
        boot_log(
            &dir,
            &format!("b{i:05}"),
            format!("Kernel panic - not syncing: {i}").as_bytes(),
        );
    }
    let seen = root.path().join("seen");
    let started = Instant::now();
    let (n, got) = forwarded(&dir, &seen);
    within_budget(started);
    assert_eq!(n, Ok(MAX_LOGS));
    assert_eq!(got.len(), MAX_LOGS);
    assert_eq!(
        got[0], "Kernel panic - not syncing: 2999",
        "newest name first"
    );
    assert_eq!(
        got[MAX_LOGS - 1],
        format!("Kernel panic - not syncing: {}", 3000 - MAX_LOGS)
    );
    within_budget(started);
}

#[test]
#[ignore = "D270 known bug: only the MAX_LOGS newest names are ever looked at, so older saved logs are never forwarded"]
fn saved_logs_older_than_the_newest_max_logs_are_forwarded_on_later_boots() {
    let (root, dir) = archive("older");
    let total = MAX_LOGS + 5;
    for i in 0..total {
        boot_log(
            &dir,
            &format!("b{i:05}"),
            format!("Kernel panic - not syncing: {i}").as_bytes(),
        );
    }
    let seen = root.path().join("seen");
    let mut all = Vec::new();
    for _ in 0..3 {
        all.extend(forwarded(&dir, &seen).1);
    }
    assert_eq!(
        all.len(),
        total,
        "logs never forwarded: {}",
        total - all.len()
    );
}

#[test]
fn odd_and_deep_names_are_skipped_without_error() {
    let (root, dir) = archive("names");
    let long = "a".repeat(65);
    for name in [
        long.as_str(),
        ".hidden",
        "with space",
        "semi;colon",
        "tab\tname",
    ] {
        boot_log(&dir, name, b"SKIPPED");
    }
    fs::write(dir.join(OsStr::from_bytes(b"dmesg-\xff\xfe")), b"SKIPPED")
        .unwrap_or_else(|e| panic!("{e:?}"));
    // Three levels down is not a shape systemd-pstore writes.
    fs::create_dir_all(dir.join("a/b/c")).unwrap_or_else(|e| panic!("{e:?}"));
    fs::write(dir.join("a/b/c/dmesg.txt"), b"SKIPPED").unwrap_or_else(|e| panic!("{e:?}"));
    // Exactly 64 plain characters is allowed.
    boot_log(&dir, &"b".repeat(64), b"KEPT");
    let (n, got) = forwarded(&dir, &root.path().join("seen"));
    assert_eq!(n, Ok(1), "{got:?}");
    assert_eq!(got, ["KEPT"]);
}

#[test]
fn non_regular_entries_are_skipped_and_never_block() {
    let (root, dir) = archive("special");
    // A FIFO in place of dmesg.txt, flat and inside a boot folder.
    for path in [dir.join("dmesg-fifo"), dir.join("boot/dmesg.txt")] {
        fs::create_dir_all(path.parent().unwrap_or_else(|| panic!("missing value")))
            .unwrap_or_else(|e| panic!("{e:?}"));
        let ok = std::process::Command::new("mkfifo")
            .arg(&path)
            .status()
            .is_ok_and(|s| s.success());
        assert!(ok, "mkfifo");
    }
    // A folder named dmesg.txt, a dangling link, a link loop.
    fs::create_dir_all(dir.join("dir/dmesg.txt")).unwrap_or_else(|e| panic!("{e:?}"));
    fs::create_dir_all(dir.join("dangling")).unwrap_or_else(|e| panic!("{e:?}"));
    symlink(root.path().join("nowhere"), dir.join("dangling/dmesg.txt"))
        .unwrap_or_else(|e| panic!("{e:?}"));
    fs::create_dir_all(dir.join("loop")).unwrap_or_else(|e| panic!("{e:?}"));
    symlink(dir.join("loop/dmesg.txt"), dir.join("loop/dmesg.txt"))
        .unwrap_or_else(|e| panic!("{e:?}"));
    // A flat symbolic link is not a regular file for the directory listing.
    let outside = root.path().join("outside.txt");
    fs::write(&outside, b"OUTSIDE-FLAT").unwrap_or_else(|e| panic!("{e:?}"));
    symlink(&outside, dir.join("dmesg-link")).unwrap_or_else(|e| panic!("{e:?}"));
    boot_log(&dir, "real", b"REAL");
    let started = Instant::now();
    let (n, got) = forwarded(&dir, &root.path().join("seen"));
    within_budget(started);
    assert_eq!(n, Ok(1), "{got:?}");
    assert_eq!(got, ["REAL"]);
}

#[test]
fn a_symbolic_link_to_a_fifo_inside_a_boot_folder_does_not_block() {
    let (root, dir) = archive("link-fifo");
    let fifo = root.path().join("fifo");
    let ok = std::process::Command::new("mkfifo")
        .arg(&fifo)
        .status()
        .is_ok_and(|s| s.success());
    assert!(ok, "mkfifo");
    fs::create_dir_all(dir.join("boot")).unwrap_or_else(|e| panic!("{e:?}"));
    symlink(&fifo, dir.join("boot/dmesg.txt")).unwrap_or_else(|e| panic!("{e:?}"));
    let started = Instant::now();
    let (n, got) = forwarded(&dir, &root.path().join("seen"));
    within_budget(started);
    assert_eq!(n, Ok(0), "{got:?}");
}

#[test]
fn linked_boot_folders_are_not_followed() {
    let (root, dir) = archive("dir-links");
    let outside = root.path().join("outside");
    fs::create_dir_all(outside.join("7")).unwrap_or_else(|e| panic!("{e:?}"));
    fs::write(outside.join("dmesg.txt"), b"OUTSIDE-DIR").unwrap_or_else(|e| panic!("{e:?}"));
    fs::write(outside.join("7/dmesg.txt"), b"OUTSIDE-NESTED").unwrap_or_else(|e| panic!("{e:?}"));
    symlink(&outside, dir.join("linked")).unwrap_or_else(|e| panic!("{e:?}"));
    fs::create_dir_all(dir.join("boot")).unwrap_or_else(|e| panic!("{e:?}"));
    symlink(outside.join("7"), dir.join("boot/7")).unwrap_or_else(|e| panic!("{e:?}"));
    let (n, got) = forwarded(&dir, &root.path().join("seen"));
    assert_eq!(n, Ok(0), "{got:?}");
}

#[test]
#[ignore = "D270 known bug: <id>/dmesg.txt that is a symbolic link is followed, even outside the archive"]
fn a_symlinked_dmesg_file_in_a_boot_folder_is_not_followed() {
    let (root, dir) = archive("file-link");
    let outside = root.path().join("outside.txt");
    fs::write(&outside, b"OUTSIDE-FILE Kernel panic - not syncing: x")
        .unwrap_or_else(|e| panic!("{e:?}"));
    fs::create_dir_all(dir.join("boot")).unwrap_or_else(|e| panic!("{e:?}"));
    symlink(&outside, dir.join("boot/dmesg.txt")).unwrap_or_else(|e| panic!("{e:?}"));
    let efi = dir.join("efi/3");
    fs::create_dir_all(&efi).unwrap_or_else(|e| panic!("{e:?}"));
    symlink(&outside, efi.join("dmesg.txt")).unwrap_or_else(|e| panic!("{e:?}"));
    let (n, got) = forwarded(&dir, &root.path().join("seen"));
    assert_eq!(n, Ok(0), "followed a symbolic link: {got:?}");
}

#[test]
fn unreadable_files_are_skipped_and_an_unreadable_folder_is_an_error_not_a_panic() {
    let (root, dir) = archive("unreadable");
    let locked = boot_log(&dir, "locked", b"LOCKED");
    boot_log(&dir, "open", b"OPEN");
    fs::set_permissions(&locked, fs::Permissions::from_mode(0o000))
        .unwrap_or_else(|e| panic!("{e:?}"));
    let (n, got) = forwarded(&dir, &root.path().join("seen"));
    assert_eq!(n, Ok(1), "{got:?}");
    assert_eq!(got, ["OPEN"]);

    fs::set_permissions(&dir, fs::Permissions::from_mode(0o000))
        .unwrap_or_else(|e| panic!("{e:?}"));
    let r = forwarded(&dir, &root.path().join("seen2"));
    fs::set_permissions(&dir, fs::Permissions::from_mode(0o755))
        .unwrap_or_else(|e| panic!("{e:?}"));
    assert!(r.0.is_err(), "{r:?}");
}

#[test]
fn a_missing_folder_is_no_logs_and_a_file_in_its_place_is_an_error() {
    let root = TempDir::new("missing");
    assert_eq!(
        forwarded(&root.path().join("none"), &root.path().join("seen")).0,
        Ok(0)
    );
    let file = root.path().join("file");
    fs::write(&file, b"x").unwrap_or_else(|e| panic!("{e:?}"));
    assert!(forwarded(&file, &root.path().join("seen")).0.is_err());
}

#[test]
fn a_seen_list_that_cannot_be_written_is_an_error_after_forwarding() {
    let (root, dir) = archive("seen-dir");
    boot_log(&dir, "1", b"Kernel panic - not syncing: x");
    let seen = root.path().join("seen");
    fs::create_dir_all(&seen).unwrap_or_else(|e| panic!("{e:?}"));
    let (n, got) = forwarded(&dir, &seen);
    assert_eq!(got.len(), 1);
    assert!(n.is_err(), "{n:?}");
}

#[test]
#[ignore = "D270 known bug: when send refuses a log, the logs already forwarded in the same run are not remembered"]
fn logs_forwarded_before_a_refusal_are_remembered() {
    let (root, dir) = archive("refusal");
    for n in ["1", "2", "3"] {
        boot_log(&dir, n, format!("log {n}").as_bytes());
    }
    let seen = root.path().join("seen");
    // Newest first: "3" is forwarded, then "2" is refused.
    let mut count = 0;
    let r = pstore::scan(&dir, &seen, |_| {
        count += 1;
        if count == 2 {
            Err("daemon refused".into())
        } else {
            Ok(())
        }
    });
    assert!(r.is_err());
    let (_, again) = forwarded(&dir, &seen);
    assert!(
        !again.contains(&"log 3".to_owned()),
        "log 3 forwarded twice: {again:?}"
    );
}

// ---------------------------------------------------------- binary garbage

#[test]
fn binary_garbage_is_forwarded_as_lossy_text_and_gives_no_panic() {
    let (root, dir) = archive("binary");
    let mut rng = Rng(0x9e37_79b9_7f4a_7c15);
    let mut samples: Vec<Vec<u8>> = vec![
        vec![0],
        vec![0; 4096],
        b"\x1b[31mKernel panic - not syncing: red\x1b[0m\n".to_vec(),
        (0u8..=31).collect(),
        vec![0xff, 0xfe, 0xfd, 0xc3, 0x28, 0xa0, 0xa1, 0xe0, 0x80, 0x80],
        b"\x1f\x8b\x08\x00compressed gzip bytes".to_vec(),
        b"\x28\xb5\x2f\xfdzstd".to_vec(),
    ];
    for len in [1, 7, 64, 1000, 70_000] {
        samples.push(rng.bytes(len));
    }
    for (i, data) in samples.iter().enumerate() {
        boot_log(&dir, &format!("s{i:02}"), data);
    }
    // Compressed-looking and console files with the names of pstore backends.
    fs::write(dir.join("dmesg-efi-170000000001"), rng.bytes(5000))
        .unwrap_or_else(|e| panic!("{e:?}"));
    fs::write(dir.join("dmesg-ramoops-1.enc.z"), rng.bytes(5000))
        .unwrap_or_else(|e| panic!("{e:?}"));
    fs::write(
        dir.join("console-ramoops-0"),
        b"Kernel panic - not syncing: console",
    )
    .unwrap_or_else(|e| panic!("{e:?}"));
    fs::write(
        dir.join("pmsg-ramoops-0"),
        b"Kernel panic - not syncing: pmsg",
    )
    .unwrap_or_else(|e| panic!("{e:?}"));
    let started = Instant::now();
    let (n, got) = forwarded(&dir, &root.path().join("seen"));
    within_budget(started);
    assert_eq!(
        n,
        Ok(samples.len() + 2),
        "console and pmsg files are not dmesg logs"
    );
    for text in &got {
        assert!(
            text.len() <= TAIL_BYTES as usize * LOSSY_GROWTH,
            "{}",
            text.len()
        );
        assert!(!text.contains("console") && !text.contains("pmsg"));
        if let Some(c) = report(text) {
            assert!(c.frames.len() <= MAX_FRAMES);
            let all = all_text(&c);
            assert!(!all.contains('\u{1b}'), "escape byte in report");
            assert!(
                !all.chars().any(|ch| ch.is_control() && ch != '\n'),
                "{all}"
            );
        }
    }
}

#[test]
fn ansi_escapes_and_control_bytes_around_frames_do_not_reach_the_report() {
    let text = "\x1b[31mKernel panic - not syncing: x\x1b[0m\nCPU: 0 Not tainted \x1b[1m6.12.0-1-default\x1b[0m #1\nCall Trace:\n \x1b[32mdump_stack_lvl+0x5d/0x80\x1b[0m\n\x07vpanic+0x1/0x2\x00\n ok_fn+0x1/0x2\n";
    let c = report(text).unwrap_or_else(|| panic!("missing value"));
    let all = all_text(&c);
    assert!(
        !all.contains('\u{1b}') && !all.contains('\u{7}') && !all.contains('\0'),
        "{all}"
    );
    assert!(
        functions(&c).contains(&"ok_fn".to_owned()),
        "{:?}",
        functions(&c)
    );
    for f in functions(&c) {
        assert!(!f.chars().any(char::is_control), "{f:?}");
    }
}

#[test]
fn nul_bytes_inside_the_failure_marker_hide_it_rather_than_crash() {
    assert_eq!(
        report("Kernel pa\0nic - not syncing: x\nCall Trace:\n a+0x1/0x2\n"),
        None
    );
    let c = report("Kernel panic - not syncing: x\0\0\nCall Trace:\n a+0x1/0x2\n")
        .unwrap_or_else(|| panic!("missing value"));
    assert_eq!(functions(&c), ["a"]);
}

#[test]
fn huge_and_binary_traces_keep_the_frame_limit() {
    let mut text = "Kernel panic - not syncing: x\nCall Trace:\n".to_owned();
    for i in 0..20_000 {
        text.push_str(&format!(" f{i}+0x1/0x2 [m{}]\n", i % 7));
    }
    let started = Instant::now();
    let c = report(&text).unwrap_or_else(|| panic!("missing value"));
    within_budget(started);
    assert_eq!(c.frames.len(), MAX_FRAMES);
}

// ---------------------------------------------------------- personal data

#[test]
fn personal_data_in_a_realistic_panic_log_never_reaches_the_report() {
    let s = Secrets::new();
    let log = panic_with_secrets(&s);
    let c = report(&log).unwrap_or_else(|| panic!("missing value"));
    assert_eq!(c.reason.as_deref(), Some("panic"));
    assert_eq!(c.version.as_deref(), Some("6.12.0-1-default"));
    assert_eq!(
        functions(&c),
        [
            "dump_stack_lvl",
            "amdgpu_job_run",
            "drm_sched_main",
            "kthread",
            "ret_from_fork"
        ]
    );
    let all = all_text(&c);
    for (label, needle) in s.needles() {
        assert!(!all.contains(needle), "{label} leaked: {all}");
    }
    for word in [
        "Acme",
        "Board",
        "Command line",
        "Hardware name",
        "Comm",
        "1234",
    ] {
        assert!(!all.contains(word), "{word} leaked: {all}");
    }
}

#[test]
fn personal_data_stays_out_of_the_report_kept_on_the_device() {
    let s = Secrets::new();
    let root = TempDir::new("collector");
    let c = collector(root.path()).unwrap_or_else(|| panic!("missing value"));
    let id = c
        .kernel(&panic_with_secrets(&s), 1_800_000_000)
        .unwrap_or_else(|e| panic!("{e:?}"))
        .unwrap_or_else(|| panic!("missing value"));
    let stored = c.spool.get(&id).unwrap_or_else(|| panic!("missing value"));
    let mut all = all_text(&stored.crash);
    // Everything written under the state folder, as a person would read it.
    let mut stack = vec![root.path().to_path_buf()];
    while let Some(d) = stack.pop() {
        for entry in fs::read_dir(&d)
            .unwrap_or_else(|e| panic!("{e:?}"))
            .flatten()
        {
            let p = entry.path();
            if p.is_dir() {
                stack.push(p);
            } else if let Ok(bytes) = fs::read(&p) {
                all.push_str(&String::from_utf8_lossy(&bytes));
            }
        }
    }
    for (label, needle) in s.needles() {
        assert!(!all.contains(needle), "{label} leaked: {all}");
    }
    // The same panic handed over again waits only once.
    assert_eq!(
        c.kernel(&panic_with_secrets(&s), 1_800_000_100)
            .unwrap_or_else(|e| panic!("{e:?}")),
        None
    );
}

#[test]
fn the_whole_chain_from_saved_files_to_kept_reports_leaks_nothing() {
    let s = Secrets::new();
    let (root, dir) = archive("chain");
    let log = panic_with_secrets(&s);
    boot_log(&dir, "1766300000", log.as_bytes());
    fs::write(dir.join("dmesg-ramoops-0"), log.replace('\n', "\r\n"))
        .unwrap_or_else(|e| panic!("{e:?}"));
    let efi = dir.join("1766400000/168");
    fs::create_dir_all(&efi).unwrap_or_else(|e| panic!("{e:?}"));
    fs::write(
        efi.join("dmesg.txt"),
        format!("{}\n{log}", "noise\n".repeat(20_000)),
    )
    .unwrap_or_else(|e| panic!("{e:?}"));
    let c = collector(root.path()).unwrap_or_else(|| panic!("missing value"));
    let mut kept = 0;
    let n = pstore::scan(&dir, &root.path().join("seen"), |text| {
        if c.kernel(text, 1_800_000_000)
            .map_err(|e| e.to_string())?
            .is_some()
        {
            kept += 1;
        }
        Ok(())
    })
    .unwrap_or_else(|e| panic!("{e:?}"));
    assert_eq!(n, 3);
    assert_eq!(kept, 1, "the same panic from three files is kept once");
    for r in c.spool.reports() {
        let all = all_text(&r.crash);
        for (label, needle) in s.needles() {
            assert!(!all.contains(needle), "{label} leaked: {all}");
        }
    }
}

#[test]
fn secrets_shaped_like_versions_modules_or_frames_are_dropped_or_scrubbed() {
    let s = Secrets::new();
    let base = "Kernel panic - not syncing: x\nCPU: 0 Not tainted VERSION #1\nCall Trace:\n <TASK>\n dump_stack_lvl+0x5d/0x80\n";
    for v in [
        s.email.clone(),
        format!("6.12{}", s.email),
        s.ipv4.clone(),
        format!("6.1.{}", s.mac),
        format!("6.12.{}", s.home),
        "6.12.34600000123".to_owned(),
    ] {
        let c = report(&base.replace("VERSION", &v)).unwrap_or_else(|| panic!("missing value"));
        let all = all_text(&c);
        for (label, needle) in s.needles() {
            assert!(
                !all.contains(needle),
                "version {v:?}: {label} leaked: {all}"
            );
        }
    }
    for frame in [
        s.email.clone(),
        format!("a{}", s.home),
        s.ipv4.clone(),
        format!("f.{}", s.ipv4),
        s.mac.clone(),
        s.ipv6.clone(),
        s.uuid.clone(),
        s.phone.replace(['+', ' '], ""),
    ] {
        let text = format!("{base} {frame}+0x1/0x2\n next_fn+0x1/0x2 [{}]\n", s.ipv4);
        let c = report(&text).unwrap_or_else(|| panic!("missing value"));
        let all = all_text(&c);
        for (label, needle) in s.needles() {
            assert!(
                !all.contains(needle),
                "frame {frame:?}: {label} leaked: {all}"
            );
        }
    }
}

#[test]
fn a_saved_file_name_with_personal_data_is_not_part_of_the_report() {
    let s = Secrets::new();
    let (root, dir) = archive("name-secret");
    boot_log(&dir, &s.user, panic_with_secrets(&s).as_bytes());
    let seen = root.path().join("seen");
    let (_, got) = forwarded(&dir, &seen);
    assert_eq!(got.len(), 1);
    let c = report(&got[0]).unwrap_or_else(|| panic!("missing value"));
    assert!(!all_text(&c).contains(s.user.as_str()));
}

#[test]
#[ignore = "D270 known bug: an IPv4 address glued to a letter in a frame name is kept in the report"]
fn an_ipv4_address_glued_to_a_letter_in_a_frame_name_is_scrubbed() {
    let s = Secrets::new();
    let text = format!(
        "Kernel panic - not syncing: x\nCall Trace:\n f{}+0x1/0x2\n",
        s.ipv4
    );
    let c = report(&text).unwrap_or_else(|| panic!("missing value"));
    let all = all_text(&c);
    assert!(!all.contains(s.ipv4.as_str()), "IPv4 leaked: {all}");
}
