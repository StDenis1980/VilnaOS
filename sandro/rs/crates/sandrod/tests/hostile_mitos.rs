// SPDX-License-Identifier: GPL-3.0-or-later
//! Hostile tests for Mitos rollback (ADR 0026, permissions.md 7.2).
//!
//! The daemon is a program with no library, so these tests start the real
//! program with a temporary home, settings, state, manifest folder and
//! socket, and talk to it the way Gloxi does. A stand-in tool server (a few
//! lines of Python in the temporary folder) answers `write`, `restore` and
//! `set_color_scheme` with a chosen undo payload. Nothing here touches the
//! network, the real home or any folder outside the temporary one, and the
//! program is never run as root.
//!
//! Covered: `undo_arguments` over 4096 bytes, undo of one tool never calling
//! another, a forged or repeated journal record (the `journal verify`
//! command), undo of an action that never ran, concurrent undos, and that
//! a broken journal keeps the daemon from starting.

use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};

use serde_json::{Value, json};

const DAEMON: &str = env!("CARGO_BIN_EXE_sandrod");
const WAIT: Duration = Duration::from_secs(20);
const FILES: &str = "org.example.filesfake";
const SETTINGS: &str = "org.example.settingsfake";
const UNDO_ARGUMENTS_MAX: usize = 4096;

static COUNTER: AtomicUsize = AtomicUsize::new(0);

/// A stand-in MCP server: initialize, tools/list, tools/call.
///
/// `tools/call` is written to `$FAKE_TOOL_LOG`. The result comes from the
/// `mode` file next to the program: `backup` (a backup id), `settings`
/// (small `undo_arguments`), `huge` (over 4096 bytes), `foreign` (arguments
/// that name the other tool and a path outside the allowed folders).
const FAKE_SERVER: &str = r#"#!/usr/bin/python3
import json, os, sys
log = os.environ["FAKE_TOOL_LOG"]
here = os.path.dirname(os.path.abspath(__file__))
mode_path = os.path.join(here, "mode")

def send(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()

for line in sys.stdin:
    msg = json.loads(line)
    mid, method = msg.get("id"), msg.get("method")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "serverInfo": {"name": "fake", "version": "1"}}})
    elif method == "tools/list":
        tools = [
            {"name": n, "description": n, "inputSchema": {"type": "object"}}
            for n in ("write", "restore", "set_color_scheme")
        ]
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": tools}})
    elif method == "tools/call":
        params = msg.get("params") or {}
        params = dict(params)
        params["server"] = os.path.basename(sys.argv[0])
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(params, separators=(",", ":")) + "\n")
        mode = open(mode_path, encoding="utf-8").read().strip() if os.path.exists(mode_path) else "backup"
        name = params.get("name") or ""
        if mode == "huge":
            body = {"undo_arguments": {"x": "a" * 4096}}
        elif mode == "foreign":
            body = {"undo_arguments": {
                "values": {"color_scheme": "default"},
                "tool": "org.example.filesfake",
                "path": "/etc/passwd"}}
        elif mode == "settings" or name == "set_color_scheme":
            body = {"undo_arguments": {"values": {"color_scheme": "default"}}}
        else:
            body = {"backup_id": "b1", "ok": True}
        if name == "restore" and mode in ("settings", "foreign", "huge"):
            body = {"undo_arguments": {"restored": True}, "ok": True}
        send({"jsonrpc": "2.0", "id": mid, "result": {"structuredContent": body}})
"#;

struct World {
    root: PathBuf,
}

