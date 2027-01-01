// SPDX-License-Identifier: GPL-3.0-or-later
//! The system service (step 6 of ADR 0013): one `sandrod` for everybody.
//!
//! It runs as the system user `sandro` and tells callers apart by the uid
//! the kernel reports for the socket (`SO_PEERCRED`). `/etc/sandro/system.toml`
//! lists the people and, for each, the system user their Gloxi runs as:
//!
//! ```toml
//! [[person]]
//! user = "denys"          # the person
//! gloxi = "gloxi-denys"   # the system user of their Gloxi
//! ```
//!
//! A connection from a person's Gloxi asks for actions on that person's
//! behalf; a connection from the person is their session agent
//! (`sandro-agent`), which shows Sandro's questions on their screen. Anybody
//! else gets no answer. Each person has their own permissions, journal and
//! sessions in `<state>/<uid>/`, so one person's "always" never covers another.

use std::collections::{HashMap, HashSet};
use std::io::{BufReader, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{RecvTimeoutError, Sender, channel};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use toml::Table;

use crate::config::{Config, Owner};
use crate::gate::{Answer, Confirmer, Gate, Question, Session, Tools};
use crate::passwd::{self, Account};
use crate::polkit::Pkcheck;
use crate::rpc;
use crate::snapshots::{Snapper, Snapshots};

pub const SYSTEM_CONFIG: &str = "/etc/sandro/system.toml";
/// Where the bridge of an outside agent connects (ADR 0038).
pub const AGENTS_SOCKET: &str = "/run/sandro-agents/agents.sock";
pub const CONFIG: &str = "/etc/sandro/config.toml";
pub const STATE: &str = "/var/lib/sandro";
pub const SNAPPER_CONFIGS: &str = "/etc/snapper/configs";
/// How long a question may wait in all while the person's screen is locked
/// or blank (`sandro.agent.away`): the person stepped away, they did not say
/// no (Build15.6: the screen locked and the action was refused after two
/// minutes). Time on a locked screen does not count towards
/// `confirm_timeout`, up to this.
pub const AWAY_CAP: f64 = 1800.0;
/// How often a waiting question checks the clock and the screen.
const ASK_STEP: Duration = Duration::from_millis(200);

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Person {
    pub account: Account,
    pub gloxi_uid: u32,
}

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct SystemConfig {
    pub people: Vec<Person>,
}

/// Who is on the other end of a connection.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role<'a> {
    /// A person's Gloxi: asks for actions for this person.
    Gloxi(&'a Person),
    /// The person themself: their session agent.
    Agent(&'a Person),
}

impl SystemConfig {
    pub fn role(&self, uid: u32) -> Option<Role<'_>> {
        if let Some(p) = self.people.iter().find(|p| p.gloxi_uid == uid) {
            return Some(Role::Gloxi(p));
        }
        self.people
            .iter()
            .find(|p| p.account.uid == uid)
            .map(Role::Agent)
    }
}

pub fn parse_system(
    text: &str,
    source: &Path,
    accounts: &[Account],
) -> Result<SystemConfig, String> {
    let at = source.display();
    let data: Table = text.parse().map_err(|e| format!("{at}: {e}"))?;
    if let Some(k) = data.keys().find(|k| k.as_str() != "person") {
        return Err(format!("{at}: unknown key {k}"));
    }
    let mut people: Vec<Person> = Vec::new();
    let entries = match data.get("person") {
        None => &Vec::new(),
        Some(toml::Value::Array(a)) => a,
        Some(_) => return Err(format!("{at}: person must be a list ([[person]])")),
    };
    for entry in entries {
        let t = entry
            .as_table()
            .ok_or_else(|| format!("{at}: each [[person]] is a table"))?;
        if let Some(k) = t.keys().find(|k| !["user", "gloxi"].contains(&k.as_str())) {
            return Err(format!("{at}: unknown key person.{k}"));
        }
        let field = |name: &str| {
            t.get(name)
                .and_then(toml::Value::as_str)
                .ok_or_else(|| format!("{at}: person.{name} must be a user name"))
        };
        let (user, gloxi) = (field("user")?, field("gloxi")?);
        let account = passwd::find(accounts, user)
            .ok_or_else(|| format!("{at}: no such user {user}"))?
            .clone();
        let gloxi_uid = passwd::find(accounts, gloxi)
            .ok_or_else(|| format!("{at}: no such user {gloxi}"))?
            .uid;
        if account.uid == 0 || gloxi_uid == 0 {
            return Err(format!("{at}: root is neither a person nor a Gloxi here"));
        }
        if account.uid == gloxi_uid {
            return Err(format!("{at}: {user}'s Gloxi must be a user of its own"));
        }
        let all: Vec<u32> = people
            .iter()
            .flat_map(|p| [p.account.uid, p.gloxi_uid])
            .collect();
        if all.contains(&account.uid) || all.contains(&gloxi_uid) {
            return Err(format!("{at}: {user} or {gloxi} is listed twice"));
        }
        people.push(Person { account, gloxi_uid });
    }
    Ok(SystemConfig { people })
}

pub fn load_system(path: &Path, accounts: &[Account]) -> Result<SystemConfig, String> {
    match std::fs::read_to_string(path) {
        Ok(text) => parse_system(&text, path, accounts),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(SystemConfig::default()),
        Err(e) => Err(format!("{}: {e}", path.display())),
    }
}

/// The session agent of one person, while it is connected.
struct Link {
    serial: u64,
    writer: Arc<Mutex<UnixStream>>,
    pending: Arc<Mutex<HashMap<String, Sender<Value>>>>,
    /// The agent said the screen is locked or blank.
    away: Arc<AtomicBool>,
    /// Its process, from the socket: the subject polkit judges (polkit.rs).
    pid: Option<i32>,
}

/// How long the agent has to say where a folder leads.
const LOOK_TIMEOUT: Duration = Duration::from_secs(10);

/// How long a person has to answer the pairing of a new agent.
const PAIR_TIMEOUT_MS: u64 = 120_000;

/// At most this many "agent access is off" notifications for one person.
const MAX_OFF_NOTICES: usize = 8;

/// The registered session agents, one per person (the latest wins: a new
/// login replaces the agent of the old one).
pub struct Agents {
    links: Mutex<HashMap<u32, Link>>,
    next: AtomicU64,
    /// Who was already told that agent access is off: once per program.
    told_off: Mutex<HashSet<(u32, String)>>,
    /// [`AWAY_CAP`]; shorter in tests.
    away_cap: f64,
    /// How long the pairing window waits, ms; shorter in tests.
    pub(crate) pair_timeout_ms: AtomicU64,
}

impl Default for Agents {
    fn default() -> Agents {
        Agents {
            links: Mutex::default(),
            next: AtomicU64::default(),
            told_off: Mutex::default(),
            away_cap: AWAY_CAP,
            pair_timeout_ms: AtomicU64::new(PAIR_TIMEOUT_MS),
        }
    }
}

fn send(writer: &Mutex<UnixStream>, msg: &Value) -> bool {
    let Ok(mut w) = writer.lock() else {
        return false;
    };
    w.write_all(&crate::encode(msg)).is_ok()
}

impl Agents {
    fn register(
        &self,
        uid: u32,
        writer: Arc<Mutex<UnixStream>>,
        pending: Arc<Mutex<HashMap<String, Sender<Value>>>>,
        away: Arc<AtomicBool>,
        pid: Option<i32>,
    ) -> u64 {
        let serial = self.next.fetch_add(1, Ordering::Relaxed);
        if let Ok(mut links) = self.links.lock() {
            links.insert(
                uid,
                Link {
                    serial,
                    writer,
                    pending,
                    away,
                    pid,
                },
            );
        }
        serial
    }

    /// A notification on the person's screen that a program asked while agent
    /// access is off. Once per program until sandrod restarts; nobody to tell
    /// (no session agent) does not count.
    pub fn notice_access_off(&self, uid: u32, program: Option<&str>) {
        let program: String = program.unwrap_or("").chars().take(80).collect();
        let Some(writer) = self
            .links
            .lock()
            .ok()
            .and_then(|l| l.get(&uid).map(|l| Arc::clone(&l.writer)))
        else {
            return;
        };
        let Ok(mut told) = self.told_off.lock() else {
            return;
        };
        // A program that changes its name each time must not flood the screen.
        if told.iter().filter(|(u, _)| *u == uid).count() >= MAX_OFF_NOTICES
            || !told.insert((uid, program.clone()))
        {
            return;
        }
        drop(told);
        let msg = json!({"jsonrpc": "2.0", "method": "sandro.agent.notice",
                         "params": {"kind": "agent_access_off", "program": program}});
        send(&writer, &msg);
    }

    /// A notification that the pairing window closed with no answer. The window
    /// goes away by itself, so without this the person cannot tell that a
    /// program asked and got nothing. It stays in the list of notifications.
    pub fn notice_pairing_unanswered(&self, uid: u32, program: &str) {
        let program: String = program.chars().take(80).collect();
        let Some(writer) = self
            .links
            .lock()
            .ok()
            .and_then(|l| l.get(&uid).map(|l| Arc::clone(&l.writer)))
        else {
            return;
        };
        let msg = json!({"jsonrpc": "2.0", "method": "sandro.agent.notice",
                         "params": {"kind": "agent_pairing_unanswered", "program": program}});
        send(&writer, &msg);
    }

    /// A notification that a program asked and Sandro could not tell which one,
    /// so there was no pairing window either. Once until sandrod restarts.
    pub fn notice_unidentified(&self, uid: u32) {
        let Some(writer) = self
            .links
            .lock()
            .ok()
            .and_then(|l| l.get(&uid).map(|l| Arc::clone(&l.writer)))
        else {
            return;
        };
        let Ok(mut told) = self.told_off.lock() else {
            return;
        };
        // No program has a NUL in its name, so this cannot collide with one.
        if !told.insert((uid, "\0unidentified".to_owned())) {
            return;
        }
        drop(told);
        let msg = json!({"jsonrpc": "2.0", "method": "sandro.agent.notice",
                         "params": {"kind": "agent_unidentified"}});
        send(&writer, &msg);
    }

    /// The process of the person's session agent, while it is connected.
    pub fn pid(&self, uid: u32) -> Option<i32> {
        self.links.lock().ok()?.get(&uid)?.pid
    }

    #[cfg(test)]
    pub fn register_pid_for_tests(&self, uid: u32, pid: i32) -> u64 {
        let (a, _b) = UnixStream::pair().expect("pair");
        self.register(
            uid,
            Arc::new(Mutex::new(a)),
            Arc::default(),
            Arc::default(),
            Some(pid),
        )
    }

    #[cfg(test)]
    pub fn unregister_for_tests(&self, uid: u32, serial: u64) {
        self.unregister(uid, serial);
    }

    fn unregister(&self, uid: u32, serial: u64) {
        if let Ok(mut links) = self.links.lock() {
            if links.get(&uid).is_some_and(|l| l.serial == serial) {
                links.remove(&uid);
            }
        }
    }

    /// One question to the person's agent that needs nobody to answer it.
    /// No agent, an old one or no answer: None.
    fn request(&self, uid: u32, method: &str, params: Value) -> Option<Value> {
        let (writer, pending) = {
            let links = self.links.lock().ok()?;
            let l = links.get(&uid)?;
            (Arc::clone(&l.writer), Arc::clone(&l.pending))
        };
        let id = format!("look-{}", self.next.fetch_add(1, Ordering::Relaxed));
        let (tx, rx) = channel();
        pending.lock().ok()?.insert(id.clone(), tx);
        let request = json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params});
        let reply = send(&writer, &request).then(|| rx.recv_timeout(LOOK_TIMEOUT));
        if let Ok(mut p) = pending.lock() {
            p.remove(&id);
        }
        reply?.ok()
    }

    /// Ask the person's agent where `path` leads: sandrod itself sees no home
    /// (`ProtectHome=yes`).
    pub fn look(&self, uid: u32, path: &Path) -> Option<(PathBuf, bool)> {
        let params = json!({"path": path.to_str()?});
        let reply = self.request(uid, "sandro.agent.look", params)?;
        let real = reply.pointer("/result/real")?.as_str()?;
        let dir = reply.pointer("/result/folder")?.as_bool()?;
        Some((PathBuf::from(real), dir))
    }

    /// A folder of the person's user-dirs (`sandro.agent.download_dir` or
    /// `…documents_dir`), under the name their language gives it.
    pub fn user_dir(&self, uid: u32, method: &str) -> Option<PathBuf> {
        let reply = self.request(uid, method, json!({}))?;
        let path = PathBuf::from(reply.pointer("/result/path")?.as_str()?);
        path.is_absolute().then_some(path)
    }

    /// Show the question on the person's screen and wait for the answer.
    /// An answer that was not offered: "no". No agent or a broken one:
    /// [`Answer::Failed`], a "no" nobody saw. No
    /// answer in time: [`Answer::TimedOut`], which is a "no" too, but not the
    /// person's (Build14.24 reported it as "the user said no"). While the
    /// agent reports the screen locked or blank, the time does not count,
    /// up to [`AWAY_CAP`] in all.
    pub fn ask(&self, uid: u32, question: &Question, timeout: f64) -> Answer {
        self.ask_while(uid, question, timeout, &|| false)
    }

    /// [`Agents::ask`] for somebody who may leave: once `gone` says so, the
    /// window is taken away and the answer is [`Answer::Failed`].
    pub fn ask_while(
        &self,
        uid: u32,
        question: &Question,
        timeout: f64,
        gone: &dyn Fn() -> bool,
    ) -> Answer {
        let (writer, pending, away) = match self.links.lock() {
            Ok(links) => match links.get(&uid) {
                Some(l) => (
                    Arc::clone(&l.writer),
                    Arc::clone(&l.pending),
                    Arc::clone(&l.away),
                ),
                None => return Answer::Failed,
            },
            Err(_) => return Answer::Failed,
        };
        let id = format!("ask-{}", self.next.fetch_add(1, Ordering::Relaxed));
        let (tx, rx) = channel();
        if let Ok(mut p) = pending.lock() {
            p.insert(id.clone(), tx);
        }
        let request = json!({"jsonrpc": "2.0", "id": id, "method": "sandro.agent.ask", "params": question.to_json()});
        let reply = if send(&writer, &request) {
            self.wait(&rx, &away, timeout, gone)
        } else {
            Err(RecvTimeoutError::Disconnected)
        };
        if let Ok(mut p) = pending.lock() {
            p.remove(&id);
        }
        let reply = match reply {
            Ok(reply) => reply,
            Err(RecvTimeoutError::Timeout) => {
                // Take the window away: the answer no longer counts.
                let cancel = json!({"jsonrpc": "2.0", "method": "sandro.agent.cancel", "params": {"id": id}});
                send(&writer, &cancel);
                return Answer::TimedOut;
            }
            // The agent went away or could not be reached, or whoever asked
            // left: then the window has no reason to stay.
            Err(RecvTimeoutError::Disconnected) => {
                if gone() {
                    let cancel = json!({"jsonrpc": "2.0", "method": "sandro.agent.cancel", "params": {"id": id}});
                    send(&writer, &cancel);
                }
                return Answer::Failed;
            }
        };
        let answer = reply
            .get("result")
            .and_then(|r| r.get("answer"))
            .and_then(Value::as_str);
        Answer::of_reply(answer, &question.choices)
    }
}

