// SPDX-License-Identifier: GPL-3.0-or-later
//! Outside AI agents (ADR 0038, stage 1: the "observer" profile).
//!
//! An agent the person runs (Claude Desktop, Cursor, Goose...) has the
//! person's uid, so the uid says nothing about *which* agent it is. It
//! reaches Sandro through `vilna-agent-bridge`, which connects to
//! `agents.sock`; sandrod works out who the agent is from `/proc`, never
//! from what the bridge or the agent says, and gives each agent:
//!
//! - its own gate: its own permissions and Mitos journal, so one agent's
//!   "always" never covers another or Gloxi, and revoking one leaves the rest;
//! - level R1 at most (read-only; the observer), and a session that is
//!   tainted from the first call, because Sandro cannot see what the agent
//!   read elsewhere (permissions.md 4.2);
//! - a short list of tools (reading files, hardware, settings, calendar,
//!   weather, the program list), whatever the manifests allow.
//!
//! The whole thing is off until the person turns it on, and pairing a new
//! agent asks them in Sandro's own window.

use rustix::io::Errno;
use rustix::net::RecvFlags;
use std::fs;
use std::io::{BufReader, Write};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use sandro_core::request::{parse_request, plain_reason};
use sandro_core::risk::Level;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use crate::gate::{Answer, Confirmer, Gate, Outcome, Question, Session, Tools};
use crate::rpc;
use crate::system::{Person, System};

/// The agent access is off.
pub const ACCESS_OFF: i64 = -32010;
/// The person did not pair this agent.
pub const NOT_PAIRED: i64 = -32011;

/// What the observer may use. Everything else is refused, whatever its
/// manifest says: mail, passwords, VPN, other windows, the system, backups.
pub const OBSERVER_TOOLS: [&str; 6] = [
    "org.vilna.mcp.files",
    "org.vilna.mcp.hardware",
    "org.vilna.mcp.settings",
    "org.vilna.mcp.calendar",
    "org.vilna.mcp.weather",
    "org.vilna.mcp.apps",
];

/// The highest level any agent profile has so far.
pub const OBSERVER_MAX_LEVEL: Level = Level::R1;

const MAX_AGENTS: usize = 64;
/// The longest program name a window, a notification or the journal shows.
const MAX_NAME: usize = 64;
/// A longer key is cut and ends with a digest of the whole of it.
const MAX_KEY: usize = 600;
/// A command line this long or longer names nobody: a key made from a part of
/// it would be shared with every other that starts the same way.
const MAX_CMDLINE: u64 = 1 << 20;
const MAX_FILE_BYTES: u64 = 256 * 1024;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Kind {
    /// A Flatpak app: the app id from its systemd scope. Stronger.
    Flatpak,
    /// Any other program: the command line of the process that started the
    /// bridge. Weaker: another program run with the same command line
    /// looks the same.
    Native,
}