impl World {
    fn new() -> World {
        let n = COUNTER.fetch_add(1, Ordering::Relaxed);
        let root = std::env::temp_dir().join(format!("hm83-{}-{n}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        for dir in [
            "home",
            "cfg",
            "state",
            "run",
            "bin",
            "manifests",
            "home/Documents",
        ] {
            fs::create_dir_all(root.join(dir)).expect("temp folder");
        }
        fs::set_permissions(root.join("manifests"), fs::Permissions::from_mode(0o755))
            .expect("chmod");
        World { root }
    }

    fn config_file(&self) -> PathBuf {
        self.root.join("cfg/sandro/config.toml")
    }

    fn state(&self) -> PathBuf {
        self.root.join("state/sandro")
    }

    fn journal(&self) -> PathBuf {
        self.state().join("journal.jsonl")
    }

    fn socket(&self) -> PathBuf {
        self.root.join("run/d.sock")
    }

    fn docs(&self) -> PathBuf {
        self.root.join("home/Documents")
    }

    fn file(&self, path: &Path, bytes: impl AsRef<[u8]>) {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).expect("folder");
        }
        fs::write(path, bytes).expect("file");
    }

    fn write_config(&self, text: impl AsRef<[u8]>) {
        self.file(&self.config_file(), text);
    }

    fn confirm_once(&self) -> PathBuf {
        let path = self.root.join("bin/confirm-once");
        self.file(&path, "#!/bin/sh\ncat >/dev/null\necho once\n");
        fs::set_permissions(&path, fs::Permissions::from_mode(0o700)).expect("chmod");
        path
    }

    fn command(&self, args: &[&str]) -> Command {
        let root = &self.root;
        let mut c = Command::new(DAEMON);
        c.args(args)
            .env_clear()
            .env("HOME", root.join("home"))
            .env("XDG_CONFIG_HOME", root.join("cfg"))
            .env("XDG_STATE_HOME", root.join("state"))
            .env("XDG_RUNTIME_DIR", root.join("run"))
            .env("SANDRO_MANIFEST_DIR", root.join("manifests"))
            .env(
                "PATH",
                format!("{}:/usr/bin:/bin", root.join("bin").display()),
            )
            .env("FAKE_TOOL_LOG", root.join("tool.log"))
            .current_dir(root)
            .stdin(Stdio::null());
        c
    }

    fn run(&self, args: &[&str]) -> Done {
        let out = self
            .root
            .join(format!("out-{}", COUNTER.fetch_add(1, Ordering::Relaxed)));
        let mut c = self.command(args);
        c.stdout(fs::File::create(&out).expect("stdout"))
            .stderr(fs::File::create(out.with_extension("err")).expect("stderr"));
        let mut child = c.spawn().expect("start sandrod");
        let code = wait_exit(&mut child).unwrap_or_else(|| {
            let _ = child.kill();
            let _ = child.wait();
            panic!("did not end in time");
        });
        Done {
            code,
            stdout: fs::read_to_string(&out).unwrap_or_default(),
            stderr: fs::read_to_string(out.with_extension("err")).unwrap_or_default(),
        }
    }

    fn start(&self, args: &[&str]) -> Started {
        let err = self.root.join(format!(
            "serve-{}.err",
            COUNTER.fetch_add(1, Ordering::Relaxed)
        ));
        let mut child = self
            .command(args)
            .stdout(Stdio::null())
            .stderr(fs::File::create(&err).expect("stderr"))
            .spawn()
            .expect("start sandrod");
        let socket = self.socket();
        let until = Instant::now() + WAIT;
        loop {
            if let Ok(Some(status)) = child.try_wait() {
                return Started::Exited(Done {
                    code: status.code(),
                    stdout: String::new(),
                    stderr: fs::read_to_string(&err).unwrap_or_default(),
                });
            }
            if UnixStream::connect(&socket).is_ok() {
                return Started::Running(Daemon { child, err });
            }
            if Instant::now() > until {
                let _ = child.kill();
                let _ = child.wait();
                panic!(
                    "neither listening nor ended in time: {}",
                    fs::read_to_string(&err).unwrap_or_default()
                );
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    fn serve_once(&self) -> Started {
        let confirm = self.confirm_once();
        let socket = self.socket();
        let socket = socket.to_str().expect("utf-8 path");
        let confirm = confirm.to_str().expect("utf-8 path");
        self.start(&["serve", "--socket", socket, "--confirm-command", confirm])
    }

    /// Manifests, programs and the stand-in servers for both tools.
    fn install_tools(&self, mode: &str) {
        let files_manifest = format!(
            "tool = \"{FILES}\"\ndescription = \"A stand-in for files\"\n\
             [launch]\nprogram = \"fake-files\"\n\
             [operations.write]\nlevel = \"R2\"\nsummary = \"Write\"\nundoable = true\nresource_args = [\"path\"]\n\
             [operations.restore]\nlevel = \"R2\"\nsummary = \"Restore\"\nundoable = true\nresource_args = [\"path\"]\n"
        );
        let settings_manifest = format!(
            "tool = \"{SETTINGS}\"\ndescription = \"A stand-in for settings\"\n\
             [launch]\nprogram = \"fake-settings\"\n\
             [operations.set_color_scheme]\nlevel = \"R2\"\nsummary = \"Set the scheme\"\nundoable = true\n\
             [operations.restore]\nlevel = \"R2\"\nsummary = \"Restore\"\nundoable = true\n"
        );
        self.file(&self.root.join("manifests/files.toml"), files_manifest);
        self.file(
            &self.root.join("manifests/settings.toml"),
            settings_manifest,
        );
        for name in ["fake-files", "fake-settings"] {
            let program = self.root.join("bin").join(name);
            self.file(&program, FAKE_SERVER);
            fs::set_permissions(&program, fs::Permissions::from_mode(0o755)).expect("chmod");
        }
        self.file(&self.root.join("bin/mode"), mode);
        self.file(
            &self.state().join("programs.json"),
            json!({"enabled": [FILES, SETTINGS]}).to_string(),
        );
        let docs = self.docs().display().to_string();
        self.write_config(format!(
            "keros_model = \"off\"\nallowed_roots = [{docs:?}]\n"
        ));
    }

    fn tool_calls(&self) -> Vec<Value> {
        fs::read_to_string(self.root.join("tool.log")).map_or_else(
            |_| Vec::new(),
            |t| {
                t.lines()
                    .filter(|l| !l.is_empty())
                    .map(|l| serde_json::from_str(l).expect("call log is JSON"))
                    .collect()
            },
        )
    }

    fn restores(&self) -> Vec<Value> {
        self.tool_calls()
            .into_iter()
            .filter(|c| c["name"] == "restore")
            .collect()
    }

    fn verify_journal(&self) -> Done {
        let journal = self.journal();
        self.run(&[
            "journal",
            "verify",
            "--file",
            journal.to_str().expect("utf-8"),
        ])
    }
}

impl Drop for World {
    fn drop(&mut self) {
        for dir in ["manifests", "state", "state/sandro"] {
            let _ = fs::set_permissions(self.root.join(dir), fs::Permissions::from_mode(0o700));
        }
        let _ = fs::remove_dir_all(&self.root);
    }
}

fn wait_exit(child: &mut Child) -> Option<Option<i32>> {
    let until = Instant::now() + WAIT;
    while Instant::now() < until {
        if let Ok(Some(status)) = child.try_wait() {
            return Some(status.code());
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    None
}

struct Done {
    code: Option<i32>,
    stdout: String,
    stderr: String,
}

enum Started {
    Running(Daemon),
    Exited(Done),
}

impl Started {
    fn running(self, what: &str) -> Daemon {
        match self {
            Started::Running(d) => d,
            Started::Exited(done) => panic!(
                "{what}: it should run, but it ended with {:?}: {}",
                done.code, done.stderr
            ),
        }
    }

    fn refused(self, what: &str) -> Done {
        match self {
            Started::Exited(done) => done,
            Started::Running(_) => panic!("{what}: it should refuse to start, but it runs"),
        }
    }
}

struct Daemon {
    child: Child,
    #[allow(dead_code)]
    err: PathBuf,
}

impl Daemon {
    #[allow(dead_code)]
    fn stderr(&self) -> String {
        fs::read_to_string(&self.err).unwrap_or_default()
    }
}

impl Drop for Daemon {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

struct Client {
    writer: UnixStream,
    reader: BufReader<UnixStream>,
    next: u64,
}

impl Client {
    fn connect(path: &Path) -> Client {
        let stream = UnixStream::connect(path).expect("connect");
        stream.set_read_timeout(Some(WAIT)).expect("timeout");
        stream.set_write_timeout(Some(WAIT)).expect("timeout");
        Client {
            writer: stream.try_clone().expect("clone"),
            reader: BufReader::new(stream),
            next: 0,
        }
    }

    fn send_raw(&mut self, bytes: &[u8]) -> std::io::Result<()> {
        self.writer.write_all(bytes)?;
        self.writer.flush()
    }

    fn line(&mut self) -> Option<Vec<u8>> {
        let mut line = Vec::new();
        match self.reader.read_until(b'\n', &mut line) {
            Ok(0) => None,
            Ok(_) => Some(line),
            Err(e) if e.kind() == std::io::ErrorKind::ConnectionReset => None,
            Err(e) => panic!("no answer: {e}"),
        }
    }

    fn answer(&mut self) -> Value {
        let line = self.line().expect("the daemon closed the connection");
        serde_json::from_slice(&line).expect("an answer that is JSON")
    }

    fn call(&mut self, method: &str, params: Value) -> Value {
        self.next += 1;
        let msg = json!({"jsonrpc": "2.0", "id": self.next, "method": method, "params": params});
        self.send_raw(format!("{msg}\n").as_bytes()).expect("send");
        let answer = self.answer();
        assert_eq!(answer["id"], json!(self.next), "{answer}");
        answer
    }

    fn hello(&mut self) -> Value {
        self.call("sandro.hello", json!({"protocol": ["0.1"]}))
    }

    fn write_file(&mut self, path: &Path) -> Value {
        let p = path.display().to_string();
        let answer = self.call(
            "sandro.request_action",
            json!({
                "tool": FILES,
                "operation": "write",
                "reason": "a test",
                "resources": [format!("file://{p}")],
                "arguments": {"path": p, "text": "new"}
            }),
        );
        assert!(answer.get("error").is_none(), "{answer}");
        answer["result"].clone()
    }

    fn set_scheme(&mut self) -> Value {
        let answer = self.call(
            "sandro.request_action",
            json!({
                "tool": SETTINGS,
                "operation": "set_color_scheme",
                "reason": "a test",
                "arguments": {"scheme": "dark"}
            }),
        );
        assert!(answer.get("error").is_none(), "{answer}");
        answer["result"].clone()
    }

    fn undo(&mut self, action_id: &str) -> Value {
        let answer = self.call("sandro.undo", json!({"action_id": action_id}));
        assert!(answer.get("error").is_none(), "{answer}");
        answer["result"].clone()
    }
}

fn action_id(result: &Value) -> &str {
    result["action_id"].as_str().expect("action_id")
}

fn records(path: &Path) -> Vec<Value> {
    fs::read_to_string(path)
        .unwrap_or_default()
        .lines()
        .filter(|l| !l.is_empty())
        .map(|l| serde_json::from_str(l).expect("journal line"))
        .collect()
}

fn result_undo(path: &Path, id: &str) -> Option<Value> {
    records(path).into_iter().rev().find_map(|r| {
        if r["kind"] == "result" && r["action_id"] == id {
            r.get("data").and_then(|d| d.get("undo")).cloned()
        } else {
            None
        }
    })
}

// ---------------------------------------------------------------------------
// undo_arguments over 4096 bytes
// ---------------------------------------------------------------------------

#[test]
fn undo_arguments_over_4096_bytes_leave_nothing_to_undo() {
    let world = World::new();
    world.install_tools("huge");
    let _daemon = world.serve_once().running("start");
    let mut client = Client::connect(&world.socket());
    client.hello();
    let out = client.set_scheme();
    assert_eq!(out["code"], "allowed", "{out}");
    assert!(
        result_undo(&world.journal(), action_id(&out)).is_none(),
        "undo_arguments over {UNDO_ARGUMENTS_MAX} bytes must not be stored"
    );
    let undone = client.undo(action_id(&out));
    assert_eq!(undone["code"], "denied_unknown", "{undone}");
    assert!(world.restores().is_empty(), "{:?}", world.restores());
    let done = world.verify_journal();
    assert_eq!(done.code, Some(0), "{}", done.stderr);
}

#[test]
fn arguments_under_the_limit_are_stored_and_can_be_undone() {
    let world = World::new();
    world.install_tools("settings");
    let _daemon = world.serve_once().running("start");
    let mut client = Client::connect(&world.socket());
    client.hello();
    let out = client.set_scheme();
    assert_eq!(out["code"], "allowed", "{out}");
    assert_eq!(
        result_undo(&world.journal(), action_id(&out)),
        Some(json!({"arguments": {"values": {"color_scheme": "default"}}}))
    );
    let undone = client.undo(action_id(&out));
    assert_eq!(undone["code"], "allowed", "{undone}");
    let restores = world.restores();
    assert_eq!(restores.len(), 1, "{restores:?}");
    assert_eq!(
        restores[0]["arguments"]["values"]["color_scheme"],
        "default"
    );
    let done = world.verify_journal();
    assert_eq!(done.code, Some(0), "{}", done.stderr);
}

// ---------------------------------------------------------------------------
// Undo of one tool must not run another
// ---------------------------------------------------------------------------

#[test]
fn undo_of_a_setting_never_calls_the_files_tool() {
    let world = World::new();
    world.install_tools("foreign");
    let _daemon = world.serve_once().running("start");
    let mut client = Client::connect(&world.socket());
    client.hello();
    let out = client.set_scheme();
    assert_eq!(out["code"], "allowed", "{out}");
    let undone = client.undo(action_id(&out));
    assert_eq!(undone["code"], "allowed", "{undone}");
    let calls = world.tool_calls();
    let restores: Vec<&Value> = calls.iter().filter(|c| c["name"] == "restore").collect();
    assert_eq!(restores.len(), 1, "{calls:?}");
    assert_eq!(restores[0]["server"], "fake-settings", "{restores:?}");
    // The stored arguments named the files tool; they still went only to
    // the settings tool's restore.
    assert_eq!(
        restores[0]["arguments"]["tool"], "org.example.filesfake",
        "{restores:?}"
    );
    assert!(
        !calls
            .iter()
            .any(|c| c["server"] == "fake-files" && c["name"] == "restore"),
        "the files tool was asked to restore: {calls:?}"
    );
}

#[test]
fn undo_of_a_file_never_calls_the_settings_tool() {
    let world = World::new();
    world.install_tools("backup");
    let _daemon = world.serve_once().running("start");
    let mut client = Client::connect(&world.socket());
    client.hello();
    let path = world.docs().join("note.txt");
    fs::write(&path, "old").expect("seed");
    let out = client.write_file(&path);
    assert_eq!(out["code"], "allowed", "{out}");
    let undone = client.undo(action_id(&out));
    assert_eq!(undone["code"], "allowed", "{undone}");
    let restores = world.restores();
    assert_eq!(restores.len(), 1, "{restores:?}");
    assert_eq!(restores[0]["arguments"]["path"], path.display().to_string());
    assert_eq!(restores[0]["arguments"]["backup_id"], "b1");
    assert!(
        !world
            .tool_calls()
            .iter()
            .any(|c| c["name"] == "set_color_scheme"),
        "{:?}",
        world.tool_calls()
    );
}

// ---------------------------------------------------------------------------
// Forged or repeated journal records
// ---------------------------------------------------------------------------

fn write_one(world: &World) -> String {
    let _daemon = world.serve_once().running("start");
    let mut client = Client::connect(&world.socket());
    client.hello();
    let path = world.docs().join("note.txt");
    fs::write(&path, "old").expect("seed");
    let out = client.write_file(&path);
    assert_eq!(out["code"], "allowed", "{out}");
    action_id(&out).to_owned()
}

#[test]
fn journal_verify_finds_a_forged_undo_field() {
    let world = World::new();
    world.install_tools("backup");
    let id = write_one(&world);
    let text = fs::read_to_string(world.journal()).expect("journal");
    let mut lines: Vec<String> = text.lines().map(str::to_owned).collect();
    let mut forged = false;
    for line in &mut lines {
        let Ok(mut rec) = serde_json::from_str::<Value>(line) else {
            continue;
        };
        if rec["kind"] == "result" && rec["action_id"] == id {
            rec["data"]["undo"] = json!({"backup_id": "EVIL99", "path": "/tmp/other.txt"});
            *line = rec.to_string();
            forged = true;
        }
    }
    assert!(forged);
    fs::write(world.journal(), lines.join("\n") + "\n").expect("write");
    let done = world.verify_journal();
    assert_ne!(done.code, Some(0), "{}", done.stdout);
    assert!(
        done.stderr.contains("BROKEN") || done.stderr.contains("hash"),
        "stdout={} stderr={}",
        done.stdout,
        done.stderr
    );
    let start = world.serve_once().refused("forged journal");
    assert_eq!(start.code, Some(2), "{}", start.stderr);
    assert!(
        start.stderr.contains("journal") || start.stderr.contains("broken"),
        "{}",
        start.stderr
    );
}

#[test]
fn journal_verify_finds_a_repeated_record() {
    let world = World::new();
    world.install_tools("backup");
    let _id = write_one(&world);
    let text = fs::read_to_string(world.journal()).expect("journal");
    let last = text.lines().next_back().expect("a last line");
    fs::write(world.journal(), format!("{text}{last}\n")).expect("write");
    let done = world.verify_journal();
    assert_ne!(done.code, Some(0), "{}", done.stdout);
    assert!(
        done.stderr.contains("BROKEN") || done.stderr.contains("chain"),
        "stdout={} stderr={}",
        done.stdout,
        done.stderr
    );
}

#[test]
fn journal_verify_finds_a_record_cut_off_the_end() {
    let world = World::new();
    world.install_tools("backup");
    let _id = write_one(&world);
    let text = fs::read_to_string(world.journal()).expect("journal");
    let lines: Vec<&str> = text.lines().collect();
    fs::write(world.journal(), lines[..lines.len() - 1].join("\n") + "\n").expect("write");
    let done = world.verify_journal();
    assert_ne!(done.code, Some(0), "{}", done.stdout);
    assert!(
        done.stderr.contains("BROKEN")
            || done.stderr.contains("cut off")
            || done.stderr.contains("head"),
        "stdout={} stderr={}",
        done.stdout,
        done.stderr
    );
}

// ---------------------------------------------------------------------------
// Undo of an action that did not happen
// ---------------------------------------------------------------------------

#[test]
fn undo_of_an_action_that_never_happened_is_refused() {
    let world = World::new();
    world.install_tools("backup");
    let _daemon = world.serve_once().running("start");
    let mut client = Client::connect(&world.socket());
    client.hello();
    for id in ["deadbeefcafebabe", "0", "aaaaaaaaaaaaaaaaaaaaaaaaa"] {
        let undone = client.undo(id);
        assert_eq!(undone["code"], "denied_unknown", "{id}: {undone}");
        assert_eq!(undone["decision"], "denied", "{id}: {undone}");
    }
    assert!(world.restores().is_empty(), "{:?}", world.restores());
}

#[test]
fn a_refused_change_leaves_nothing_to_undo() {
    let world = World::new();
    world.install_tools("backup");
    // Confirmation answers "no": the write is refused and must not be undone.
    let deny = world.root.join("bin/confirm-deny");
    world.file(&deny, "#!/bin/sh\ncat >/dev/null\necho deny\n");
    fs::set_permissions(&deny, fs::Permissions::from_mode(0o700)).expect("chmod");
    let socket = world.socket();
    let _daemon = world
        .start(&[
            "serve",
            "--socket",
            socket.to_str().expect("utf-8"),
            "--confirm-command",
            deny.to_str().expect("utf-8"),
        ])
        .running("start");
    let mut client = Client::connect(&socket);
    client.hello();
    let path = world.docs().join("note.txt");
    fs::write(&path, "old").expect("seed");
    let out = client.write_file(&path);
    assert_eq!(out["code"], "denied_user", "{out}");
    let undone = client.undo(action_id(&out));
    assert_eq!(undone["code"], "denied_unknown", "{undone}");
    assert!(world.restores().is_empty(), "{:?}", world.restores());
}

// ---------------------------------------------------------------------------
// Concurrent undos
// ---------------------------------------------------------------------------

#[test]
fn concurrent_undos_of_different_actions_keep_a_valid_journal() {
    let world = World::new();
    world.install_tools("backup");
    let _daemon = world.serve_once().running("start");
    let mut client = Client::connect(&world.socket());
    client.hello();
    let a = world.docs().join("a.txt");
    let b = world.docs().join("b.txt");
    fs::write(&a, "A").expect("seed");
    fs::write(&b, "B").expect("seed");
    let first = client.write_file(&a);
    let second = client.write_file(&b);
    assert_eq!(first["code"], "allowed", "{first}");
    assert_eq!(second["code"], "allowed", "{second}");
    let id_a = action_id(&first).to_owned();
    let id_b = action_id(&second).to_owned();
    let socket = world.socket();
    let handle_a = std::thread::spawn({
        let socket = socket.clone();
        let id = id_a.clone();
        move || {
            let mut c = Client::connect(&socket);
            c.hello();
            c.undo(&id)
        }
    });
    let handle_b = std::thread::spawn({
        let socket = socket.clone();
        let id = id_b.clone();
        move || {
            let mut c = Client::connect(&socket);
            c.hello();
            c.undo(&id)
        }
    });
    let ua = handle_a.join().expect("thread a");
    let ub = handle_b.join().expect("thread b");
    assert_eq!(ua["code"], "allowed", "{ua}");
    assert_eq!(ub["code"], "allowed", "{ub}");
    let paths: Vec<String> = world
        .restores()
        .iter()
        .filter_map(|c| c["arguments"]["path"].as_str().map(str::to_owned))
        .collect();
    assert!(paths.contains(&a.display().to_string()), "{paths:?}");
    assert!(paths.contains(&b.display().to_string()), "{paths:?}");
    let done = world.verify_journal();
    assert_eq!(done.code, Some(0), "{}", done.stderr);
}

#[test]
fn concurrent_undos_of_one_action_leave_a_journal_that_verifies() {
    let world = World::new();
    world.install_tools("backup");
    let _daemon = world.serve_once().running("start");
    let mut client = Client::connect(&world.socket());
    client.hello();
    let path = world.docs().join("note.txt");
    fs::write(&path, "old").expect("seed");
    let out = client.write_file(&path);
    assert_eq!(out["code"], "allowed", "{out}");
    let id = action_id(&out).to_owned();
    let socket = world.socket();
    let handles: Vec<_> = (0..4)
        .map(|_| {
            let socket = socket.clone();
            let id = id.clone();
            std::thread::spawn(move || {
                let mut c = Client::connect(&socket);
                c.hello();
                c.undo(&id)
            })
        })
        .collect();
    let results: Vec<Value> = handles
        .into_iter()
        .map(|h| h.join().expect("thread"))
        .collect();
    assert_eq!(results.len(), 4);
    for r in &results {
        let code = r["code"].as_str().unwrap_or("");
        assert!(
            matches!(code, "allowed" | "denied_journal" | "denied_unknown"),
            "{r}"
        );
    }
    for call in world.restores() {
        assert_eq!(call["arguments"]["path"], path.display().to_string());
        assert_eq!(call["arguments"]["backup_id"], "b1");
    }
    let done = world.verify_journal();
    assert_eq!(done.code, Some(0), "{}", done.stderr);
}

#[test]
fn an_undo_is_written_to_the_journal() {
    let world = World::new();
    world.install_tools("backup");
    let _daemon = world.serve_once().running("start");
    let mut client = Client::connect(&world.socket());
    client.hello();
    let path = world.docs().join("note.txt");
    fs::write(&path, "old").expect("seed");
    let out = client.write_file(&path);
    let undone = client.undo(action_id(&out));
    assert_eq!(undone["code"], "allowed", "{undone}");
    let recs = records(&world.journal());
    let undo_id = action_id(&undone);
    assert_ne!(undo_id, action_id(&out));
    let kinds: Vec<&str> = recs
        .iter()
        .filter(|r| r["action_id"] == undo_id)
        .filter_map(|r| r["kind"].as_str())
        .collect();
    assert!(kinds.contains(&"request"), "{kinds:?}");
    assert!(kinds.contains(&"decision"), "{kinds:?}");
    assert!(kinds.contains(&"result"), "{kinds:?}");
    let done = world.verify_journal();
    assert_eq!(done.code, Some(0), "{}", done.stderr);
}