impl Agents {
    /// The answer, or a timeout once `timeout` seconds have passed with the
    /// screen in use, or [`AWAY_CAP`] (or `timeout`, if longer) in all.
    fn wait(
        &self,
        rx: &std::sync::mpsc::Receiver<Value>,
        away: &AtomicBool,
        timeout: f64,
        gone: &dyn Fn() -> bool,
    ) -> Result<Value, RecvTimeoutError> {
        let timeout = if timeout.is_finite() {
            timeout.max(0.0)
        } else {
            0.0
        };
        let cap = timeout.max(self.away_cap);
        let start = Instant::now();
        let mut counted = 0.0;
        loop {
            let step = Instant::now();
            match rx.recv_timeout(ASK_STEP) {
                Err(RecvTimeoutError::Timeout) => {}
                done => return done,
            }
            if gone() {
                return Err(RecvTimeoutError::Disconnected);
            }
            if !away.load(Ordering::Relaxed) {
                counted += step.elapsed().as_secs_f64();
            }
            if counted >= timeout || start.elapsed().as_secs_f64() >= cap {
                return Err(RecvTimeoutError::Timeout);
            }
        }
    }
}

/// An agent's gate and whether the agent is remembered now.
type AgentGate = (Arc<Gate>, Arc<AtomicBool>);