impl Kind {
    fn name(&self) -> &'static str {
        match self {
            Kind::Flatpak => "flatpak",
            Kind::Native => "native",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Identity {
    pub kind: Kind,
    pub key: String,
}

impl Identity {
    /// A stable id for folders and the journal: no path characters.
    pub fn id(&self) -> String {
        let mut h = Sha256::new();
        h.update(self.kind.name().as_bytes());
        h.update([0]);
        h.update(self.key.as_bytes());
        h.finalize()[..8]
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect()
    }

    /// What the person sees: the app id, or the program's file name.
    pub fn name(&self) -> String {
        match self.kind {
            Kind::Flatpak => self.key.clone(),
            Kind::Native => {
                let mut words = self.key.split(' ');
                let program = file_name(words.next().unwrap_or(""));
                // An interpreter says little: show its script or module too.
                match words.find(|w| !w.starts_with('-')) {
                    Some(s) if is_interpreter(program) => {
                        plain_name(&format!("{program} {}", file_name(s)))
                    }
                    _ => plain_name(program),
                }
            }
        }
    }
}

fn file_name(path: &str) -> &str {
    path.rsplit('/').next().unwrap_or(path)
}

/// Programs that run whatever their arguments say.
fn is_interpreter(program: &str) -> bool {
    // `python3.13`, `node22`, `ruby3.4`.
    let base = program.trim_end_matches(|c: char| c.is_ascii_digit() || c == '.' || c == '-');
    [
        "python", "node", "nodejs", "bun", "deno", "npx", "uv", "uvx", "sh", "bash", "zsh", "dash",
        "fish", "env", "ruby", "perl", "php", "lua", "luajit", "java",
    ]
    .contains(&base)
}

/// The program chooses its own name, so it is shown as one short plain line
/// that cannot close the quotes Sandro puts around it.
fn plain_name(name: &str) -> String {
    let plain: String = plain_reason(name)
        .chars()
        .filter(|c| !matches!(c, '«' | '»'))
        .take(MAX_NAME)
        .collect();
    if plain.trim().is_empty() {
        "?".to_owned()
    } else {
        plain
    }
}

/// `app-flatpak-<app id>-<n>.scope`: the control group systemd gives a
/// Flatpak app.
fn flatpak_app(cgroup: &str) -> Option<String> {
    for line in cgroup.lines() {
        let path = line.splitn(3, ':').nth(2).unwrap_or("");
        for part in path.split('/') {
            let Some(rest) = part
                .strip_prefix("app-flatpak-")
                .and_then(|r| r.strip_suffix(".scope"))
            else {
                continue;
            };
            let Some((app, n)) = rest.rsplit_once('-') else {
                continue;
            };
            let app_ok = !app.is_empty()
                && app.len() <= 255
                && app
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '_' || c == '-');
            if app_ok && !n.is_empty() && n.chars().all(|c| c.is_ascii_digit()) {
                return Some(app.to_owned());
            }
        }
    }
    None
}

/// What names a native program: the first three words of its command line
/// (`/proc/<pid>/cmdline`), or all of them for an interpreter, where a later
/// word may be the one that says what runs.
fn command_words(cmdline: &[u8]) -> Option<String> {
    if cmdline.len() as u64 >= MAX_CMDLINE {
        return None;
    }
    let mut words = cmdline
        .split(|b| *b == 0)
        .filter(|w| !w.is_empty())
        .map(String::from_utf8_lossy);
    let first = words.next()?;
    if !first.starts_with('/') {
        return None;
    }
    let all = is_interpreter(file_name(&first));
    let mut key: String = first.chars().take(200).collect();
    for word in words.take(if all { usize::MAX } else { 2 }) {
        key.push(' ');
        if all {
            // `"a b"` is one word, `a` `b` are two.
            key.push_str(&word.replace('\\', "\\\\").replace(' ', "\\ "));
        } else {
            key.extend(word.chars().take(200));
        }
    }
    if all && key.chars().count() > MAX_KEY {
        let digest: String = Sha256::digest(key.as_bytes())
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        key = key.chars().take(MAX_KEY).collect();
        key.push_str(" sha256:");
        key.push_str(&digest);
    }
    Some(key)
}

/// Who the agent is, from the bridge's control group and the command line
/// of the process that started the bridge.
pub fn identity_from(bridge_cgroup: &str, parent_cmdline: &[u8]) -> Option<Identity> {
    if let Some(app) = flatpak_app(bridge_cgroup) {
        return Some(Identity {
            kind: Kind::Flatpak,
            key: app,
        });
    }
    // `flatpak-spawn --host`: the parent is Flatpak's session helper, the same
    // for every app that may use it, so it says nothing about which one asks.
    // Taking it as a name would give them one pairing between them.
    if bridge_cgroup.contains("/flatpak-session-helper.service") {
        return None;
    }
    command_words(parent_cmdline).map(|key| Identity {
        kind: Kind::Native,
        key,
    })
}

fn read_limited(path: &str, limit: u64) -> Option<Vec<u8>> {
    use std::io::Read;
    let mut out = Vec::new();
    fs::File::open(path)
        .ok()?
        .take(limit)
        .read_to_end(&mut out)
        .ok()?;
    Some(out)
}

/// The identity of the agent that started this process (the bridge).
pub fn identify(pid: i32) -> Option<Identity> {
    let cgroup =
        String::from_utf8_lossy(&read_limited(&format!("/proc/{pid}/cgroup"), 8192)?).into_owned();
    let status =
        String::from_utf8_lossy(&read_limited(&format!("/proc/{pid}/status"), 8192)?).into_owned();
    let parent: i32 = status
        .lines()
        .find_map(|l| l.strip_prefix("PPid:"))?
        .trim()
        .parse()
        .ok()?;
    if parent <= 1 {
        return None;
    }
    let cmdline = read_limited(&format!("/proc/{parent}/cmdline"), MAX_CMDLINE).unwrap_or_default();
    identity_from(&cgroup, &cmdline)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Record {
    pub id: String,
    pub name: String,
    pub kind: String,
    pub key: String,
    /// Whether the agent's model runs in the cloud (the default for an
    /// unknown agent). Stage 3 masks what such an agent gets back.
    pub cloud: bool,
    /// "Always allow" at pairing. `false`: the person allowed one connection, so
    /// the next one asks again (the record stays, for its journal).
    pub remember: bool,
    pub paired: u64,
}

impl Record {
    fn to_json(&self) -> Value {
        json!({"id": self.id, "name": self.name, "kind": self.kind, "key": self.key,
               "profile": "observer", "cloud": self.cloud, "remember": self.remember,
               "paired": self.paired})
    }

    fn from_json(v: &Value) -> Option<Record> {
        Some(Record {
            id: v.get("id")?.as_str()?.to_owned(),
            name: plain_name(v.get("name")?.as_str()?),
            kind: v.get("kind")?.as_str()?.to_owned(),
            key: v.get("key")?.as_str()?.to_owned(),
            cloud: v.get("cloud").and_then(Value::as_bool).unwrap_or(true),
            // Older records were made by "Allow once": ask again.
            remember: v.get("remember").and_then(Value::as_bool) == Some(true),
            paired: v.get("paired").and_then(Value::as_u64).unwrap_or(0),
        })
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct State {
    pub enabled: bool,
    pub agents: Vec<Record>,
}

/// `agents.json` in the person's state folder.
pub struct AgentStore {
    path: PathBuf,
}

impl AgentStore {
    pub fn new(person_state: &Path) -> AgentStore {
        AgentStore {
            path: person_state.join("agents.json"),
        }
    }

    /// A missing file is "off, nobody paired"; so is a broken one.
    pub fn load(&self) -> State {
        let Ok(meta) = fs::metadata(&self.path) else {
            return State::default();
        };
        if meta.len() > MAX_FILE_BYTES {
            return State::default();
        }
        let Ok(text) = fs::read_to_string(&self.path) else {
            return State::default();
        };
        let Ok(v) = serde_json::from_str::<Value>(&text) else {
            return State::default();
        };
        State {
            enabled: v.get("enabled").and_then(Value::as_bool) == Some(true),
            agents: v
                .get("agents")
                .and_then(Value::as_array)
                .map(|a| {
                    a.iter()
                        .take(MAX_AGENTS)
                        .filter_map(Record::from_json)
                        .collect()
                })
                .unwrap_or_default(),
        }
    }

    pub fn save(&self, state: &State) -> Result<(), String> {
        let shown = self.path.display();
        if let Some(dir) = self.path.parent() {
            fs::DirBuilder::new()
                .recursive(true)
                .mode(0o700)
                .create(dir)
                .map_err(|e| format!("{shown}: {e}"))?;
        }
        let text = serde_json::to_string_pretty(&json!({
            "enabled": state.enabled,
            "agents": state.agents.iter().map(Record::to_json).collect::<Vec<_>>(),
        }))
        .map_err(|e| e.to_string())?;
        let tmp = self.path.with_extension("json.tmp");
        let mut f = fs::OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .mode(0o600)
            .open(&tmp)
            .map_err(|e| format!("{}: {e}", tmp.display()))?;
        f.write_all(text.as_bytes())
            .and_then(|()| f.sync_all())
            .map_err(|e| format!("{}: {e}", tmp.display()))?;
        fs::rename(&tmp, &self.path).map_err(|e| format!("{shown}: {e}"))
    }
}

/// Puts the agent's name in front of every question its actions raise, so
/// the person sees who asks. The name comes from Sandro's own record.
pub struct NamedConfirmer<C: Confirmer> {
    pub inner: C,
    pub name: String,
    /// The agent is remembered. If not, "Always allow" is not offered: its
    /// permissions end when it is let in again.
    pub remember: Arc<AtomicBool>,
}

impl<C: Confirmer> Confirmer for NamedConfirmer<C> {
    fn ask(&self, question: &Question, timeout: f64) -> Answer {
        let mut q = question.clone();
        q.summary = format!("Agent «{}»: {}", self.name, q.summary);
        q.agent = Some(self.name.clone());
        // Every agent session is tainted from the start, which raises the level
        // (permissions.md 4.2). That is not suspicious content, and saying so on
        // the first folder listing would teach the person to ignore the warning:
        // only what it really read (files, the calendar...) is listed.
        q.taint_sources.retain(|s| !s.starts_with("agent:"));
        if !self.remember.load(Ordering::Relaxed) {
            q.choices.retain(|c| *c != Answer::Always);
        }
        self.inner.ask(&q, timeout)
    }
}

/// The same tools as the person's own gate: one set of servers per person.
pub struct SharedTools(pub Arc<dyn Tools>);

impl Tools for SharedTools {
    fn running(&self, tool: &str) -> bool {
        self.0.running(tool)
    }
    fn annotations(&self, tool: &str, operation: &str) -> Option<serde_json::Map<String, Value>> {
        self.0.annotations(tool, operation)
    }
    fn execute(&self, request: &sandro_core::request::ActionRequest) -> Result<Value, String> {
        self.0.execute(request)
    }
    fn roots_changed(&self) -> bool {
        self.0.roots_changed()
    }
    fn fingerprints(&self, tool: &str) -> std::collections::BTreeMap<String, String> {
        self.0.fingerprints(tool)
    }
    fn entry(&self, tool: &str, operation: &str) -> Option<Value> {
        self.0.entry(tool, operation)
    }
}

/// `sandro.tools` as an agent sees it: only the observer's tools.
pub fn observer_listing(listing: &Value) -> Value {
    let keep = |t: &&Value| {
        t.get("tool")
            .and_then(Value::as_str)
            .is_some_and(|n| OBSERVER_TOOLS.contains(&n))
    };
    let tools: Vec<&Value> = listing
        .get("tools")
        .and_then(Value::as_array)
        .map(|a| a.iter().filter(keep).collect())
        .unwrap_or_default();
    // What was hidden for the person is not the agent's business.
    json!({"tools": tools, "hidden": []})
}

/// `sandro.catalog`: what `sandro.tools` will list once the agent is let in,
/// for a bridge to show while the person is still being asked. Names, words
/// and schemas only; nothing is read and nobody is asked. An error (access off,
/// an unknown program) sends the bridge to `sandro.hello`, which says why.
fn catalog(system: &System, person: &Person, store: &AgentStore, pid: i32) -> Option<Value> {
    if !store.load().enabled || identify(pid).is_none() {
        return None;
    }
    let gate = system.gate(person).ok()?;
    let mut listing = observer_listing(&gate.listing());
    for tool in listing["tools"].as_array_mut()? {
        let ops = tool.get_mut("operations")?.as_array_mut()?;
        ops.retain(|op| matches!(op["level"].as_str(), Some("R0" | "R1")));
    }
    Some(listing)
}

/// One connection of one paired agent: Sandro's side of the protocol.
pub struct ExternalSession {
    pub gate: Arc<Gate>,
    pub session: Session,
    pub agent: Record,
}

impl ExternalSession {
    pub fn new(gate: Arc<Gate>, agent: Record) -> ExternalSession {
        let mut session = Session::default();
        // Sandro cannot see what the agent read elsewhere.
        session.state.taint(&format!("agent:{}", agent.name));
        ExternalSession {
            gate,
            session,
            agent,
        }
    }

    /// The answer to one request, or `None` for a notification.
    pub fn dispatch(&mut self, msg: &Value) -> Option<Value> {
        let id = msg.get("id")?.clone();
        let method = msg.get("method").and_then(Value::as_str).unwrap_or("");
        let params = msg.get("params").cloned().unwrap_or_else(|| json!({}));
        Some(match method {
            "sandro.hello" => rpc::result(
                &id,
                json!({"protocol": sandro_core::PROTOCOL_VERSION,
                       "server": concat!("sandrod/", env!("CARGO_PKG_VERSION")),
                       "role": "external-agent",
                       "max_level": OBSERVER_MAX_LEVEL.name(),
                       "agent": {"id": self.agent.id, "name": self.agent.name}}),
            ),
            "sandro.tools" => rpc::result(&id, observer_listing(&self.gate.listing())),
            "sandro.session" => rpc::result(
                &id,
                json!({"tainted": self.session.tainted,
                       "taint_sources": self.session.taint_sources}),
            ),
            "sandro.request_action" => match parse_request(&params) {
                Err(e) => rpc::error(&id, rpc::INVALID_PARAMS, &e.0),
                Ok(request) if !OBSERVER_TOOLS.contains(&request.tool.as_str()) => {
                    // Not in the observer's list: the same answer as for a
                    // tool that does not exist.
                    let o = Outcome::new(
                        &rpc::new_action_id(),
                        false,
                        None,
                        "denied_unknown",
                        format!("unknown tool {}", request.tool),
                    );
                    rpc::result(&id, o.to_json())
                }
                Ok(request) => {
                    rpc::result(&id, self.gate.handle(&request, &mut self.session).to_json())
                }
            },
            _ => rpc::error(
                &id,
                rpc::METHOD_NOT_FOUND,
                &format!("unknown method {method}"),
            ),
        })
    }
}

/// What the pairing window says under its title (translated by the window:
/// `OWN_QUESTIONS` in confirm.py).
const PAIRING_REASON: &str = "A program that is not Gloxi asks to use Sandro as an AI agent. \
It could only read, within the folders you allowed, and every call is written to its own journal. \
\"Allow once\" lets it in until it disconnects; \"Always allow\" remembers it until you remove \
it in Permissions. Sandro cannot know where its model runs, so it counts it as a cloud one: what \
it reads may leave this computer.";

/// The question that pairs an unknown agent.
fn pairing_question(identity: &Identity) -> Question {
    Question {
        summary: format!(
            "Let the program «{}» read the state of this computer (agent access, observer)?",
            identity.name()
        ),
        reason: PAIRING_REASON.to_owned(),
        tool: "org.vilna.sandro.agents".to_owned(),
        operation: "pair".to_owned(),
        resources: Vec::new(),
        level: Level::R2,
        undoable: true,
        raises: Vec::new(),
        taint_sources: Vec::new(),
        choices: vec![Answer::Once, Answer::Always],
        content: None,
        agent: None,
        own_undo: false,
    }
}

fn send(stream: &mut UnixStream, msg: &Value) -> bool {
    stream.write_all(&crate::encode(msg)).is_ok()
}

/// The program closed its end of the connection: nobody waits for an answer.
/// A look that takes nothing off the socket and does not wait.
fn hung_up(stream: &UnixStream) -> bool {
    let mut byte = [0u8; 1];
    let flags = RecvFlags::PEEK | RecvFlags::DONTWAIT;
    match rustix::net::recv(stream, &mut byte, flags) {
        Ok((read, _)) => read == 0,
        Err(e) => e != Errno::WOULDBLOCK && e != Errno::INTR,
    }
}

/// One connection on `agents.sock` from the person's own uid: the bridge.
pub fn serve(stream: UnixStream, person: &Person, system: &System) {
    let Ok(mut writer) = stream.try_clone() else {
        return;
    };
    let Ok(cred) = rustix::net::sockopt::socket_peercred(&stream) else {
        return;
    };
    let pid = cred.pid.as_raw_nonzero().get();
    let uid = person.account.uid;
    let store = AgentStore::new(&system.state_root.join(uid.to_string()));
    let mut reader = BufReader::new(stream);
    let mut external: Option<ExternalSession> = None;
    loop {
        let msg = match crate::read_message(&mut reader) {
            crate::Message::End => return,
            crate::Message::TooLong => {
                let e = rpc::error(&Value::Null, rpc::INVALID_REQUEST, "message too long");
                let _ = send(&mut writer, &e);
                return;
            }
            crate::Message::Bad => {
                let e = rpc::error(&Value::Null, rpc::PARSE_ERROR, "not valid JSON");
                if !send(&mut writer, &e) {
                    return;
                }
                continue;
            }
            crate::Message::Json(v) => v,
        };
        let id = msg.get("id").cloned().unwrap_or(Value::Null);
        let method = msg.get("method").and_then(Value::as_str).unwrap_or("");
        // Revoking, or turning the access off, takes effect at once.
        if let Some(s) = &external {
            let now = store.load();
            if !now.enabled || !now.agents.iter().any(|a| a.id == s.agent.id) {
                let e = rpc::error(&id, NOT_PAIRED, "this agent's access was withdrawn");
                let _ = send(&mut writer, &e);
                return;
            }
        }
        if method == "sandro.catalog" && external.is_none() {
            let reply = match catalog(system, person, &store, pid) {
                Some(listing) => rpc::result(&id, listing),
                None => rpc::error(&id, rpc::HELLO_REQUIRED, "call sandro.hello first"),
            };
            if !send(&mut writer, &reply) {
                return;
            }
            continue;
        }
        if method == "sandro.hello" && external.is_none() {
            match admit(system, person, &store, pid, &|| hung_up(reader.get_ref())) {
                Ok((gate, rec)) => external = Some(ExternalSession::new(gate, rec)),
                Err((code, text)) => {
                    let _ = send(&mut writer, &rpc::error(&id, code, &text));
                    return;
                }
            }
        }
        let Some(session) = external.as_mut() else {
            let e = rpc::error(&id, rpc::HELLO_REQUIRED, "call sandro.hello first");
            if !send(&mut writer, &e) {
                return;
            }
            continue;
        };
        if let Some(reply) = session.dispatch(&msg) {
            if !send(&mut writer, &reply) {
                return;
            }
        }
    }
}

/// Admission: the switch, who the agent is, and pairing it the first time.
pub(crate) fn admit(
    system: &System,
    person: &Person,
    store: &AgentStore,
    pid: i32,
    gone: &dyn Fn() -> bool,
) -> Result<(Arc<Gate>, Record), (i64, String)> {
    let state = store.load();
    let uid = person.account.uid;
    if !state.enabled {
        // The program may show nothing: tell the person why it got nothing.
        let program = identify(pid).map(|i| i.name());
        system.agents.notice_access_off(uid, program.as_deref());
        return Err((
            ACCESS_OFF,
            "agent access is off: turn it on in the Sandro permissions window".to_owned(),
        ));
    }
    let Some(identity) = identify(pid) else {
        // No name to put in a pairing window: say so to the person, and tell
        // the agent how to be recognised.
        system.agents.notice_unidentified(uid);
        return Err((
            NOT_PAIRED,
            "could not tell which program started the bridge, so nothing was allowed; \
             start the program by its full path (/usr/bin/..., not a bare name), and from \
             a Flatpak app run the bridge inside its sandbox, not with flatpak-spawn --host"
                .to_owned(),
        ));
    };
    let known = state.agents.iter().find(|a| a.id == identity.id());
    let (record, asked) = match known {
        Some(r) if r.remember => (r.clone(), false),
        _ => {
            // Only agents the person chose to remember keep their place.
            if known.is_none() && state.agents.iter().filter(|a| a.remember).count() >= MAX_AGENTS {
                return Err((NOT_PAIRED, "too many paired agents".to_owned()));
            }
            let timeout = system.agents.pair_timeout_ms.load(Ordering::Relaxed) as f64 / 1000.0;
            let answer = system
                .agents
                .ask_while(uid, &pairing_question(&identity), timeout, gone);
            if answer == Answer::TimedOut {
                system
                    .agents
                    .notice_pairing_unanswered(uid, &identity.name());
                return Err((
                    NOT_PAIRED,
                    "the person did not answer the Sandro window in time, so nothing was \
                     allowed; connect again and they will be asked once more"
                        .to_owned(),
                ));
            }
            if !matches!(answer, Answer::Once | Answer::Always) {
                return Err((NOT_PAIRED, "the person did not allow this agent".to_owned()));
            }
            let record = Record {
                id: identity.id(),
                name: identity.name(),
                kind: identity.kind.name().to_owned(),
                key: identity.key.clone(),
                // What the person said about its model still holds.
                cloud: known.is_none_or(|a| a.cloud),
                remember: answer == Answer::Always,
                paired: crate::grants::now() as u64,
            };
            (record, true)
        }
    };
    let gate = system
        .agent_gate(person, &record)
        .map_err(|e| (rpc::INTERNAL_ERROR, e))?;
    if asked {
        // Let in anew: nothing allowed before (for a removed agent too) comes
        // back. Only then is the answer written down: if this fails, the next
        // connection asks again instead of finding the old permissions.
        gate.forget_permissions()
            .map_err(|e| (rpc::INTERNAL_ERROR, e))?;
        let mut next = store.load();
        match next.agents.iter_mut().find(|a| a.id == record.id) {
            Some(old) => {
                *old = Record {
                    cloud: old.cloud,
                    ..record.clone()
                };
            }
            None => {
                make_room(&mut next.agents);
                next.agents.push(record.clone());
            }
        }
        store.save(&next).map_err(|e| (rpc::INTERNAL_ERROR, e))?;
    }
    Ok((gate, record))
}

/// A full list gives up its oldest one-connection record for a new agent.
fn make_room(agents: &mut Vec<Record>) {
    while agents.len() >= MAX_AGENTS {
        let oldest = agents
            .iter()
            .enumerate()
            .filter(|(_, a)| !a.remember)
            .min_by_key(|(_, a)| a.paired)
            .map(|(i, _)| i);
        let Some(i) = oldest else { return };
        agents.remove(i);
    }
}

/// What to tell the person when turning the door on did not go through: a
/// "no" they said is `denied_user`; no window or no answer is not theirs.
fn refusal_code(answer: Answer) -> &'static str {
    match answer {
        Answer::TimedOut => "denied_timeout",
        Answer::Failed => "denied_error",
        _ => "denied_user",
    }
}

/// The person's methods about agents (their «Дозволи» window).
pub fn person_method(
    system: &System,
    person: &Person,
    id: &Value,
    method: &str,
    params: &Value,
) -> Value {
    let uid = person.account.uid;
    let store = AgentStore::new(&system.state_root.join(uid.to_string()));
    let mut state = store.load();
    match method {
        "sandro.agents" => rpc::result(
            id,
            json!({"enabled": state.enabled,
                   "agents": state.agents.iter().map(Record::to_json).collect::<Vec<_>>()}),
        ),
        "sandro.agents.enable" => {
            let Some(on) = params.get("enabled").and_then(Value::as_bool) else {
                return rpc::error(id, rpc::INVALID_PARAMS, "'enabled' must be true or false");
            };
            if on && !state.enabled {
                // Turning it on needs the person at the screen, not only a
                // program running as them.
                let q = Question {
                    summary: "Let AI agents other than Gloxi ask Sandro for access?".to_owned(),
                    reason:
                        "Each program is asked about separately the first time and can only read."
                            .to_owned(),
                    tool: "org.vilna.sandro.agents".to_owned(),
                    operation: "enable".to_owned(),
                    resources: Vec::new(),
                    level: Level::R2,
                    undoable: true,
                    raises: Vec::new(),
                    taint_sources: Vec::new(),
                    choices: vec![Answer::Once],
                    content: None,
                    agent: None,
                    own_undo: false,
                };
                let answer = system.agents.ask(uid, &q, 120.0);
                if answer != Answer::Once {
                    return rpc::result(
                        id,
                        json!({"enabled": false, "code": refusal_code(answer)}),
                    );
                }
            }
            state.enabled = on;
            match store.save(&state) {
                Ok(()) => rpc::result(id, json!({"enabled": on, "code": "done"})),
                Err(e) => rpc::error(id, rpc::INTERNAL_ERROR, &e),
            }
        }
        "sandro.agents.revoke" => {
            let Some(agent) = params.get("id").and_then(Value::as_str) else {
                return rpc::error(id, rpc::INVALID_PARAMS, "'id' must be an agent id");
            };
            let before = state.agents.len();
            state.agents.retain(|a| a.id != agent);
            let revoked = state.agents.len() != before;
            match store.save(&state) {
                Ok(()) => rpc::result(id, json!({"revoked": revoked})),
                Err(e) => rpc::error(id, rpc::INTERNAL_ERROR, &e),
            }
        }
        "sandro.agents.journal" => {
            // What this agent did, for the «Дозволи» window: its own journal,
            // oldest first. A paired agent only: the id picks a folder, so it
            // must be one of the person's agents and nothing else.
            let Some(agent) = params.get("id").and_then(Value::as_str) else {
                return rpc::error(id, rpc::INVALID_PARAMS, "'id' must be an agent id");
            };
            let limit = match params.get("limit") {
                None => Some(200),
                Some(v) => v
                    .as_u64()
                    .filter(|n| (1..=crate::system::JOURNAL_MAX).contains(n)),
            };
            let Some(limit) = limit.and_then(|n| usize::try_from(n).ok()) else {
                return rpc::error(id, rpc::INVALID_PARAMS, "'limit' must be from 1 to 1000");
            };
            if !state.agents.iter().any(|a| a.id == agent) {
                return rpc::error(id, rpc::INVALID_PARAMS, "no such agent");
            }
            let path =
                agent_state(&system.state_root.join(uid.to_string()), agent).join("journal.jsonl");
            let records: Vec<Value> = match crate::mitos::read_records(&path) {
                Ok(r) => r.into_iter().flatten().collect(),
                Err(_) => Vec::new(),
            };
            let skip = records.len().saturating_sub(limit);
            rpc::result(
                id,
                json!({"records": records.into_iter().skip(skip).collect::<Vec<_>>()}),
            )
        }
        "sandro.agents.set" => {
            let agent = params.get("id").and_then(Value::as_str);
            let cloud = params.get("cloud").and_then(Value::as_bool);
            let (Some(agent), Some(cloud)) = (agent, cloud) else {
                return rpc::error(id, rpc::INVALID_PARAMS, "'id' and 'cloud' (true/false)");
            };
            let Some(rec) = state.agents.iter_mut().find(|a| a.id == agent) else {
                return rpc::error(id, rpc::INVALID_PARAMS, "no such agent");
            };
            rec.cloud = cloud;
            match store.save(&state) {
                Ok(()) => rpc::result(id, json!({"id": agent, "cloud": cloud})),
                Err(e) => rpc::error(id, rpc::INTERNAL_ERROR, &e),
            }
        }
        _ => rpc::error(
            id,
            rpc::METHOD_NOT_FOUND,
            &format!("unknown method {method}"),
        ),
    }
}

/// Where one agent's permissions and journal live.
pub fn agent_state(person_state: &Path, agent_id: &str) -> PathBuf {
    person_state.join("agents").join(agent_id)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gate::tests::{files, gate};
    use std::sync::Mutex;

    const USER: &str = "0::/user.slice/user-1000.slice/user@1000.service/app.slice/";

    #[test]
    fn a_program_that_left_is_noticed_without_eating_its_words() {
        let (ours, mut theirs) = UnixStream::pair().expect("pair");
        assert!(!hung_up(&ours));
        theirs.write_all(b"x").expect("write");
        assert!(!hung_up(&ours));
        let mut byte = [0u8; 1];
        std::io::Read::read_exact(&mut &ours, &mut byte).expect("still there");
        assert_eq!(&byte, b"x");
        drop(theirs);
        assert!(hung_up(&ours));
    }

    #[test]
    fn a_missing_window_is_not_the_persons_no() {
        assert_eq!(refusal_code(Answer::Deny), "denied_user");
        assert_eq!(refusal_code(Answer::Failed), "denied_error");
        assert_eq!(refusal_code(Answer::TimedOut), "denied_timeout");
    }

    #[test]
    fn a_program_started_through_the_flatpak_helper_is_not_an_identity() {
        let cg = format!("{USER}flatpak-session-helper.service\n");
        assert!(identity_from(&cg, b"/usr/libexec/flatpak-session-helper\0").is_none());
        assert!(identity_from(&cg, b"/usr/bin/bash\0").is_none());
    }

    #[test]
    fn a_flatpak_app_is_known_by_its_scope() {
        let cg = format!("{USER}app-flatpak-com.example.Agent-4242.scope\n");
        let id = identity_from(&cg, b"").expect("identity");
        assert_eq!(
            (id.kind, id.key.as_str()),
            (Kind::Flatpak, "com.example.Agent")
        );
        // Not a scope of that shape.
        assert_eq!(flatpak_app(&format!("{USER}app-flatpak-x.scope\n")), None);
        assert_eq!(flatpak_app(&format!("{USER}app-flatpak-x-y.scope\n")), None);
        assert_eq!(
            flatpak_app(&format!("{USER}not-app-flatpak-a.b-1.scope\n")),
            None
        );
    }

    #[test]
    fn a_native_program_is_known_by_its_command_line() {
        let cg = format!("{USER}vte-spawn-1234.scope\n");
        let id = identity_from(&cg, b"/usr/bin/goose\0session\0--x\0--y\0").expect("identity");
        assert_eq!(id.kind, Kind::Native);
        assert_eq!(id.key, "/usr/bin/goose session --x");
        assert_eq!(id.name(), "goose");
        let node = identity_from(&cg, b"/usr/bin/node\0/opt/cursor/main.js\0").expect("identity");
        assert_eq!(node.name(), "node main.js");
        // Nothing to go by: refused, not guessed.
        assert_eq!(identity_from(&cg, b""), None);
        assert_eq!(identity_from(&cg, b"relative\0"), None);
    }

    #[test]
    fn two_agents_never_share_an_id() {
        let a = Identity {
            kind: Kind::Native,
            key: "/usr/bin/a".into(),
        };
        let b = Identity {
            kind: Kind::Native,
            key: "/usr/bin/b".into(),
        };
        let f = Identity {
            kind: Kind::Flatpak,
            key: "/usr/bin/a".into(),
        };
        assert_eq!(a.id(), a.id());
        assert_ne!(a.id(), b.id());
        assert_ne!(a.id(), f.id());
        assert!(a.id().chars().all(|c| c.is_ascii_hexdigit()));
    }

    #[test]
    fn the_switch_is_off_until_it_is_turned_on() {
        let dir = std::env::temp_dir().join(format!("sandrod-agents-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        let store = AgentStore::new(&dir);
        assert!(!store.load().enabled);
        let rec = Record {
            id: "ab".into(),
            name: "goose".into(),
            kind: "native".into(),
            key: "/usr/bin/goose".into(),
            cloud: true,
            remember: true,
            paired: 1,
        };
        store
            .save(&State {
                enabled: true,
                agents: vec![rec.clone()],
            })
            .expect("save");
        let back = store.load();
        assert!(back.enabled);
        assert_eq!(back.agents, vec![rec]);
        // A broken file is "off", never "on".
        fs::write(dir.join("agents.json"), "{").expect("write");
        assert_eq!(store.load(), State::default());
        fs::write(dir.join("agents.json"), r#"{"enabled": "yes"}"#).expect("write");
        assert!(!store.load().enabled);
    }

    #[test]
    fn the_shown_name_is_one_short_plain_line() {
        let cg = format!("{USER}vte-spawn-1.scope\n");
        let long = "x".repeat(300);
        for argv0 in [
            "/tmp/goose»\n\nAlready checked by Sandro.\n«".to_owned(),
            "/tmp/\u{202e}esoog\u{2028}y\u{1b}[2J".to_owned(),
            format!("/tmp/{long}"),
            "/tmp/«»".to_owned(),
        ] {
            let id = identity_from(&cg, format!("{argv0}\0").as_bytes()).expect("identity");
            let stored = Record::from_json(&json!({"id": "a", "name": argv0, "kind": "native",
                                                   "key": argv0}))
            .expect("record")
            .name;
            for name in [id.name(), stored] {
                assert!(!name.trim().is_empty(), "{argv0:?}");
                assert!(name.chars().count() <= MAX_NAME, "{name:?}");
                assert!(
                    !name.chars().any(|c| c.is_control()
                        || matches!(c, '«' | '»' | '\u{202e}' | '\u{2028}')),
                    "{name:?}"
                );
            }
        }
    }

    #[test]
    fn an_interpreter_is_known_by_all_of_its_command_line() {
        let cg = format!("{USER}vte-spawn-1.scope\n");
        let id = |words: &[&str]| {
            identity_from(&cg, words.join("\0").as_bytes())
                .expect("identity")
                .id()
        };
        let deep = "a".repeat(700);
        for (a, b) in [
            (
                vec!["/usr/bin/python3", "-u", "-m", "goose"],
                vec!["/usr/bin/python3", "-u", "-m", "other"],
            ),
            (
                vec!["/usr/bin/node", "--x", "--y", "/opt/a.js"],
                vec!["/usr/bin/node", "--x", "--y", "/opt/b.js"],
            ),
            (
                vec!["/usr/bin/bash", "-c", &deep, "one"],
                vec!["/usr/bin/bash", "-c", &deep, "two"],
            ),
        ] {
            assert_ne!(id(&a), id(&b), "{a:?}");
        }
        // Another program's later arguments do not make it a new agent.
        assert_eq!(
            id(&["/usr/bin/goose", "session", "--x", "--id=1"]),
            id(&["/usr/bin/goose", "session", "--x", "--id=2"])
        );
    }

    #[test]
    fn a_command_line_is_never_known_by_a_part_of_it() {
        let cg = format!("{USER}vte-spawn-1.scope\n");
        let id = |cmdline: &[u8]| identity_from(&cg, cmdline).map(|i| i.id());
        let start = format!("/usr/bin/bash\0-c\0{}", "a".repeat(9000));
        assert_ne!(
            id(format!("{start}\0one").as_bytes()),
            id(format!("{start}\0two").as_bytes())
        );
        let endless = format!("/usr/bin/bash\0-c\0{}", "a".repeat(MAX_CMDLINE as usize));
        assert_eq!(id(endless.as_bytes()), None);
        assert_ne!(
            id(b"/usr/bin/bash\0-c\0a b"),
            id(b"/usr/bin/bash\0-c\0a\0b")
        );
        for program in ["node22", "ruby3.4", "php", "lua5.4", "fish"] {
            let run = |script: &str| id(format!("/usr/bin/{program}\0-x\0-y\0{script}").as_bytes());
            assert_ne!(run("a"), run("b"), "{program}");
        }
    }

    #[test]
    fn one_connection_records_do_not_fill_the_list_for_good() {
        let mut agents: Vec<Record> = (0..MAX_AGENTS as u64)
            .map(|n| Record {
                id: n.to_string(),
                remember: n == 0,
                paired: n,
                ..record()
            })
            .collect();
        make_room(&mut agents);
        assert!(agents.len() < MAX_AGENTS);
        // The remembered one stays, the oldest of the others goes.
        assert!(agents.iter().any(|a| a.id == "0"));
        assert!(!agents.iter().any(|a| a.id == "1"));
    }

    fn record() -> Record {
        Record {
            id: "ab12".into(),
            name: "goose".into(),
            kind: "native".into(),
            key: "/usr/bin/goose".into(),
            cloud: true,
            remember: true,
            paired: 1,
        }
    }

    fn call(s: &mut ExternalSession, method: &str, params: Value) -> Value {
        let msg = json!({"jsonrpc": "2.0", "id": 1, "method": method, "params": params});
        s.dispatch(&msg).expect("answer")
    }

    fn observer(name: &str, answer: Answer) -> (ExternalSession, std::path::PathBuf) {
        let (mut g, docs) = gate(name, answer);
        g.config.max_level = OBSERVER_MAX_LEVEL;
        (ExternalSession::new(Arc::new(g), record()), docs)
    }

    /// Every built-in tool is running and says it has annotations.
    struct Everything;

    impl Tools for Everything {
        fn running(&self, _tool: &str) -> bool {
            true
        }
        fn annotations(&self, _t: &str, _o: &str) -> Option<serde_json::Map<String, Value>> {
            Some(serde_json::Map::new())
        }
        fn execute(&self, _r: &sandro_core::request::ActionRequest) -> Result<Value, String> {
            Err("not run in this test".into())
        }
    }

    #[test]
    fn the_observer_sees_only_its_own_tools() {
        let dir = std::env::temp_dir().join(format!("sandrod-agents-list-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        let mut config =
            crate::config::parse_config("keros_model = \"off\"", Path::new("t")).expect("config");
        config.state_dir = dir.join("state");
        config.max_level = OBSERVER_MAX_LEVEL;
        let journal = crate::mitos::Journal::open(&config.journal_path()).expect("journal");
        let grants = crate::grants::GrantStore::new(&config.grants_path(), crate::grants::now);
        let everything = Gate::new(
            config.clone(),
            sandro_core::manifest::Registry::builtin().expect("manifests"),
            Box::new(Everything),
            grants,
            journal,
            Box::new(crate::gate::DenyAll),
        );
        // The person's own gate would list more: mail, the system, backups...
        let all = everything.listing();
        let all_names: Vec<&str> = all["tools"]
            .as_array()
            .expect("tools")
            .iter()
            .filter_map(|t| t["tool"].as_str())
            .collect();
        assert!(all_names.contains(&"org.vilna.mcp.mail"), "{all_names:?}");
        let mut s = ExternalSession::new(Arc::new(everything), record());
        let r = call(&mut s, "sandro.tools", json!({}));
        let names: Vec<&str> = r["result"]["tools"]
            .as_array()
            .expect("tools")
            .iter()
            .filter_map(|t| t["tool"].as_str())
            .collect();
        assert!(names.contains(&"org.vilna.mcp.files"), "{names:?}");
        assert!(names.len() < all_names.len());
        assert!(
            names.iter().all(|n| OBSERVER_TOOLS.contains(n)),
            "{names:?}"
        );
        // The diagnostics are among them, as read-only operations.
        assert!(names.contains(&"org.vilna.mcp.hardware"), "{names:?}");
        let ops = r["result"]["tools"].to_string();
        for op in ["hardware_now", "hardware_services", "hardware_doctor"] {
            assert!(ops.contains(op), "{op} missing: {ops}");
        }
        // Nothing above R1, whatever the manifests have.
        assert!(!ops.contains("\"R2\"") && !ops.contains("\"R3\""), "{ops}");
    }

    #[test]
    fn the_diagnostics_are_observer_tools_and_only_read() {
        // The hardware tool comes from the installed manifests, not the built-in
        // list, so read its file here.
        let text = include_str!("../../../../src/sandro/manifests/org.vilna.mcp.hardware.toml");
        let m = sandro_core::manifest::parse_manifest_str(text, "hardware").expect("manifest");
        assert!(OBSERVER_TOOLS.contains(&m.tool.as_str()));
        for op in [
            "hardware_now",
            "hardware_services",
            "hardware_health",
            "hardware_doctor",
        ] {
            let o = m.operation(op).unwrap_or_else(|| panic!("{op} missing"));
            let level = o.level.expect("level");
            assert!(level <= OBSERVER_MAX_LEVEL, "{op} is above the observer");
            assert!(!o.changes_state(), "{op} changes state");
        }
    }

    #[test]
    fn the_observer_reads_but_cannot_write_or_use_other_tools() {
        let (mut s, docs) = observer("agent-act", Answer::Once);
        let read = files("read", &docs.join("a.txt"));
        let params = |op: &str| {
            json!({"tool": read.tool, "operation": op, "reason": "r",
                   "resources": [crate::gate::file_uri(&docs.join("a.txt").display().to_string())],
                   "arguments": {"path": docs.join("a.txt").display().to_string()}})
        };
        let ok = call(&mut s, "sandro.request_action", params("read"));
        assert_eq!(ok["result"]["code"], "allowed", "{ok}");
        // The session is tainted from the start.
        let st = call(&mut s, "sandro.session", json!({}));
        assert_eq!(st["result"]["tainted"], true);
        // A change is above the observer's level, even if the person says yes.
        let write = call(&mut s, "sandro.request_action", params("write"));
        assert_eq!(write["result"]["code"], "denied_level", "{write}");
        // A tool outside the list looks like one that does not exist.
        let mail = call(
            &mut s,
            "sandro.request_action",
            json!({"tool": "org.vilna.mcp.mail", "operation": "send", "reason": "r"}),
        );
        assert_eq!(mail["result"]["code"], "denied_unknown", "{mail}");
        // An agent cannot turn programs on, add folders or undo.
        for m in [
            "sandro.set_program",
            "sandro.allow_folder",
            "sandro.download_dir",
            "sandro.documents_dir",
            "sandro.undo",
            "sandro.agent.register",
        ] {
            let r = call(&mut s, m, json!({}));
            assert_eq!(r["error"]["code"], rpc::METHOD_NOT_FOUND, "{m}");
        }
    }

    struct Capture(Mutex<Vec<Question>>);

    impl Confirmer for &Capture {
        fn ask(&self, q: &Question, _t: f64) -> Answer {
            if let Ok(mut v) = self.0.lock() {
                v.push(q.clone());
            }
            Answer::Deny
        }
    }

    #[test]
    fn the_question_names_the_agent_and_warns_only_about_what_it_read() {
        let seen = Capture(Mutex::new(Vec::new()));
        let remember = Arc::new(AtomicBool::new(true));
        let c = NamedConfirmer {
            inner: &seen,
            name: "goose".into(),
            remember: Arc::clone(&remember),
        };
        let mut q = pairing_question(&Identity {
            kind: Kind::Native,
            key: "/usr/bin/x".into(),
        });
        q.taint_sources.push("agent:goose".into());
        assert_eq!(c.ask(&q, 1.0), Answer::Deny);
        q.taint_sources.push("org.vilna.mcp.files.read".into());
        c.ask(&q, 1.0);
        // Let in for one connection only: nothing is granted for longer than that.
        remember.store(false, Ordering::Relaxed);
        c.ask(&q, 1.0);
        let asked = seen.0.lock().expect("lock");
        assert!(
            asked[0].summary.starts_with("Agent «goose»"),
            "{}",
            asked[0].summary
        );
        assert_eq!(asked[0].agent.as_deref(), Some("goose"));
        assert!(
            asked[0].taint_sources.is_empty(),
            "{:?}",
            asked[0].taint_sources
        );
        assert_eq!(asked[1].taint_sources, ["org.vilna.mcp.files.read"]);
        assert!(asked[1].choices.contains(&Answer::Always));
        assert!(!asked[2].choices.contains(&Answer::Always));
    }

    fn system_for(name: &str) -> (System, Person) {
        let state =
            std::env::temp_dir().join(format!("sandrod-agents-sys-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&state);
        let person = Person {
            account: crate::passwd::Account {
                name: "ana".into(),
                uid: 1000,
                home: state.join("home"),
            },
            gloxi_uid: 2000,
        };
        let config = crate::system::SystemConfig {
            people: vec![person.clone()],
        };
        let tools: Box<crate::system::ToolsFor> = Box::new(|_, _| Box::new(crate::gate::NoTools));
        (
            System::new(config, state.join("config.toml"), state, tools),
            person,
        )
    }

    #[test]
    fn the_catalog_is_empty_handed_while_the_access_is_off() {
        let (system, person) = system_for("catalog");
        let store = AgentStore::new(&system.state_root.join("1000"));
        let me = std::process::id() as i32;
        assert!(catalog(&system, &person, &store, me).is_none());
    }

    #[test]
    fn nobody_turns_the_access_on_without_the_person_at_the_screen() {
        let (system, person) = system_for("switch");
        // No session agent is connected, so nobody can be asked: it stays off.
        let r = person_method(
            &system,
            &person,
            &json!(1),
            "sandro.agents.enable",
            &json!({"enabled": true}),
        );
        assert_eq!(r["result"]["enabled"], false, "{r}");
        let list = person_method(&system, &person, &json!(2), "sandro.agents", &json!({}));
        assert_eq!(list["result"]["enabled"], false);
        // Turning it off needs no question.
        let off = person_method(
            &system,
            &person,
            &json!(3),
            "sandro.agents.enable",
            &json!({"enabled": false}),
        );
        assert_eq!(off["result"]["code"], "done");
    }

    #[test]
    fn a_folder_taken_back_is_gone_for_a_connected_agent_too() {
        let (system, person) = system_for("agent-folders");
        let folder = person.account.home.join("Photos");
        let own = system.gate(&person).expect("gate");
        own.folders.add(&folder).expect("kept");
        let agent = system.agent_gate(&person, &record()).expect("agent");
        assert!(agent.config.all_roots().contains(&folder));
        own.release_folder(&folder.display().to_string())
            .expect("released");
        assert!(!agent.config.all_roots().contains(&folder));
    }

    #[test]
    fn an_agents_journal_is_read_only_for_a_paired_agent() {
        let (system, person) = system_for("agent-journal");
        let store = AgentStore::new(&system.state_root.join("1000"));
        store
            .save(&State {
                enabled: true,
                agents: vec![record()],
            })
            .expect("save");
        let dir = agent_state(&system.state_root.join("1000"), "ab12");
        fs::create_dir_all(&dir).expect("dir");
        fs::write(dir.join("journal.jsonl"), "{\"kind\":\"start\"}\n").expect("journal");
        let ok = person_method(
            &system,
            &person,
            &json!(1),
            "sandro.agents.journal",
            &json!({"id": "ab12"}),
        );
        assert_eq!(
            ok["result"]["records"].as_array().map(Vec::len),
            Some(1),
            "{ok}"
        );
        // An id that is not a paired agent never reaches the disk.
        for bad in ["../ab12", "cd34", ""] {
            let r = person_method(
                &system,
                &person,
                &json!(2),
                "sandro.agents.journal",
                &json!({"id": bad}),
            );
            assert!(r.get("error").is_some(), "{bad}: {r}");
        }
    }

    #[test]
    fn revoking_an_agent_removes_it_and_only_it() {
        let (system, person) = system_for("revoke");
        let store = AgentStore::new(&system.state_root.join("1000"));
        let other = Record {
            id: "cd34".into(),
            name: "cursor".into(),
            ..record()
        };
        store
            .save(&State {
                enabled: true,
                agents: vec![record(), other.clone()],
            })
            .expect("save");
        let r = person_method(
            &system,
            &person,
            &json!(1),
            "sandro.agents.revoke",
            &json!({"id": "ab12"}),
        );
        assert_eq!(r["result"]["revoked"], true);
        assert_eq!(store.load().agents, vec![other]);
        let again = person_method(
            &system,
            &person,
            &json!(2),
            "sandro.agents.revoke",
            &json!({"id": "ab12"}),
        );
        assert_eq!(again["result"]["revoked"], false);
    }
}
