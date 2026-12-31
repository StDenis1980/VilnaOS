// SPDX-License-Identifier: GPL-3.0-or-later
//! sandrod: the Sandro service Gloxi talks to over a Unix socket.
//!
//! Steps 2-3 of the Rust plan (docs/adr/0013-sandro-rust.md): the protocol,
//! the socket, the gate's decisions and the Mitos journal. Tools arrive in
//! step 4; until then a known tool is `denied_no_tool`. Sandro-lite (Python)
//! stays the reference;
//! `sandro/conformance/` checks that both answer the same way.

mod agents;
mod catalogue;
mod config;
mod confirm;
mod dbusproxy;
mod ext;
mod folders;
mod gate;
mod grants;
mod keros_model;
mod mcp;
mod mitos;
mod passwd;
mod pins;
mod polkit;
mod programs;
mod rpc;
mod snapshots;
mod system;
mod systool;
mod units;
mod vpntool;

use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::os::unix::fs::{FileTypeExt, MetadataExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::Arc;
use std::thread;

use serde_json::Value;

/// A longer message closes the connection (protocol.md).
const MAX_LINE: usize = 1024 * 1024;

/// The directory the tools connect to, out of systemd's `RUNTIME_DIRECTORY`
/// (the runtime directories of the unit, joined by `:`, in no promised order).
fn tools_dir_from(value: Option<std::ffi::OsString>) -> PathBuf {
    let fallback = PathBuf::from("/run/sandro-tools");
    let Some(value) = value else {
        return fallback;
    };
    let value = value.to_string_lossy().into_owned();
    let dirs: Vec<PathBuf> = value
        .split(':')
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .collect();
    dirs.iter()
        .find(|p| p.file_name().is_some_and(|n| n == "sandro-tools"))
        .or_else(|| dirs.first().filter(|_| dirs.len() == 1))
        .cloned()
        .unwrap_or(fallback)
}

const USAGE: &str = "usage: sandrod serve [--socket PATH] [--confirm auto|gui|terminal|deny] [--confirm-command PATH]\n       sandrod system [--socket PATH] [--system-config PATH] [--config PATH] [--state DIR] [--passwd PATH] [--tools-dir DIR] [--start-command PATH] [--pkcheck-command PATH] [--any-session-agent] [--agents-socket PATH]\n       sandrod journal verify [--file PATH]\n       sandrod mitos-setup [--system-config PATH] [--passwd PATH]\n       sandrod system-tool UID\n       sandrod vpn-tool UID\n       sandrod ext-unit MANIFEST.toml\n       sandrod dbus-proxy TOOL DIR\n       sandrod ext-exec PROGRAM ARGS-FILE\n       sandrod --version";

fn default_socket() -> Result<PathBuf, String> {
    let runtime = std::env::var_os("XDG_RUNTIME_DIR")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .ok_or("XDG_RUNTIME_DIR is not set to an absolute path")?;
    Ok(runtime.join("vilna").join("sandro.sock"))
}

/// Create the socket's folder as 0700, make sure it is ours, clear a stale socket.
fn prepare_socket_dir(path: &Path) -> Result<(), String> {
    let folder = path.parent().ok_or("the socket path has no folder")?;
    fs::create_dir_all(folder).map_err(|e| format!("{}: {e}", folder.display()))?;
    let meta = fs::symlink_metadata(folder).map_err(|e| format!("{}: {e}", folder.display()))?;
    if !meta.is_dir() {
        return Err(format!("{} is not a folder", folder.display()));
    }
    if meta.uid() != rustix::process::getuid().as_raw() {
        return Err(format!("{} belongs to another user", folder.display()));
    }
    if meta.mode() & 0o077 != 0 {
        fs::set_permissions(folder, fs::Permissions::from_mode(0o700))
            .map_err(|e| format!("{}: {e}", folder.display()))?;
    }
    match fs::symlink_metadata(path) {
        Err(_) => Ok(()),
        Ok(m) if m.file_type().is_socket() => {
            refuse_live(path)?;
            // Stale socket from an earlier run.
            fs::remove_file(path).map_err(|e| format!("{}: {e}", path.display()))
        }
        Ok(_) => Err(format!("{} exists and is not a socket", path.display())),
    }
}

/// A socket somebody still listens on is not stale: taking it over left the
/// running sandrod without clients.
fn refuse_live(path: &Path) -> Result<(), String> {
    if std::os::unix::net::UnixStream::connect(path).is_ok() {
        return Err(format!(
            "{}: another sandrod is listening there",
            path.display()
        ));
    }
    Ok(())
}

fn encode(msg: &Value) -> Vec<u8> {
    let mut out = serde_json::to_vec(msg).unwrap_or_default();
    out.push(b'\n');
    out
}

/// One line of the protocol, as read from a connection.
enum Message {
    Json(Value),
    Bad,
    TooLong,
    End,
}

fn read_message(reader: &mut BufReader<UnixStream>) -> Message {
    let mut line = Vec::new();
    let limit = (MAX_LINE + 1) as u64;
    match reader.take(limit).read_until(b'\n', &mut line) {
        Ok(0) | Err(_) => return Message::End,
        Ok(_) => {}
    }
    if line.len() > MAX_LINE && line.last() != Some(&b'\n') {
        return Message::TooLong;
    }
    serde_json::from_slice(&line).map_or(Message::Bad, Message::Json)
}

/// Gloxi's side of the protocol; the caller has checked who is calling.
fn serve_connection(stream: UnixStream, gate: Arc<gate::Gate>) {
    let Ok(mut writer) = stream.try_clone() else {
        return;
    };
    let mut reader = BufReader::new(stream);
    let mut conn = rpc::Connection::new(gate);
    loop {
        let response = match read_message(&mut reader) {
            Message::End => return,
            Message::TooLong => {
                let msg = rpc::error(&Value::Null, rpc::INVALID_REQUEST, "message too long");
                let _ = writer.write_all(&encode(&msg));
                return;
            }
            Message::Bad => Some(rpc::error(&Value::Null, rpc::PARSE_ERROR, "not valid JSON")),
            Message::Json(msg) => conn.dispatch(&msg),
        };
        if let Some(r) = response {
            if writer.write_all(&encode(&r)).is_err() {
                return;
            }
        }
    }
}

fn build_gate(confirmer: Box<dyn gate::Confirmer>) -> Result<gate::Gate, String> {
    let config = config::load_config(&config::default_config_path())?;
    let tools = start_tools(&config);
    build_gate_from(config, Box::new(tools), confirmer)
}

fn build_gate_from(
    config: config::Config,
    tools: Box<dyn gate::Tools>,
    confirmer: Box<dyn gate::Confirmer>,
) -> Result<gate::Gate, String> {
    let journal = mitos::Journal::open(&config.journal_path())
        .map_err(|e| format!("the journal is broken, refusing to start: {e}"))?;
    let grants = grants::GrantStore::new(&config.grants_path(), grants::now);
    if let Some(e) = &grants.load_error {
        eprintln!("sandrod: permissions ignored: {e}");
    }
    let manifests = catalogue::installed().map_err(|e| e.0)?;
    let model_check = match &config.keros_model {
        None => None,
        Some(url) => match keros_model::Judge::new(url) {
            Ok(judge) => Some(keros_model::ModelCheck::new(
                with_model_key(judge),
                config.keros_budget,
            )),
            Err(e) => {
                eprintln!("sandrod: Keros model check off: {e}");
                None
            }
        },
    };
    Ok(
        gate::Gate::new(config, manifests, tools, grants, journal, confirmer)
            .with_model_check(model_check),
    )
}

/// Where the key of the shared local model is, when it wants one:
/// sandrod.service sets it to vilna-llm's key (ADR 0025).
const KEROS_KEY_FILE_ENV: &str = "SANDRO_KEROS_KEY_FILE";

/// The Keros judge with the model's key, when there is one to read. Without
/// it the check stays on, and a server that wants a key answers
/// "unavailable": rules and levels still hold.
fn with_model_key(judge: keros_model::Judge) -> keros_model::Judge {
    let Some(path) = std::env::var_os(KEROS_KEY_FILE_ENV).filter(|p| !p.is_empty()) else {
        return judge;
    };
    match keros_model::read_key(Path::new(&path)) {
        Ok(key) => judge.with_key(key),
        Err(e) => {
            eprintln!("sandrod: Keros model key not read: {e}");
            judge
        }
    }
}

/// An executable on PATH (the tool servers are installed like any program).
fn which(name: &str) -> Option<PathBuf> {
    let path = std::env::var_os("PATH")?;
    std::env::split_paths(&path)
        .map(|dir| dir.join(name))
        .find(|p| fs::metadata(p).is_ok_and(|m| m.is_file() && m.mode() & 0o111 != 0))
}

/// A tool server that started, its name and the command that starts it again.
type Started = (mcp::McpStdio, String, Vec<String>);

/// A tool server starting in its own thread: one that does not answer holds
/// up only itself, not the others and not the socket (a minute per tool before).
fn start_tool(
    name: &str,
    program: &str,
    args: Vec<String>,
) -> Option<thread::JoinHandle<Option<Started>>> {
    let Some(path) = which(program) else {
        eprintln!("sandrod: {program} is not installed; no {name}");
        return None;
    };
    let mut command = vec![path.display().to_string()];
    command.extend(args);
    let name = name.to_owned();
    Some(thread::spawn(move || {
        match mcp::McpStdio::start(&name, &command, mcp::CALL_TIMEOUT) {
            Ok(t) => Some((t, name, command)),
            Err(e) => {
                eprintln!("sandrod: {name} failed to start: {e}");
                None
            }
        }
    }))
}

/// The tools whose manifests say how to start them (ADR 0017), if installed.
fn start_tools(config: &config::Config) -> mcp::McpTools {
    let mut tools = mcp::McpTools::default();
    let Ok(manifests) = catalogue::installed() else {
        return tools;
    };
    let roots: Vec<PathBuf> = config
        .all_roots()
        .into_iter()
        .filter(|r| r.is_dir())
        .collect();
    let backups = config.state_dir.join("backups").join("files");
    let programs = programs::ProgramStore::new(&config.state_dir.join("programs.json"));
    let mut starting = Vec::new();
    for manifest in manifests.iter() {
        if !manifests.is_builtin(&manifest.tool) && !programs.enabled(&manifest.tool) {
            eprintln!(
                "sandrod: {} is turned off in Gloxi; not started",
                manifest.tool
            );
            continue;
        }
        let Some(launch) = &manifest.launch else {
            eprintln!("sandrod: {} has no [launch]; not started", manifest.tool);
            continue;
        };
        if launch.flatpak.is_some() {
            eprintln!(
                "sandrod: {} runs only under the system Sandro; not started",
                manifest.tool
            );
            continue;
        }
        match mcp::launch_args(launch, &backups, &roots) {
            Some(args) => starting.extend(start_tool(&manifest.tool, &launch.program, args)),
            None => eprintln!(
                "sandrod: none of allowed_roots exists; no {}",
                manifest.tool
            ),
        }
    }
    for handle in starting {
        if let Ok(Some((t, name, command))) = handle.join() {
            tools.add_relaunching(
                t,
                Box::new(move || mcp::McpStdio::start(&name, &command, mcp::CALL_TIMEOUT)),
            );
        }
    }
    tools
}

fn serve(socket: &Path, confirmer: Box<dyn gate::Confirmer>) -> Result<(), String> {
    let gate = Arc::new(build_gate(confirmer)?);
    prepare_socket_dir(socket)?;
    // Born 0600: nobody else gets a window between bind and chmod.
    let old = rustix::process::umask(rustix::fs::Mode::from_raw_mode(0o177));
    let bound = UnixListener::bind(socket);
    rustix::process::umask(old);
    let listener = bound.map_err(|e| format!("{}: {e}", socket.display()))?;
    fs::set_permissions(socket, fs::Permissions::from_mode(0o600))
        .map_err(|e| format!("{}: {e}", socket.display()))?;
    // Until step 6 sandrod serves one person: the uid that started it.
    let uid = rustix::process::getuid().as_raw();
    let start = serde_json::json!({
        "server": concat!("sandrod/", env!("CARGO_PKG_VERSION")),
        "socket": socket.display().to_string(),
    });
    gate.journal()
        .append("start", start, None)
        .map_err(|e| e.0)?;
    eprintln!("sandrod: listening on {}", socket.display());
    for stream in listener.incoming() {
        match stream {
            Ok(s) => {
                let gate = Arc::clone(&gate);
                // Not ours, or unknown: no answer at all.
                match rustix::net::sockopt::socket_peercred(&s) {
                    Ok(cred) if cred.uid.as_raw() == uid => {
                        thread::spawn(move || serve_connection(s, gate));
                    }
                    _ => {}
                }
            }
            Err(e) => eprintln!("sandrod: accept: {e}"),
        }
    }
    Ok(())
}

/// The listening socket systemd passes as stdin (`StandardInput=socket`
/// in `sandrod.service`; adopting fd 3 instead would need `unsafe`).
fn socket_from_stdin() -> Result<UnixListener, String> {
    use std::os::fd::AsFd;
    let stdin = std::io::stdin();
    let fd = stdin.as_fd();
    let is_socket = rustix::fs::fstat(fd).is_ok_and(|st| {
        rustix::fs::FileType::from_raw_mode(st.st_mode) == rustix::fs::FileType::Socket
    });
    if !is_socket || !rustix::net::sockopt::socket_acceptconn(fd).unwrap_or(false) {
        return Err(
            "stdin is not a listening socket: start sandrod.socket, or pass --socket".into(),
        );
    }
    let owned = fd.try_clone_to_owned().map_err(|e| e.to_string())?;
    Ok(UnixListener::from(owned))
}

/// A socket of our own for `system --socket` (tests, development): anybody
/// may connect, as with `sandrod.socket`; the uid decides who gets answers.
fn bind_public(path: &Path) -> Result<UnixListener, String> {
    let folder = path.parent().ok_or("the socket path has no folder")?;
    fs::create_dir_all(folder).map_err(|e| format!("{}: {e}", folder.display()))?;
    if let Ok(m) = fs::symlink_metadata(path) {
        if !m.file_type().is_socket() {
            return Err(format!("{} exists and is not a socket", path.display()));
        }
        refuse_live(path)?;
        fs::remove_file(path).map_err(|e| format!("{}: {e}", path.display()))?;
    }
    let listener = UnixListener::bind(path).map_err(|e| format!("{}: {e}", path.display()))?;
    fs::set_permissions(path, fs::Permissions::from_mode(0o666))
        .map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(listener)
}

fn absolute(flag: &str, value: Option<&String>) -> Result<PathBuf, String> {
    match value {
        Some(p) if Path::new(p).is_absolute() => Ok(PathBuf::from(p)),
        _ => Err(format!("{flag} needs an absolute path")),
    }
}

fn run_system(args: &[String]) -> Result<(), String> {
    let mut socket = None;
    let mut system_config = PathBuf::from(system::SYSTEM_CONFIG);
    let mut config_path = PathBuf::from(system::CONFIG);
    // systemd's StateDirectory=sandro, else the usual place.
    let mut state = std::env::var_os("STATE_DIRECTORY")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .unwrap_or_else(|| PathBuf::from(system::STATE));
    let mut passwd_path = PathBuf::from("/etc/passwd");
    // systemd's RuntimeDirectory=sandro-tools sandro-agents: where the tools connect
    // is the first of them (RUNTIME_DIRECTORY lists all, colon-separated).
    let mut tools_dir = tools_dir_from(std::env::var_os("RUNTIME_DIRECTORY"));
    let mut start = PathBuf::from("systemctl");
    let mut pkcheck = PathBuf::from("pkcheck");
    let mut any_agent = false;
    let mut agents_socket = PathBuf::from(system::AGENTS_SOCKET);
    let mut rest = args.iter();
    while let Some(a) = rest.next() {
        match a.as_str() {
            "--socket" => socket = Some(absolute(a, rest.next())?),
            "--system-config" => system_config = absolute(a, rest.next())?,
            "--config" => config_path = absolute(a, rest.next())?,
            "--state" => state = absolute(a, rest.next())?,
            "--passwd" => passwd_path = absolute(a, rest.next())?,
            "--tools-dir" => tools_dir = absolute(a, rest.next())?,
            // A stand-in for systemctl (tests).
            "--start-command" => start = absolute(a, rest.next())?,
            // Tests and development: any process of the person may register as
            // the session agent (otherwise only their sandro-agent unit).
            "--any-session-agent" => any_agent = true,
            // Where the bridge of an outside agent connects (ADR 0038).
            "--agents-socket" => agents_socket = absolute(a, rest.next())?,
            // A stand-in for pkcheck (tests).
            "--pkcheck-command" => pkcheck = absolute(a, rest.next())?,
            _ => return Err(format!("unknown argument {a}\n{USAGE}")),
        }
    }
    let accounts = passwd::load(&passwd_path)?;
    let people = system::load_system(&system_config, &accounts)?;
    if people.people.is_empty() {
        eprintln!(
            "sandrod: nobody is listed in {}; every caller is refused",
            system_config.display()
        );
    }
    let listener = match &socket {
        Some(p) => bind_public(p)?,
        None => socket_from_stdin()?,
    };
    let units = units::Units {
        dir: tools_dir,
        start,
    };
    let tools: Box<system::ToolsFor> =
        Box::new(move |config, person| units.tools_for(config, person));
    let mut sys = system::System::new(people, config_path, state, tools);
    sys.pkcheck = pkcheck;
    sys.require_agent_unit = !any_agent;
    let sys = Arc::new(sys);
    eprintln!(
        "sandrod: system service for {} people",
        sys.config.people.len()
    );
    // Without this socket outside agents cannot connect; nothing else changes.
    match bind_public(&agents_socket) {
        Ok(l) => {
            let sys = Arc::clone(&sys);
            std::thread::spawn(move || system::serve_agents(&l, sys));
        }
        Err(e) => eprintln!("sandrod: no agent socket: {e}"),
    }
    system::serve(&listener, sys);
    Ok(())
}

fn run_mitos_setup(args: &[String]) -> Result<(), String> {
    let mut system_config = PathBuf::from(system::SYSTEM_CONFIG);
    let mut passwd_path = PathBuf::from("/etc/passwd");
    let mut rest = args.iter();
    while let Some(a) = rest.next() {
        match a.as_str() {
            "--system-config" => system_config = absolute(a, rest.next())?,
            "--passwd" => passwd_path = absolute(a, rest.next())?,
            _ => return Err(format!("unknown argument {a}\n{USAGE}")),
        }
    }
    let accounts = passwd::load(&passwd_path)?;
    let people = system::load_system(&system_config, &accounts)?;
    let snapper = ["/usr/bin/snapper", "/usr/sbin/snapper"]
        .into_iter()
        .map(PathBuf::from)
        .find(|p| p.is_file());
    let Some(snapper) = snapper else {
        // Not an error: without snapper, sandrod works as before, without snapshots.
        eprintln!("sandrod mitos-setup: snapper is not installed; no snapshots of homes");
        return Ok(());
    };
    let homes: Vec<passwd::Account> = people.people.into_iter().map(|p| p.account).collect();
    for line in snapshots::setup(&homes, &snapper, Path::new(system::SNAPPER_CONFIGS)) {
        eprintln!("sandrod mitos-setup: {line}");
    }
    Ok(())
}

fn run(args: &[String]) -> Result<(), String> {
    match args.first().map(String::as_str) {
        Some("--version") => {
            println!("sandrod {}", env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        // For the conformance tests: Keros rules over JSON values, one per line.
        Some("keros-scan") => {
            for line in std::io::stdin().lines() {
                let line = line.map_err(|e| e.to_string())?;
                let value: Value = serde_json::from_str(&line).map_err(|e| e.to_string())?;
                let rules: Vec<String> = sandro_core::keros::scan(&value)
                    .into_iter()
                    // "?": only quoted, the model may clear it.
                    .map(|f| if f.quoted { f.rule + "?" } else { f.rule })
                    .collect();
                println!("{}", serde_json::json!(rules));
            }
            Ok(())
        }
        Some("system") => run_system(&args[1..]),
        // As root, before sandrod starts: snapper configs of people's homes (ADR 0026).
        Some("mitos-setup") => run_mitos_setup(&args[1..]),
        // As root, for one person: the system's saved states (vilna-mcp-system@.service).
        Some("system-tool") => systool::main(&args[1..]),
        // As root, for one person: the VPN kill switch and DNS (vilna-mcp-vpn@.service).
        Some("vpn-tool") => vpntool::main(&args[1..]),
        // In a vilna-dbus-proxy-<name>@<uid> unit, as the person (ADR 0031).
        Some("dbus-proxy") => dbusproxy::main(&args[1..]),
        // In a vilna-mcp-ext-<name>@<uid> unit, as the person (ADR 0017).
        Some("ext-exec") => match (args.get(1), args.get(2), args.len()) {
            (Some(program), Some(file), 3) if Path::new(file).is_absolute() => {
                ext::exec(program, Path::new(file))
            }
            _ => Err("usage: sandrod ext-exec PROGRAM /ABSOLUTE/ARGS-FILE".into()),
        },
        // For the sandro-manifests package: the unit of a manifest's program.
        Some("ext-unit") => match (args.get(1), args.len()) {
            (Some(file), 2) => {
                let text = fs::read_to_string(file).map_err(|e| format!("{file}: {e}"))?;
                let manifest =
                    sandro_core::manifest::parse_manifest_str(&text, file).map_err(|e| e.0)?;
                print!("{}", ext::unit(&manifest)?);
                Ok(())
            }
            _ => Err("usage: sandrod ext-unit MANIFEST.toml".into()),
        },
        Some("journal") if args.get(1).map(String::as_str) == Some("verify") => {
            let path = match args.get(2).map(String::as_str) {
                Some("--file") => absolute("--file", args.get(3))?,
                Some(a) => return Err(format!("unknown argument {a}\n{USAGE}")),
                None => config::load_config(&config::default_config_path())?.journal_path(),
            };
            match mitos::verify(&path) {
                Ok(v) => {
                    println!("journal OK: {} records ({})", v.records, path.display());
                    Ok(())
                }
                Err((line, why)) => Err(format!("journal BROKEN at line {line}: {why}")),
            }
        }
        Some("serve") => {
            let mut socket = None;
            let mut mode = "auto".to_owned();
            let mut window: Option<PathBuf> = None;
            let mut rest = args[1..].iter();
            while let Some(a) = rest.next() {
                match a.as_str() {
                    "--socket" => socket = rest.next().map(PathBuf::from),
                    "--confirm" => match rest.next().map(String::as_str) {
                        Some(m @ ("auto" | "gui" | "terminal" | "deny")) => mode = m.to_owned(),
                        _ => return Err("--confirm: auto, gui, terminal or deny".into()),
                    },
                    // A window program other than sandro-dialog (for tests).
                    "--confirm-command" => match rest.next() {
                        Some(p) if Path::new(p).is_absolute() => window = Some(PathBuf::from(p)),
                        _ => return Err("--confirm-command needs an absolute path".into()),
                    },
                    _ => return Err(format!("unknown argument {a}\n{USAGE}")),
                }
            }
            let socket = match socket {
                Some(p) if p.is_absolute() => p,
                Some(_) => return Err("--socket must be an absolute path".into()),
                None => default_socket()?,
            };
            let custom = window.is_some();
            let window = window.or_else(|| which("sandro-dialog"));
            let confirmer: Box<dyn gate::Confirmer> = match (mode.as_str(), window) {
                // An explicit window program wins over the mode, as in Sandro-lite.
                (_, Some(w)) if custom => Box::new(confirm::Window::new(&w)),
                ("deny", _) => Box::new(gate::DenyAll),
                ("terminal", _) => Box::new(confirm::Terminal),
                ("gui", Some(w)) => Box::new(confirm::Window::new(&w)),
                ("gui", None) => return Err("--confirm gui: sandro-dialog is not installed".into()),
                (_, w) => confirm::auto(w),
            };
            serve(&socket, confirmer)
        }
        _ => Err(USAGE.into()),
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("sandrod: {e}");
            ExitCode::from(2)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_socket_somebody_listens_on_is_not_taken_over() {
        let dir = std::env::temp_dir().join(format!("sandrod-live-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).expect("dir");
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o700)).expect("chmod");
        let path = dir.join("s.sock");
        let listener = UnixListener::bind(&path).expect("bind");
        assert!(prepare_socket_dir(&path).is_err(), "a live socket");
        assert!(path.exists());
        drop(listener);
        assert!(prepare_socket_dir(&path).is_ok(), "a stale socket");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_tools_directory_is_found_among_several_runtime_directories() {
        use std::ffi::OsString;
        let os = |s: &str| Some(OsString::from(s));
        // What systemd gives for `RuntimeDirectory=sandro-tools sandro-agents`.
        assert_eq!(
            tools_dir_from(os("/run/sandro-agents:/run/sandro-tools")),
            PathBuf::from("/run/sandro-tools")
        );
        assert_eq!(
            tools_dir_from(os("/run/sandro-tools:/run/sandro-agents")),
            PathBuf::from("/run/sandro-tools")
        );
        // One directory, as before the agents; nothing or nonsense: the default.
        assert_eq!(tools_dir_from(os("/run/x")), PathBuf::from("/run/x"));
        assert_eq!(
            tools_dir_from(os("relative")),
            PathBuf::from("/run/sandro-tools")
        );
        assert_eq!(tools_dir_from(None), PathBuf::from("/run/sandro-tools"));
        // Two, none of them ours: do not guess.
        assert_eq!(
            tools_dir_from(os("/run/a:/run/b")),
            PathBuf::from("/run/sandro-tools")
        );
    }
}