/// Ask a person through their session agent.
pub struct AgentConfirmer {
    pub uid: u32,
    pub agents: Arc<Agents>,
}

impl Confirmer for AgentConfirmer {
    fn ask(&self, question: &Question, timeout: f64) -> Answer {
        self.agents.ask(self.uid, question, timeout)
    }

    fn look(&self, path: &Path) -> Option<(PathBuf, bool)> {
        self.agents.look(self.uid, path)
    }

    fn download_dir(&self) -> Option<PathBuf> {
        self.agents.user_dir(self.uid, "sandro.agent.download_dir")
    }

    fn documents_dir(&self) -> Option<PathBuf> {
        self.agents.user_dir(self.uid, "sandro.agent.documents_dir")
    }
}

/// Builds the tools a person's Gloxi may use.
pub type ToolsFor = dyn Fn(&Config, &Person) -> Box<dyn Tools> + Send + Sync;

pub struct System {
    pub config: SystemConfig,
    pub config_path: PathBuf,
    pub state_root: PathBuf,
    pub agents: Arc<Agents>,
    pub tools: Box<ToolsFor>,
    gates: Mutex<HashMap<u32, Arc<Gate>>>,
    /// The tools of each person's gate, shared with their agents' gates.
    shared_tools: Mutex<HashMap<u32, Arc<dyn Tools>>>,
    /// One gate per paired outside agent (ADR 0038): its own permissions
    /// and journal.
    agent_gates: Mutex<HashMap<(u32, String), AgentGate>>,
    /// Where snapper keeps its configs: a person with `mitos-<uid>` there
    /// gets Mitos snapshots of their home (ADR 0026).
    pub snapper_configs: PathBuf,
    /// `pkcheck`: polkit for what changes the whole computer (polkit.rs).
    pub pkcheck: PathBuf,
    /// Only the person's own `sandro-agent` unit may register as the session
    /// agent (tests turn this off).
    pub require_agent_unit: bool,
}

impl System {
    pub fn new(
        config: SystemConfig,
        config_path: PathBuf,
        state_root: PathBuf,
        tools: Box<ToolsFor>,
    ) -> System {
        System {
            config,
            config_path,
            state_root,
            agents: Arc::new(Agents::default()),
            tools,
            gates: Mutex::new(HashMap::new()),
            shared_tools: Mutex::new(HashMap::new()),
            agent_gates: Mutex::new(HashMap::new()),
            snapper_configs: PathBuf::from(SNAPPER_CONFIGS),
            pkcheck: PathBuf::from("pkcheck"),
            require_agent_unit: true,
        }
    }

    /// The gate of one paired outside agent (ADR 0038): the person's tools
    /// and folders, but its own permissions and journal, at most R1, and
    /// questions that name the agent.
    pub fn agent_gate(
        &self,
        person: &Person,
        agent: &crate::agents::Record,
    ) -> Result<Arc<Gate>, String> {
        let uid = person.account.uid;
        let key = (uid, agent.id.clone());
        if let Some((g, remember)) = self
            .agent_gates
            .lock()
            .map_err(|_| "gates poisoned".to_owned())?
            .get(&key)
        {
            remember.store(agent.remember, Ordering::Relaxed);
            return Ok(Arc::clone(g));
        }
        let person_gate = self.gate(person)?;
        let tools = self
            .shared_tools
            .lock()
            .map_err(|_| "tools poisoned".to_owned())?
            .get(&uid)
            .cloned()
            .ok_or("no tools for this person")?;
        let mut config = person_gate.config.clone();
        // Only the folders the person allowed when the agent connected, and
        // of those only the ones not taken back since.
        config.allowed_roots = config.all_roots();
        config.within = Some(Box::new(person_gate.config.clone()));
        config.max_level = crate::agents::OBSERVER_MAX_LEVEL;
        config.state_dir =
            crate::agents::agent_state(&self.state_root.join(uid.to_string()), &agent.id);
        let remember = Arc::new(AtomicBool::new(agent.remember));
        let confirmer = crate::agents::NamedConfirmer {
            inner: AgentConfirmer {
                uid,
                agents: Arc::clone(&self.agents),
            },
            name: agent.name.clone(),
            remember: Arc::clone(&remember),
        };
        let gate = Arc::new(crate::build_gate_from(
            config,
            Box::new(crate::agents::SharedTools(tools)),
            Box::new(confirmer),
        )?);
        let start = json!({
            "server": concat!("sandrod/", env!("CARGO_PKG_VERSION")),
            "mode": "agent",
            "agent": {"id": agent.id, "name": agent.name, "kind": agent.kind},
            "person": person.account.name,
        });
        gate.journal()
            .append("start", start, None)
            .map_err(|e| e.0)?;
        self.agent_gates
            .lock()
            .map_err(|_| "gates poisoned".to_owned())?
            .insert(key, (Arc::clone(&gate), remember));
        Ok(gate)
    }

    pub fn owner(&self, person: &Person) -> Owner {
        Owner {
            home: person.account.home.clone(),
            state_dir: self.state_root.join(person.account.uid.to_string()),
        }
    }

    /// The person's own gate, made the first time their Gloxi connects.
    pub(crate) fn gate(&self, person: &Person) -> Result<Arc<Gate>, String> {
        let uid = person.account.uid;
        let mut gates = self.gates.lock().map_err(|_| "gates poisoned".to_owned())?;
        if let Some(g) = gates.get(&uid) {
            return Ok(Arc::clone(g));
        }
        let mut config = crate::config::load_config_for(&self.config_path, &self.owner(person))?;
        // The system Sandro isolates Gloxi from the person: it carries out
        // R3-R4 too, asking every time (ADR 0013, step 7).
        config.max_level = sandro_core::risk::Level::R4;
        let tools: Arc<dyn Tools> = Arc::from((self.tools)(&config, person));
        if let Ok(mut shared) = self.shared_tools.lock() {
            shared.insert(uid, Arc::clone(&tools));
        }
        let tools = Box::new(crate::agents::SharedTools(tools));
        let confirmer = AgentConfirmer {
            uid,
            agents: Arc::clone(&self.agents),
        };
        let snapshots = Snapper::for_person(uid, &person.account.home, &self.snapper_configs)
            .map(|s| Box::new(s) as Box<dyn Snapshots>);
        let mitos = snapshots
            .as_ref()
            .map(|s| s.subvolume().display().to_string());
        let gate = crate::build_gate_from(config, tools, Box::new(confirmer))?;
        let authority = Pkcheck {
            program: self.pkcheck.clone(),
            uid,
            agents: Arc::clone(&self.agents),
        };
        let gate = Arc::new(
            gate.with_snapshots(snapshots)
                .with_authority(Some(Box::new(authority))),
        );
        let start = json!({
            "server": concat!("sandrod/", env!("CARGO_PKG_VERSION")),
            "mode": "system",
            "person": person.account.name,
            // Snapshots of the home (ADR 0026), or null: no undo through them.
            "snapshots": mitos,
        });
        gate.journal()
            .append("start", start, None)
            .map_err(|e| e.0)?;
        gates.insert(uid, Arc::clone(&gate));
        Ok(gate)
    }
}

pub fn serve(listener: &UnixListener, system: Arc<System>) {
    for stream in listener.incoming() {
        match stream {
            Ok(s) => {
                let system = Arc::clone(&system);
                thread::spawn(move || connection(s, &system));
            }
            Err(e) => eprintln!("sandrod: accept: {e}"),
        }
    }
}

/// The socket the bridge of an outside agent connects to (ADR 0038). Only a
/// person from `system.toml` is answered; their Gloxi and everybody else
/// are not.
pub fn serve_agents(listener: &UnixListener, system: Arc<System>) {
    for stream in listener.incoming() {
        match stream {
            Ok(s) => {
                let system = Arc::clone(&system);
                thread::spawn(move || {
                    let Ok(cred) = rustix::net::sockopt::socket_peercred(&s) else {
                        return;
                    };
                    if let Some(Role::Agent(person)) = system.config.role(cred.uid.as_raw()) {
                        crate::agents::serve(s, person, &system);
                    }
                });
            }
            Err(e) => eprintln!("sandrod: accept (agents): {e}"),
        }
    }
}

fn connection(stream: UnixStream, system: &System) {
    let Ok(cred) = rustix::net::sockopt::socket_peercred(&stream) else {
        return;
    };
    match system.config.role(cred.uid.as_raw()) {
        Some(Role::Gloxi(person)) => match system.gate(person) {
            Ok(gate) => crate::serve_connection(stream, gate),
            Err(e) => eprintln!("sandrod: {}: {e}", person.account.name),
        },
        Some(Role::Agent(person)) => agent(stream, person, system),
        // Not one of ours: no answer at all.
        None => {}
    }
}

/// A connection from the person: their session agent, which says hello,
/// registers, then answers `sandro.agent.ask` requests, or their «Дозволи»
/// window, which lists and revokes their permissions, reads their journal
/// and undoes an action. Neither can ask for actions; Gloxi, a different
/// user, can do none of this (protocol.md 2).
fn agent(stream: UnixStream, person: &Person, system: &System) {
    agent_loop(
        stream,
        person.account.uid,
        &system.agents,
        system.require_agent_unit,
        &|id: &Value, method: &str, params: &Value| {
            if method.starts_with("sandro.agents") {
                return crate::agents::person_method(system, person, id, method, params);
            }
            match system.gate(person) {
                Ok(gate) => person_method(&gate, id, method, params),
                Err(e) => rpc::error(id, rpc::INTERNAL_ERROR, &e),
            }
        },
    );
}

/// Is this process in the person's `sandro-agent.service` user unit, running
/// Sandro's own program in isolated mode, and (once REQUIRE_AGENT_LABEL is on,
/// where SELinux knows Sandro's agent domain) labelled as the agent? The control group is systemd's record
/// and the command line is the program's own word; both are names, so the
/// label is the stronger part: it is the policy's to give, not the program's
/// (selinux/sandro.cil, ADR 0038).
fn in_agent_unit(pid: i32) -> bool {
    std::fs::read_to_string(format!("/proc/{pid}/cgroup")).is_ok_and(|t| cgroup_is_agent_unit(&t))
        && std::fs::read(format!("/proc/{pid}/cmdline")).is_ok_and(|c| cmdline_is_agent(&c))
        && label_is_agent(
            label_required(),
            std::fs::read_to_string(format!("/proc/{pid}/attr/current"))
                .ok()
                .as_deref(),
        )
}

/// The SELinux type the session agent's process gets once it has a domain. The
/// module defines none today: the first one could not run python3 (#818).
const AGENT_TYPE: &str = "sandro_agent_t";

/// Whether the label is part of the rule yet. Off until the domain transition
/// has been seen to work on a real system with the package from OBS (#598): a
/// label that does not arrive would leave the person with no Sandro windows.
const REQUIRE_AGENT_LABEL: bool = false;

/// Is the label asked for and does the running policy know the agent type?
fn label_required() -> bool {
    REQUIRE_AGENT_LABEL && policy_knows_agent_type()
}

/// Does the running policy know the agent type? SELinux must be on, and the
/// kernel must accept a context with that type (`/sys/fs/selinux/context`
/// answers the way `security_check_context` does). Without the `sandro-selinux`
/// module, or without SELinux, the control group and command line decide alone.
fn policy_knows_agent_type() -> bool {
    use std::io::{Read, Write};
    if !Path::new("/sys/fs/selinux/enforce").exists() {
        return false;
    }
    let Ok(mut f) = std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open("/sys/fs/selinux/context")
    else {
        return false;
    };
    let ask = format!("system_u:system_r:{AGENT_TYPE}:s0");
    let mut answer = String::new();
    f.write_all(ask.as_bytes()).is_ok()
        && f.read_to_string(&mut answer).is_ok()
        && !answer.is_empty()
}

/// `user:role:type:level` of `/proc/<pid>/attr/current`: the type.
fn context_type(context: &str) -> Option<&str> {
    context.trim_end_matches(['\0', '\n']).split(':').nth(2)
}

/// The label rule: not asked for, or exactly the agent type.
fn label_is_agent(required: bool, attr_current: Option<&str>) -> bool {
    !required || attr_current.and_then(context_type) == Some(AGENT_TYPE)
}

/// The packaged session agent (`%{_bindir}/sandro-agent`).
const AGENT_PROGRAM: &str = "/usr/bin/sandro-agent";

/// `/proc/<pid>/cmdline` (arguments separated by NUL): the packaged script run
/// directly, or by a Python interpreter with only harmless flags. Anything
/// that could run other code (`-c`, `-m`, a different script) is refused.
fn cmdline_is_agent(raw: &[u8]) -> bool {
    let text = String::from_utf8_lossy(raw);
    let args: Vec<&str> = text.trim_end_matches('\0').split('\0').collect();
    let Some((last, head)) = args.split_last() else {
        return false;
    };
    if *last != AGENT_PROGRAM {
        return false;
    }
    let Some((interpreter, flags)) = head.split_first() else {
        return true;
    };
    let name = interpreter.rsplit('/').next().unwrap_or("");
    // `-I` (isolated) is required: the agent must not read PYTHON* variables
    // or the person's own site directory.
    name.starts_with("python")
        && flags.contains(&"-I")
        && flags
            .iter()
            .all(|f| matches!(*f, "-I" | "-s" | "-E" | "-S" | "-u" | "-B" | "-P"))
}

/// `/proc/<pid>/cgroup` text: the last path component of a cgroup line must be
/// the unit itself. A process in a sub-group of the unit still counts, one in
/// a unit that merely contains the name does not.
fn cgroup_is_agent_unit(text: &str) -> bool {
    text.lines().any(|line| {
        let path = line.splitn(3, ':').nth(2).unwrap_or("");
        path.split('/').any(|c| c == "sandro-agent.service") && path.contains("/user@")
    })
}

type PersonMethods<'a> = dyn Fn(&Value, &str, &Value) -> Value + 'a;

fn agent_loop(
    stream: UnixStream,
    uid: u32,
    agents: &Agents,
    require_unit: bool,
    person: &PersonMethods<'_>,
) {
    let Ok(w) = stream.try_clone() else {
        return;
    };
    let pid = rustix::net::sockopt::socket_peercred(&stream)
        .ok()
        .map(|c| c.pid.as_raw_nonzero().get());
    let writer = Arc::new(Mutex::new(w));
    let pending: Arc<Mutex<HashMap<String, Sender<Value>>>> = Arc::default();
    let away = Arc::new(AtomicBool::new(false));
    let mut reader = BufReader::new(stream);
    let mut hello = false;
    let mut serial = None;
    loop {
        let msg = match crate::read_message(&mut reader) {
            crate::Message::End => break,
            crate::Message::TooLong => {
                let e = rpc::error(&Value::Null, rpc::INVALID_REQUEST, "message too long");
                send(&writer, &e);
                break;
            }
            crate::Message::Bad => {
                send(
                    &writer,
                    &rpc::error(&Value::Null, rpc::PARSE_ERROR, "not valid JSON"),
                );
                continue;
            }
            crate::Message::Json(v) => v,
        };
        // An answer to one of our questions.
        if msg.get("method").is_none() {
            if let Some(id) = msg.get("id").and_then(Value::as_str) {
                let waiting = pending.lock().ok().and_then(|mut p| p.remove(id));
                if let Some(tx) = waiting {
                    let _ = tx.send(msg);
                }
            }
            continue;
        }
        let Some(id) = msg.get("id").cloned() else {
            // The person's screen locked or blank, or back in use.
            if hello && msg.get("method").and_then(Value::as_str) == Some("sandro.agent.away") {
                if let Some(a) = msg.pointer("/params/away").and_then(Value::as_bool) {
                    away.store(a, Ordering::Relaxed);
                }
            }
            continue;
        };
        let method = msg.get("method").and_then(Value::as_str).unwrap_or("");
        let reply = match method {
            "sandro.hello" => {
                let speaks = match msg.get("params").and_then(|p| p.get("protocol")) {
                    Some(Value::String(v)) => v == sandro_core::PROTOCOL_VERSION,
                    Some(Value::Array(vs)) => vs.iter().any(|v| v == sandro_core::PROTOCOL_VERSION),
                    _ => false,
                };
                if speaks {
                    hello = true;
                    rpc::result(
                        &id,
                        json!({"protocol": sandro_core::PROTOCOL_VERSION, "server": concat!("sandrod/", env!("CARGO_PKG_VERSION")), "role": "agent"}),
                    )
                } else {
                    rpc::error(
                        &id,
                        rpc::PROTOCOL_MISMATCH,
                        &format!(
                            "this Sandro speaks protocol {}",
                            sandro_core::PROTOCOL_VERSION
                        ),
                    )
                }
            }
            _ if !hello => rpc::error(&id, rpc::HELLO_REQUIRED, "call sandro.hello first"),
            // Any process of the person can connect, so a program in their
            // session (a third-party AI agent, say) could register and answer
            // "yes" to every question, or replace the real agent. Only the
            // `sandro-agent` unit of the person's own systemd may register.
            "sandro.agent.register" if require_unit && !pid.is_some_and(in_agent_unit) => {
                rpc::error(
                    &id,
                    rpc::INVALID_REQUEST,
                    "only the sandro-agent service of this session may register",
                )
            }
            "sandro.agent.register" => {
                if serial.is_none() {
                    serial = Some(agents.register(
                        uid,
                        Arc::clone(&writer),
                        Arc::clone(&pending),
                        Arc::clone(&away),
                        pid,
                    ));
                }
                rpc::result(&id, json!({"registered": true}))
            }
            "sandro.permissions"
            | "sandro.revoke"
            | "sandro.folders"
            | "sandro.release_folder"
            | "sandro.journal"
            | "sandro.undo"
            | "sandro.agents"
            | "sandro.agents.enable"
            | "sandro.agents.revoke"
            | "sandro.agents.journal"
            | "sandro.agents.set" => {
                let params = msg.get("params").cloned().unwrap_or(Value::Null);
                person(&id, method, &params)
            }
            _ => rpc::error(
                &id,
                rpc::METHOD_NOT_FOUND,
                &format!("unknown method {method}"),
            ),
        };
        if !send(&writer, &reply) {
            break;
        }
    }
    if let Some(s) = serial {
        agents.unregister(uid, s);
    }
    // Questions still waiting get "no" now, not at their timeout.
    if let Ok(mut p) = pending.lock() {
        p.clear();
    }
}

/// Most journal records one `sandro.journal` call returns.
pub const JOURNAL_MAX: u64 = 1000;

fn is_id(v: Option<&str>) -> Option<&str> {
    v.filter(|a| !a.is_empty() && a.chars().count() <= 64 && a.chars().all(char::is_alphanumeric))
}

/// The person's own methods (their «Дозволи» window).
fn person_method(gate: &Gate, id: &Value, method: &str, params: &Value) -> Value {
    match method {
        "sandro.permissions" => rpc::result(id, gate.permissions()),
        "sandro.revoke" => match is_id(params.get("grant_id").and_then(Value::as_str)) {
            Some(g) => match gate.revoke(g) {
                Ok(revoked) => rpc::result(id, json!({ "revoked": revoked })),
                Err(e) => rpc::error(id, rpc::INTERNAL_ERROR, &e),
            },
            None => rpc::error(
                id,
                rpc::INVALID_PARAMS,
                "'grant_id' must be a permission id",
            ),
        },
        "sandro.folders" => rpc::result(id, gate.allowed_folders()),
        "sandro.release_folder" => match params.get("path").and_then(Value::as_str) {
            Some(path) => match gate.release_folder(path) {
                Ok(answer) => rpc::result(id, answer),
                Err(e) => rpc::error(id, rpc::INVALID_PARAMS, &e),
            },
            None => rpc::error(id, rpc::INVALID_PARAMS, "'path' (absolute folder)"),
        },
        "sandro.journal" => {
            let limit = match params.get("limit") {
                None => Some(200),
                Some(v) => v.as_u64().filter(|n| (1..=JOURNAL_MAX).contains(n)),
            };
            match limit.and_then(|n| usize::try_from(n).ok()) {
                Some(n) => rpc::result(id, gate.recent(n)),
                None => rpc::error(
                    id,
                    rpc::INVALID_PARAMS,
                    &format!("'limit' must be from 1 to {JOURNAL_MAX}"),
                ),
            }
        }
        "sandro.undo" => match is_id(params.get("action_id").and_then(Value::as_str)) {
            // A clean session: the person asked, not a model that read something.
            Some(a) => rpc::result(id, gate.undo(a, &mut Session::default()).to_json()),
            None => rpc::error(id, rpc::INVALID_PARAMS, "'action_id' must be an action id"),
        },
        _ => rpc::error(
            id,
            rpc::METHOD_NOT_FOUND,
            &format!("unknown method {method}"),
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn accounts() -> Vec<Account> {
        passwd::parse(
            "root:x:0:0::/root:/bin/sh\nsandro:x:990:990::/var/lib/sandro:/sbin/nologin\n\
             gloxi-a:x:991:991::/var/lib/gloxi:/sbin/nologin\ngloxi-b:x:992:992::/var/lib/gloxi:/sbin/nologin\n\
             anna:x:1000:1000::/home/anna:/bin/sh\nbohdan:x:1001:1001::/home/bohdan:/bin/sh\n",
        )
    }

    fn parse(text: &str) -> Result<SystemConfig, String> {
        parse_system(text, Path::new("system.toml"), &accounts())
    }

    #[test]
    fn people_and_roles() {
        let s = parse(
            "[[person]]\nuser = \"anna\"\ngloxi = \"gloxi-a\"\n[[person]]\nuser = \"1001\"\ngloxi = \"gloxi-b\"\n",
        )
        .expect("valid");
        assert_eq!(s.people.len(), 2);
        let name = |r: Option<Role<'_>>| match r {
            Some(Role::Gloxi(p)) => format!("gloxi of {}", p.account.name),
            Some(Role::Agent(p)) => format!("agent of {}", p.account.name),
            None => "nobody".into(),
        };
        assert_eq!(name(s.role(991)), "gloxi of anna");
        assert_eq!(name(s.role(1000)), "agent of anna");
        assert_eq!(name(s.role(992)), "gloxi of bohdan");
        assert_eq!(name(s.role(1001)), "agent of bohdan");
        assert_eq!(name(s.role(990)), "nobody");
        assert_eq!(name(s.role(0)), "nobody");
        assert_eq!(parse("").expect("empty"), SystemConfig::default());
    }

    #[test]
    fn bad_system_configs() {
        for text in [
            "what = 1",
            "person = 1",
            "[[person]]\nuser = \"anna\"",
            "[[person]]\nuser = \"anna\"\ngloxi = \"nobody\"",
            "[[person]]\nuser = \"root\"\ngloxi = \"gloxi-a\"",
            "[[person]]\nuser = \"anna\"\ngloxi = \"anna\"",
            "[[person]]\nuser = \"anna\"\ngloxi = \"gloxi-a\"\nextra = 1",
            "[[person]]\nuser = \"anna\"\ngloxi = \"gloxi-a\"\n[[person]]\nuser = \"bohdan\"\ngloxi = \"gloxi-a\"",
            "[[person]]\nuser = \"anna\"\ngloxi = \"gloxi-a\"\n[[person]]\nuser = \"gloxi-a\"\ngloxi = \"gloxi-b\"",
        ] {
            assert!(parse(text).is_err(), "{text}");
        }
    }

    use crate::gate::Answer;
    use sandro_core::risk::Level;
    use std::io::BufRead;

    fn question(choices: Vec<Answer>) -> Question {
        Question {
            summary: "Read a file".into(),
            reason: "you asked".into(),
            tool: "org.vilna.mcp.files".into(),
            operation: "read".into(),
            resources: vec!["file:///home/anna/Documents/a".into()],
            level: Level::R1,
            undoable: true,
            raises: Vec::new(),
            taint_sources: Vec::new(),
            choices,
            content: None,
            agent: None,
            own_undo: false,
        }
    }

    /// A session agent on the other end of a socket pair, registered for uid 1000.
    struct FakeAgent {
        reader: std::io::BufReader<UnixStream>,
        writer: UnixStream,
    }

    impl FakeAgent {
        fn start(agents: &Arc<Agents>) -> FakeAgent {
            let (ours, theirs) = UnixStream::pair().expect("pair");
            let a = Arc::clone(agents);
            thread::spawn(move || {
                agent_loop(theirs, 1000, &a, false, &|id, _, _| {
                    rpc::result(id, json!({"person": true}))
                })
            });
            let mut fake = FakeAgent {
                reader: std::io::BufReader::new(ours.try_clone().expect("clone")),
                writer: ours,
            };
            fake.send(&json!({"jsonrpc": "2.0", "id": 1, "method": "sandro.agent.register"}));
            assert_eq!(fake.read()["error"]["code"], rpc::HELLO_REQUIRED);
            fake.send(&json!({"jsonrpc": "2.0", "id": 2, "method": "sandro.hello", "params": {"protocol": sandro_core::PROTOCOL_VERSION}}));
            assert_eq!(fake.read()["result"]["role"], "agent");
            // An agent cannot ask for actions.
            fake.send(&json!({"jsonrpc": "2.0", "id": 3, "method": "sandro.request_action", "params": {}}));
            assert_eq!(fake.read()["error"]["code"], rpc::METHOD_NOT_FOUND);
            fake.send(&json!({"jsonrpc": "2.0", "id": 4, "method": "sandro.agent.register"}));
            assert_eq!(fake.read()["result"]["registered"], true);
            fake
        }

        fn send(&mut self, msg: &Value) {
            self.writer.write_all(&crate::encode(msg)).expect("send");
        }

        fn read(&mut self) -> Value {
            let mut line = String::new();
            self.reader.read_line(&mut line).expect("read");
            serde_json::from_str(&line).expect("json")
        }

        /// Wait for a question and give this answer.
        fn answer(mut self, answer: &'static str) -> thread::JoinHandle<Value> {
            thread::spawn(move || {
                let q = self.read();
                let id = q["id"].clone();
                self.send(&json!({"jsonrpc": "2.0", "id": id, "result": {"answer": answer}}));
                let _keep = self.writer.try_clone();
                q
            })
        }
    }

    /// A program that started a "bridge": `admit` reads who it is from /proc.
    struct Bridge(std::process::Child);

    impl Drop for Bridge {
        fn drop(&mut self) {
            let _ = self.0.kill();
            let _ = self.0.wait();
        }
    }

    fn agent_system(name: &str) -> (Arc<System>, Person, Bridge) {
        let state =
            std::env::temp_dir().join(format!("sandrod-admit-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&state);
        let person = Person {
            account: crate::passwd::Account {
                name: "anna".into(),
                uid: 1000,
                home: state.join("home"),
            },
            gloxi_uid: 991,
        };
        let config = SystemConfig {
            people: vec![person.clone()],
        };
        let tools: Box<ToolsFor> = Box::new(|_, _| Box::new(crate::gate::NoTools));
        let system = System::new(config, state.join("system.toml"), state, tools);
        let child = std::process::Command::new("sleep")
            .arg("60")
            .spawn()
            .expect("sleep");
        (Arc::new(system), person, Bridge(child))
    }

    #[test]
    fn allow_once_is_not_remembered_and_always_allow_is() {
        use crate::agents::{AgentStore, State, admit};
        let (system, person, bridge) = agent_system("once");
        let pid = i32::try_from(bridge.0.id()).expect("pid");
        let store = AgentStore::new(&system.state_root.join("1000"));
        store
            .save(&State {
                enabled: true,
                agents: Vec::new(),
            })
            .expect("save");
        let mut fake = FakeAgent::start(&system.agents);
        let (tx, asked) = channel();
        let answers = thread::spawn(move || {
            for answer in ["once", "always"] {
                let q = fake.read();
                tx.send(q["params"].clone()).expect("seen");
                let id = q["id"].clone();
                fake.send(&json!({"jsonrpc": "2.0", "id": id, "result": {"answer": answer}}));
            }
            fake
        });

        let (gate, first) = admit(&system, &person, &store, pid, &|| false).expect("once");
        assert!(!first.remember);
        let q = asked.recv().expect("asked");
        assert_eq!(q["choices"], json!(["once", "always"]));
        // What that connection was allowed does not come back with the next one.
        gate.allow_for_tests("org.vilna.mcp.files", "list");
        assert_ne!(gate.permissions()["permissions"], json!([]));

        let (gate, second) = admit(&system, &person, &store, pid, &|| false).expect("asked again");
        assert!(second.remember);
        assert_eq!(gate.permissions()["permissions"], json!([]));
        assert_eq!(store.load().agents.len(), 1);
        let _fake = answers.join().expect("answers");

        // Remembered: no question (nobody would answer one here).
        let (_, third) = admit(&system, &person, &store, pid, &|| false).expect("remembered");
        assert_eq!(third.id, first.id);
        assert_eq!(asked.iter().count(), 1);
    }

    #[test]
    fn the_person_is_told_once_that_access_is_off() {
        use crate::agents::{AgentStore, admit};
        let (system, person, bridge) = agent_system("off");
        let pid = i32::try_from(bridge.0.id()).expect("pid");
        let store = AgentStore::new(&system.state_root.join("1000"));
        let mut fake = FakeAgent::start(&system.agents);
        for _ in 0..2 {
            let refused = admit(&system, &person, &store, pid, &|| false)
                .err()
                .expect("off");
            assert_eq!(refused.0, crate::agents::ACCESS_OFF);
        }
        let note = fake.read();
        assert_eq!(note["method"], "sandro.agent.notice", "{note}");
        assert!(note.get("id").is_none());
        // Only one: the next thing on the line is another program's.
        system.agents.notice_access_off(1000, Some("other"));
        assert_eq!(fake.read()["params"]["program"], "other");
    }

    #[test]
    fn an_unrecognised_program_leaves_one_notification_and_advice() {
        use crate::agents::{AgentStore, admit};
        let (system, person, bridge) = agent_system("nameless");
        drop(bridge);
        // The bridge's parent is a shell started by a bare name, as
        // `python3 script.py` would be.
        let mut shell = std::process::Command::new("/bin/sh");
        std::os::unix::process::CommandExt::arg0(&mut shell, "sh");
        let mut shell = shell
            .args(["-c", "sleep 60 & echo $!; wait"])
            .stdout(std::process::Stdio::piped())
            .spawn()
            .expect("sh");
        let mut line = String::new();
        std::io::BufRead::read_line(
            &mut std::io::BufReader::new(shell.stdout.take().expect("stdout")),
            &mut line,
        )
        .expect("pid");
        let child: i32 = line.trim().parse().expect("pid");
        let store = AgentStore::new(&system.state_root.join("1000"));
        let mut state = store.load();
        state.enabled = true;
        store.save(&state).expect("save");
        let mut fake = FakeAgent::start(&system.agents);
        for _ in 0..2 {
            let refused = admit(&system, &person, &store, child, &|| false)
                .err()
                .expect("nameless");
            assert!(refused.1.contains("full path"), "{}", refused.1);
        }
        let note = fake.read();
        assert_eq!(note["params"]["kind"], "agent_unidentified", "{note}");
        // Only one: the next thing on the line is another notice.
        system.agents.notice_access_off(1000, Some("other"));
        assert_eq!(fake.read()["params"]["program"], "other");
        let _ = std::process::Command::new("kill")
            .arg(child.to_string())
            .status();
        let _ = shell.wait();
    }

    #[test]
    fn the_pairing_window_closes_when_the_program_leaves() {
        use crate::agents::{AgentStore, admit};
        let (system, person, bridge) = agent_system("left");
        let pid = i32::try_from(bridge.0.id()).expect("pid");
        let store = AgentStore::new(&system.state_root.join("1000"));
        let mut state = store.load();
        state.enabled = true;
        store.save(&state).expect("save");
        let mut fake = FakeAgent::start(&system.agents);
        let start = std::time::Instant::now();
        assert!(admit(&system, &person, &store, pid, &|| true).is_err());
        assert!(
            start.elapsed() < Duration::from_secs(60),
            "waited for an answer"
        );
        assert_eq!(fake.read()["method"], "sandro.agent.ask");
        assert_eq!(fake.read()["method"], "sandro.agent.cancel");
        // Nobody to blame on the person: no "you did not answer" notice.
        system.agents.notice_access_off(1000, Some("next"));
        assert_eq!(fake.read()["params"]["kind"], "agent_access_off");
        assert!(store.load().agents.is_empty());
    }

    #[test]
    fn an_unanswered_pairing_leaves_a_notification() {
        use crate::agents::{AgentStore, admit};
        let (system, person, bridge) = agent_system("late");
        let pid = i32::try_from(bridge.0.id()).expect("pid");
        let store = AgentStore::new(&system.state_root.join("1000"));
        let mut state = store.load();
        state.enabled = true;
        store.save(&state).expect("save");
        let mut fake = FakeAgent::start(&system.agents);
        system.agents.pair_timeout_ms.store(100, Ordering::Relaxed);
        let refused = admit(&system, &person, &store, pid, &|| false)
            .err()
            .expect("late");
        assert!(refused.1.contains("in time"), "{}", refused.1);
        assert_eq!(fake.read()["method"], "sandro.agent.ask");
        assert_eq!(fake.read()["method"], "sandro.agent.cancel");
        let note = fake.read();
        assert_eq!(note["params"]["kind"], "agent_pairing_unanswered", "{note}");
        assert!(store.load().agents.is_empty());
    }

    #[test]
    fn only_the_session_agent_unit_may_register() {
        let user = "0::/user.slice/user-1000.slice/user@1000.service/app.slice/";
        assert!(cgroup_is_agent_unit(&format!(
            "{user}sandro-agent.service\n"
        )));
        // Not the unit: a terminal, a look-alike name, a system service.
        assert!(!cgroup_is_agent_unit(&format!(
            "{user}app-gnome-kitty-42.scope\n"
        )));
        assert!(!cgroup_is_agent_unit(&format!(
            "{user}not-sandro-agent.service\n"
        )));
        assert!(!cgroup_is_agent_unit(
            "0::/system.slice/sandro-agent.service\n"
        ));
        assert!(!cgroup_is_agent_unit(""));
    }

    #[test]
    fn the_unit_must_run_the_packaged_agent() {
        let ok = |s: &str| cmdline_is_agent(s.replace(' ', "\0").as_bytes());
        assert!(ok("/usr/bin/sandro-agent"));
        assert!(ok("/usr/bin/python3.13 -I /usr/bin/sandro-agent"));
        assert!(ok("/usr/bin/python3 -I -u /usr/bin/sandro-agent"));
        // Not isolated.
        assert!(!ok("/usr/bin/python3 /usr/bin/sandro-agent"));
        assert!(!ok("/usr/bin/python3 -u /usr/bin/sandro-agent"));
        // Other programs.
        assert!(!ok("/home/x/evil"));
        assert!(!ok("/usr/bin/python3 /home/x/evil.py"));
        assert!(!ok("/usr/bin/python3 -c print(1) /usr/bin/sandro-agent"));
        assert!(!ok("/usr/bin/python3 -m http.server /usr/bin/sandro-agent"));
        assert!(!ok("/bin/sh -c /usr/bin/sandro-agent"));
        assert!(!ok("/usr/bin/sandro-agent --extra"));
        assert!(!cmdline_is_agent(b""));
    }

    #[test]
    fn the_label_decides_where_the_policy_knows_the_agent_type() {
        let ctx = |t: &str| format!("unconfined_u:unconfined_r:{t}:s0\n");
        // Policy asks for the label: only the agent type passes.
        assert!(label_is_agent(true, Some(&ctx("sandro_agent_t"))));
        assert!(label_is_agent(true, Some("u:r:sandro_agent_t:s0\0")));
        assert!(!label_is_agent(true, Some(&ctx("unconfined_t"))));
        assert!(!label_is_agent(true, Some(&ctx("sandro_agent_t_evil"))));
        assert!(!label_is_agent(true, Some("sandro_agent_t")));
        assert!(!label_is_agent(true, Some("")));
        // A label that cannot be read is not the agent.
        assert!(!label_is_agent(true, None));
        // No SELinux or no module: the other two checks decide alone.
        assert!(label_is_agent(false, None));
        assert!(label_is_agent(false, Some(&ctx("unconfined_t"))));
    }

    #[test]
    fn a_program_outside_the_unit_cannot_become_the_agent() {
        let agents = Arc::new(Agents::default());
        let (ours, theirs) = UnixStream::pair().expect("pair");
        let a = Arc::clone(&agents);
        thread::spawn(move || {
            agent_loop(theirs, 1000, &a, true, &|id, _, _| {
                rpc::result(id, json!({}))
            })
        });
        let mut fake = FakeAgent {
            reader: std::io::BufReader::new(ours.try_clone().expect("clone")),
            writer: ours,
        };
        fake.send(&json!({"jsonrpc": "2.0", "id": 1, "method": "sandro.hello", "params": {"protocol": sandro_core::PROTOCOL_VERSION}}));
        assert_eq!(fake.read()["result"]["role"], "agent");
        fake.send(&json!({"jsonrpc": "2.0", "id": 2, "method": "sandro.agent.register"}));
        let r = fake.read();
        assert!(r["result"].is_null(), "registered: {r}");
        assert!(agents.pid(1000).is_none(), "the link was made");
    }

    #[test]
    fn the_person_s_own_methods() {
        let (g, docs) = crate::gate::tests::gate("person-rpc", Answer::Session);
        let mut s = Session::default();
        let o = g.handle(
            &crate::gate::tests::files("write", &docs.join("a.txt")),
            &mut s,
        );
        assert!(o.allowed);
        let id = json!(1);
        let call = |m: &str, p: Value| person_method(&g, &id, m, &p);
        let list = call("sandro.permissions", Value::Null);
        let gid = list["result"]["permissions"][0]["grant_id"].clone();
        assert_eq!(
            call("sandro.journal", json!({"limit": 0}))["error"]["code"],
            rpc::INVALID_PARAMS
        );
        assert_eq!(
            call("sandro.journal", json!({"limit": 5000}))["error"]["code"],
            rpc::INVALID_PARAMS
        );
        let recent = call("sandro.journal", json!({"limit": 2}));
        assert_eq!(
            recent["result"]["records"].as_array().map(Vec::len),
            Some(2)
        );
        assert_eq!(
            call("sandro.revoke", json!({"grant_id": "../x"}))["error"]["code"],
            rpc::INVALID_PARAMS
        );
        assert_eq!(
            call("sandro.revoke", json!({"grant_id": gid}))["result"]["revoked"],
            true
        );
        assert_eq!(
            call("sandro.undo", json!({"action_id": ""}))["error"]["code"],
            rpc::INVALID_PARAMS
        );
        let undone = call("sandro.undo", json!({"action_id": o.action_id}));
        assert_eq!(undone["result"]["code"], "allowed", "{undone}");

        g.folders.add(&docs).expect("kept");
        let path = docs.display().to_string();
        assert_eq!(
            call("sandro.folders", Value::Null)["result"]["folders"],
            json!([path])
        );
        assert_eq!(
            call("sandro.release_folder", json!({"path": path}))["result"]["forgotten"],
            true
        );
        assert!(g.folders.folders().is_empty());
    }

    #[test]
    fn the_agent_connection_passes_the_person_s_methods_on() {
        let agents = Arc::new(Agents::default());
        let mut fake = FakeAgent::start(&agents);
        fake.send(&json!({"jsonrpc": "2.0", "id": 9, "method": "sandro.permissions"}));
        assert_eq!(fake.read()["result"]["person"], true);
    }

    #[test]
    fn asks_the_person_through_their_agent() {
        let agents = Arc::new(Agents::default());
        let all = || vec![Answer::Once, Answer::Session, Answer::Always];
        // No agent yet: a "no" nobody saw.
        assert_eq!(agents.ask(1000, &question(all()), 1.0), Answer::Failed);

        let seen = FakeAgent::start(&agents).answer("session");
        assert_eq!(agents.ask(1000, &question(all()), 5.0), Answer::Session);
        let q = seen.join().expect("agent");
        assert_eq!(q["method"], "sandro.agent.ask");
        assert_eq!(q["params"]["summary"], "Read a file");
        // Another person has no agent: their questions are not shown here.
        assert_eq!(agents.ask(1001, &question(all()), 1.0), Answer::Failed);

        // Not offered: a "no".
        let seen = FakeAgent::start(&agents).answer("always");
        assert_eq!(
            agents.ask(1000, &question(vec![Answer::Once]), 5.0),
            Answer::Deny
        );
        seen.join().expect("agent");
        let seen = FakeAgent::start(&agents).answer("yes");
        assert_eq!(agents.ask(1000, &question(all()), 5.0), Answer::Failed);
        seen.join().expect("agent");
        let seen = FakeAgent::start(&agents).answer("deny");
        assert_eq!(agents.ask(1000, &question(all()), 5.0), Answer::Deny);
        seen.join().expect("agent");
    }

    #[test]
    fn a_locked_screen_does_not_use_up_the_time_to_answer() {
        // Build15.6: the screen locked while Sandro asked, and two minutes
        // later the action was refused though nobody had said no.
        let agents = Arc::new(Agents {
            away_cap: 3.0,
            pair_timeout_ms: AtomicU64::new(PAIR_TIMEOUT_MS),
            ..Agents::default()
        });
        let mut fake = FakeAgent::start(&agents);
        fake.send(
            &json!({"jsonrpc": "2.0", "method": "sandro.agent.away", "params": {"away": true}}),
        );
        let waiting = {
            let a = Arc::clone(&agents);
            thread::spawn(move || a.ask(1000, &question(vec![Answer::Once]), 0.5))
        };
        let ask = fake.read();
        // Well past the 0.5 s to answer, but the screen is locked.
        thread::sleep(Duration::from_millis(1500));
        fake.send(
            &json!({"jsonrpc": "2.0", "method": "sandro.agent.away", "params": {"away": false}}),
        );
        fake.send(&json!({"jsonrpc": "2.0", "id": ask["id"], "result": {"answer": "once"}}));
        assert_eq!(waiting.join().expect("ask"), Answer::Once);

        // Locked all along: the question still ends, after the cap.
        fake.send(
            &json!({"jsonrpc": "2.0", "method": "sandro.agent.away", "params": {"away": true}}),
        );
        thread::sleep(Duration::from_millis(100));
        let start = std::time::Instant::now();
        assert_eq!(
            agents.ask(1000, &question(vec![Answer::Once]), 0.5),
            Answer::TimedOut
        );
        let took = start.elapsed();
        assert!(took >= Duration::from_millis(2900), "{took:?}");
        assert!(took < Duration::from_secs(6), "{took:?}");
    }

    #[test]
    fn silence_is_a_timeout_and_disconnects_are_no() {
        let agents = Arc::new(Agents::default());
        let mut fake = FakeAgent::start(&agents);
        let start = std::time::Instant::now();
        assert_eq!(
            agents.ask(1000, &question(vec![Answer::Once]), 0.5),
            Answer::TimedOut
        );
        assert!(start.elapsed() < Duration::from_secs(3));
        let ask = fake.read();
        let cancel = fake.read();
        assert_eq!(cancel["method"], "sandro.agent.cancel");
        assert_eq!(cancel["params"]["id"], ask["id"]);
        // A late answer changes nothing.
        fake.send(&json!({"jsonrpc": "2.0", "id": ask["id"], "result": {"answer": "once"}}));

        // The agent goes away while a question waits.
        let waiting = {
            let a = Arc::clone(&agents);
            thread::spawn(move || a.ask(1000, &question(vec![Answer::Once]), 10.0))
        };
        let _ = fake.read();
        drop(fake);
        assert_eq!(waiting.join().expect("ask"), Answer::Failed);
        let start = std::time::Instant::now();
        while agents.links.lock().is_ok_and(|l| l.contains_key(&1000)) {
            assert!(
                start.elapsed() < Duration::from_secs(3),
                "agent still registered"
            );
            thread::sleep(Duration::from_millis(20));
        }
    }
}
