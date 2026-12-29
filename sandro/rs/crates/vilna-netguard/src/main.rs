// SPDX-License-Identifier: GPL-3.0-or-later
//! `vilna-netguard`: the VPN kill switch of Vilna OS (ADR 0027, section 3).
//!
//! It runs as root. `vilna-netguard watch` is the service
//! (`vilna-netguard.service`): it keeps the nftables table in step with the
//! person's decision and with the tunnels that are up. The other commands
//! change the decision; only Sandro calls them, after the person confirmed
//! (ADR 0027, section 4), through its root tool unit.
#![deny(
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::panic,
    clippy::unimplemented,
    clippy::todo,
    clippy::unreachable
)]

use std::collections::BTreeSet;
use std::fs;
use std::io::{Read, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode, Stdio};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use vilna_netguard::dns::{OVERRIDE_FILE, Resolver};
use vilna_netguard::endpoints::parse_wg_endpoints;
use vilna_netguard::portal_dns::{self, Connectivity};
use vilna_netguard::ruleset::{self, PROVIDER_SERVICES, TABLE};
use vilna_netguard::state::{Lan, State};
use vilna_netguard::tunnels;

const USAGE: &str = "usage: vilna-netguard [--state PATH] [--nft PATH] [--wg PATH] [--cgroup-root DIR] [--resolved-dir DIR] [--systemctl PATH] [--ip PATH] [--resolvectl PATH] [--nmcli PATH] [--mullvad PATH] [--portal-dns FILE] COMMAND\n\
commands:\n  status\n  apply\n  watch [SECONDS]\n  on | off\n  allow-lan CIDR | forget-lan CIDR\n  portal SECONDS\n  dns quad9|mullvad|network\n  provider mullvad\n  tunnels\n  connect NAME | disconnect NAME";

const COMMAND_TIMEOUT: Duration = Duration::from_secs(10);
const MAX_OUTPUT: u64 = 1024 * 1024;
const MAX_STATE: u64 = 64 * 1024;

struct Paths {
    state: PathBuf,
    nft: PathBuf,
    wg: PathBuf,
    cgroup_root: PathBuf,
    resolved_dir: PathBuf,
    systemctl: PathBuf,
    ip: PathBuf,
    resolvectl: PathBuf,
    nmcli: PathBuf,
    mullvad: PathBuf,
    /// The links whose DNS a portal window opened (see `portal_dns`).
    portal_dns: PathBuf,
}

fn main() -> ExitCode {
    let mut args: Vec<String> = std::env::args().skip(1).collect();
    let mut paths = Paths {
        state: PathBuf::from("/var/lib/vilna-netguard/state.json"),
        nft: PathBuf::from("/usr/sbin/nft"),
        wg: PathBuf::from("/usr/bin/wg"),
        cgroup_root: PathBuf::from("/sys/fs/cgroup"),
        resolved_dir: PathBuf::from("/etc/systemd/resolved.conf.d"),
        systemctl: PathBuf::from("/usr/bin/systemctl"),
        ip: PathBuf::from("/usr/sbin/ip"),
        resolvectl: PathBuf::from("/usr/bin/resolvectl"),
        nmcli: PathBuf::from("/usr/bin/nmcli"),
        mullvad: PathBuf::from("/usr/bin/mullvad"),
        portal_dns: PathBuf::from("/var/lib/vilna-netguard/portal-dns"),
    };
    while args.first().is_some_and(|a| a.starts_with("--")) {
        let flag = args.remove(0);
        let Some(value) = (!args.is_empty()).then(|| PathBuf::from(args.remove(0))) else {
            eprintln!("{flag} needs a value\n{USAGE}");
            return ExitCode::from(2);
        };
        match flag.as_str() {
            "--state" => paths.state = value,
            "--nft" => paths.nft = value,
            "--wg" => paths.wg = value,
            "--cgroup-root" => paths.cgroup_root = value,
            "--resolved-dir" => paths.resolved_dir = value,
            "--systemctl" => paths.systemctl = value,
            "--ip" => paths.ip = value,
            "--resolvectl" => paths.resolvectl = value,
            "--nmcli" => paths.nmcli = value,
            "--mullvad" => paths.mullvad = value,
            "--portal-dns" => paths.portal_dns = value,
            _ => {
                eprintln!("unknown option {flag}\n{USAGE}");
                return ExitCode::from(2);
            }
        }
    }
    let words: Vec<&str> = args.iter().map(String::as_str).collect();
    match run(&paths, &words) {
        Ok(out) => {
            if !out.is_empty() {
                println!("{out}");
            }
            ExitCode::SUCCESS
        }
        Err(e) => {
            eprintln!("vilna-netguard: {e}");
            ExitCode::FAILURE
        }
    }
}

fn run(paths: &Paths, words: &[&str]) -> Result<String, String> {
    let now = now();
    match words {
        ["status"] => {
            let state = load(&paths.state);
            let mut v = state.to_json();
            v["portal_open"] = state.portal_open(now).into();
            v["applied"] = table_present(paths).into();
            v["dns"] = current_resolver(paths).name().into();
            v["portal_dns"] = relaxed_links(paths).into_keys().collect::<Vec<_>>().into();
            // How many WireGuard servers the tunnels talk to now: 0 means no VPN is up,
            // and turning the kill switch on would leave no way out.
            v["tunnels"] = run_command(
                Command::new(&paths.wg).args(["show", "all", "endpoints"]),
                None,
            )
            .map(|out| parse_wg_endpoints(&out).len())
            .unwrap_or(0)
            .into();
            Ok(v.to_string())
        }
        ["apply"] => apply(paths, &load(&paths.state), now).map(|_| String::new()),
        ["watch"] => watch(paths, Duration::from_secs(2)),
        ["watch", seconds] => {
            let s: u64 = seconds
                .parse()
                .ok()
                .filter(|s| (1..=60).contains(s))
                .ok_or("watch takes 1 to 60 seconds")?;
            watch(paths, Duration::from_secs(s))
        }
        ["on"] => change(paths, now, |s| {
            s.enabled = true;
            s.portal_until = 0;
            Ok(())
        }),
        ["off"] => change(paths, now, |s| {
            s.enabled = false;
            Ok(())
        }),
        ["allow-lan", cidr] => {
            let lan = Lan::parse(cidr)?;
            change(paths, now, |s| s.allow_lan(lan))
        }
        ["forget-lan", cidr] => {
            let lan = Lan::parse(cidr)?;
            change(paths, now, |s| {
                s.forget_lan(lan);
                Ok(())
            })
        }
        ["portal", seconds] => {
            let seconds: u64 = seconds.parse().map_err(|_| "portal takes seconds")?;
            change(paths, now, |s| s.open_portal(now, seconds))
        }
        ["dns", name] => {
            let resolver = Resolver::parse(name)?;
            set_resolver(paths, resolver)?;
            Ok(serde_json::json!({ "dns": resolver.name() }).to_string())
        }
        ["provider", "mullvad"] => {
            // The person chose Mullvad (ADR 0027, section 2): its service,
            // off until now, starts and comes back after a reboot. Proton
            // needs nothing here: its app runs in the person's session.
            run_command(
                Command::new(&paths.systemctl).args(["enable", "--now", "mullvad-daemon.service"]),
                None,
            )?;
            Ok(serde_json::json!({ "provider": "mullvad", "service": "started" }).to_string())
        }
        ["tunnels"] => Ok(tunnel_list(paths).to_string()),
        ["connect", name] => connect(paths, name),
        ["disconnect", name] => disconnect(paths, name),
        _ => Err(USAGE.to_owned()),
    }
}

/// The VPNs this computer can bring up: NetworkManager's WireGuard and VPN
/// profiles, and the Mullvad app if it is installed. Never keys or accounts.
fn tunnel_list(paths: &Paths) -> serde_json::Value {
    let profiles = run_command(
        Command::new(&paths.nmcli).args(["-t", "-f", "NAME,TYPE", "connection", "show"]),
        None,
    )
    .map(|out| tunnels::parse_profiles(&out))
    .unwrap_or_default();
    let active = run_command(
        Command::new(&paths.nmcli).args(["-t", "-f", "NAME", "connection", "show", "--active"]),
        None,
    )
    .map(|out| tunnels::parse_active(&out))
    .unwrap_or_default();
    let mut list: Vec<serde_json::Value> = profiles
        .iter()
        .map(|n| serde_json::json!({ "name": n, "kind": "networkmanager", "active": active.contains(n) }))
        .collect();
    if paths.mullvad.exists() {
        let state = mullvad_state(paths);
        list.push(serde_json::json!({
            "name": tunnels::MULLVAD,
            "kind": "mullvad",
            "active": state == "connected",
            "state": state,
        }));
    }
    serde_json::json!({ "tunnels": list, "killswitch": load(&paths.state).enabled })
}

fn mullvad_state(paths: &Paths) -> &'static str {
    run_command(Command::new(&paths.mullvad).arg("status"), None)
        .map(|out| tunnels::mullvad_state(&out))
        .unwrap_or("unknown")
}

/// A name that is in the list, nothing else: a request cannot make this run
/// `nmcli` on a connection that is not a VPN.
fn known_profile(paths: &Paths, name: &str) -> Result<(), String> {
    let out = run_command(
        Command::new(&paths.nmcli).args(["-t", "-f", "NAME,TYPE", "connection", "show"]),
        None,
    )?;
    if tunnels::parse_profiles(&out).iter().any(|n| n == name) {
        Ok(())
    } else {
        Err(format!("no VPN profile named {name} in NetworkManager"))
    }
}

fn connect(paths: &Paths, name: &str) -> Result<String, String> {
    if name == tunnels::MULLVAD {
        // Mullvad's own service is let through the kill switch, so this works with it on.
        run_command(Command::new(&paths.mullvad).arg("connect"), None)?;
        let v = serde_json::json!({ "tunnel": name, "state": mullvad_state(paths) });
        return Ok(v.to_string());
    }
    if !tunnels::is_profile_name(name) {
        return Err("not a valid VPN name".into());
    }
    known_profile(paths, name)?;
    if load(&paths.state).enabled {
        // A new tunnel cannot reach its server through the kill switch, and the
        // server list comes only from tunnels that are already up.
        return Err(
            "the kill switch is on and blocks a new tunnel: turn it off first, \
                    or connect from the Mullvad app"
                .into(),
        );
    }
    run_command(
        Command::new(&paths.nmcli).args(["--wait", "8", "connection", "up", "id", name]),
        None,
    )?;
    Ok(serde_json::json!({ "tunnel": name, "state": "connected" }).to_string())
}

fn disconnect(paths: &Paths, name: &str) -> Result<String, String> {
    if name == tunnels::MULLVAD {
        run_command(Command::new(&paths.mullvad).arg("disconnect"), None)?;
        let v = serde_json::json!({ "tunnel": name, "state": mullvad_state(paths) });
        return Ok(v.to_string());
    }
    if !tunnels::is_profile_name(name) {
        return Err("not a valid VPN name".into());
    }
    known_profile(paths, name)?;
    run_command(
        Command::new(&paths.nmcli).args(["--wait", "8", "connection", "down", "id", name]),
        None,
    )?;
    let ks = load(&paths.state).enabled;
    Ok(
        serde_json::json!({ "tunnel": name, "state": "disconnected", "killswitch": ks })
            .to_string(),
    )
}

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn load(path: &Path) -> State {
    let mut text = String::new();
    match fs::File::open(path) {
        Ok(f) => {
            if f.take(MAX_STATE).read_to_string(&mut text).is_err() {
                return State::default();
            }
            State::from_json(&text)
        }
        Err(_) => State::default(),
    }
}

/// Write next to its place and rename it there: a crash leaves either the
/// old file or the new one.
fn write_atomic(path: &Path, text: &str, mode: u32) -> Result<(), String> {
    let folder = path.parent().ok_or("the path has no folder")?;
    fs::create_dir_all(folder).map_err(|e| format!("{}: {e}", folder.display()))?;
    let mut tmp = path.as_os_str().to_owned();
    tmp.push(".new");
    let tmp = PathBuf::from(tmp);
    let mut f = fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(mode)
        .open(&tmp)
        .map_err(|e| format!("{}: {e}", tmp.display()))?;
    f.write_all(text.as_bytes())
        .and_then(|()| f.sync_all())
        .map_err(|e| format!("{}: {e}", tmp.display()))?;
    fs::rename(&tmp, path).map_err(|e| format!("{}: {e}", path.display()))
}

fn save(path: &Path, state: &State) -> Result<(), String> {
    write_atomic(path, &state.to_json().to_string(), 0o600)
}

fn change(
    paths: &Paths,
    now: u64,
    edit: impl FnOnce(&mut State) -> Result<(), String>,
) -> Result<String, String> {
    let mut state = load(&paths.state);
    edit(&mut state)?;
    save(&paths.state, &state)?;
    apply(paths, &state, now)?;
    Ok(state.to_json().to_string())
}

fn current_resolver(paths: &Paths) -> Resolver {
    let text = fs::File::open(paths.resolved_dir.join(OVERRIDE_FILE))
        .ok()
        .and_then(|f| {
            let mut t = String::new();
            f.take(MAX_STATE).read_to_string(&mut t).ok().map(|_| t)
        });
    Resolver::from_override(text.as_deref())
}

/// Write or remove the override and let systemd-resolved read it again.
fn set_resolver(paths: &Paths, resolver: Resolver) -> Result<(), String> {
    let before = current_resolver(paths);
    // The system's resolvers now, to take them off the links below.
    let old_global = resolvectl(paths, &["dns"])
        .map(|out| portal_dns::parse_global_servers(&out))
        .unwrap_or_default();
    let path = paths.resolved_dir.join(OVERRIDE_FILE);
    match resolver.override_file() {
        Some(text) => write_atomic(&path, &text, 0o644)?,
        None => match fs::remove_file(&path) {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(format!("{}: {e}", path.display())),
        },
    }
    run_command(
        Command::new(&paths.systemctl).args(["try-reload-or-restart", "systemd-resolved.service"]),
        None,
    )?;
    if resolver == Resolver::Network || before == Resolver::Network {
        switch_links(paths, resolver, &old_global);
    }
    Ok(())
}

/// Links keep their own DNS-over-TLS setting and servers across a reload of
/// resolved, so turning the encrypted DNS off or on again sets them too.
/// Best effort: a link that is missed follows after it reconnects.
fn switch_links(paths: &Paths, resolver: Resolver, old_global: &[String]) {
    let routes = default_routes(paths);
    let routes: Vec<&str> = routes.iter().map(String::as_str).collect();
    let plain = resolver == Resolver::Network;
    for link in portal_dns::default_links(&routes) {
        let mode = if plain { "no" } else { "yes" };
        if let Err(e) = resolvectl(paths, &["dnsovertls", link.as_str(), mode]) {
            eprintln!("vilna-netguard: {e}");
        }
        if !plain {
            continue;
        }
        let have = resolvectl(paths, &["dns", link.as_str()])
            .map(|out| portal_dns::parse_link_servers(&out))
            .unwrap_or_default();
        if let Some(own) = portal_dns::network_servers(&have, old_global) {
            let mut args = vec!["dns".to_owned(), link.clone()];
            args.extend(own);
            if let Err(e) = resolvectl(paths, &args) {
                eprintln!("vilna-netguard: {e}");
            }
        }
    }
}

/// Provider services that are running now: nft refuses a cgroup that does not exist.
fn running_services(cgroup_root: &Path) -> Vec<&'static str> {
    PROVIDER_SERVICES
        .iter()
        .copied()
        .filter(|s| cgroup_root.join("system.slice").join(s).is_dir())
        .collect()
}

fn script(paths: &Paths, state: &State, now: u64) -> String {
    let endpoints = if state.enabled {
        run_command(
            Command::new(&paths.wg).args(["show", "all", "endpoints"]),
            None,
        )
        .map(|out| parse_wg_endpoints(&out))
        .unwrap_or_default()
    } else {
        BTreeSet::new()
    };
    ruleset::render(
        state,
        now,
        &endpoints,
        &running_services(&paths.cgroup_root),
    )
}

fn apply(paths: &Paths, state: &State, now: u64) -> Result<(), String> {
    load_script(paths, &script(paths, state, now))
}

fn load_script(paths: &Paths, script: &str) -> Result<(), String> {
    run_command(Command::new(&paths.nft).args(["-f", "-"]), Some(script)).map(|_| ())
}

fn table_present(paths: &Paths) -> bool {
    let mut parts = TABLE.split(' ');
    let (Some(family), Some(name)) = (parts.next(), parts.next()) else {
        return false;
    };
    run_command(
        Command::new(&paths.nft).args(["list", "table", family, name]),
        None,
    )
    .is_ok()
}

/// The service: apply whenever the script would change (a tunnel came up
/// with a new server, the provider service started, a portal window ended,
/// Sandro changed the decision). A failed apply is retried on the next tick.
fn watch(paths: &Paths, every: Duration) -> Result<String, String> {
    let mut last = String::new();
    let mut portal = Portal::default();
    loop {
        let state = load(&paths.state);
        let now = now();
        let next = script(paths, &state, now);
        if next != last {
            match load_script(paths, &next) {
                Ok(()) => last = next,
                Err(e) => eprintln!("vilna-netguard: {e}"),
            }
        }
        if let Err(e) = portal_tick(paths, &state, now, &mut portal) {
            eprintln!("vilna-netguard: {e}");
        }
        thread::sleep(every);
    }
}

/// What the service remembers between ticks about portal windows.
#[derive(Debug, Default)]
struct Portal {
    auto: portal_dns::AutoPortal,
    /// When NetworkManager was last asked to check the network again.
    checked: Option<u64>,
}

/// How often NetworkManager checks again while a window is open. Left
/// alone it waits minutes (VM, Build15.2: 3.5 minutes after the login), and
/// the DNS of the network stays open and the offer of a VPN waits as long.
const RECHECK_SECONDS: u64 = 15;

/// One look at the captive-portal side of things: the person's window
/// (Sandro), the automatic one (kill switch off, the network asks for a
/// login), and the DNS of the network links that follows from both.
fn portal_tick(paths: &Paths, state: &State, now: u64, portal: &mut Portal) -> Result<(), String> {
    let person = state.portal_open(now);
    // Without encrypted DNS the links already ask the network: nothing to
    // open, and "closing" a link would turn DNS-over-TLS on behind the
    // person's back.
    if current_resolver(paths) == Resolver::Network {
        if paths.portal_dns.exists() {
            // Turned off during a window: the links get their domains back.
            for (link, old) in relaxed_links(paths) {
                if let Some(old) = old {
                    // A link that went away takes its setting with it.
                    match restore_domains(paths, &link, &old) {
                        Err(e) if link_exists(&link) => return Err(e),
                        _ => {}
                    }
                }
            }
            fs::remove_file(&paths.portal_dns)
                .map_err(|e| format!("{}: {e}", paths.portal_dns.display()))?;
        }
        portal.checked = None;
        return Ok(());
    }
    // With the kill switch on and no window, only a leftover needs closing.
    if state.enabled && !person && relaxed_links(paths).is_empty() {
        portal
            .auto
            .step(now, true, Connectivity::Other, &BTreeSet::new());
        portal.checked = None;
        return Ok(());
    }
    let routes = default_routes(paths);
    let routes: Vec<&str> = routes.iter().map(String::as_str).collect();
    let links = portal_dns::default_links(&routes);
    let network = portal_dns::network_of(&routes);
    let connectivity = if state.enabled {
        Connectivity::Other
    } else {
        run_command(
            Command::new(&paths.nmcli).args(["-t", "-f", "CONNECTIVITY", "general"]),
            None,
        )
        .map(|out| Connectivity::parse(&out))
        .unwrap_or(Connectivity::Other)
    };
    let step = portal.auto.step(now, state.enabled, connectivity, &network);
    let want = if person || step.open {
        links
    } else {
        BTreeSet::new()
    };
    let synced = sync_portal_dns(paths, &want);
    let due = portal
        .checked
        .is_none_or(|at| now >= at.saturating_add(RECHECK_SECONDS));
    if step.recheck || (!want.is_empty() && connectivity != Connectivity::Full && due) {
        // NetworkManager checks again with the network's DNS, finds the
        // login page and GNOME opens it; after the login it sees the
        // internet and the window closes.
        portal.checked = Some(now);
        recheck(paths);
    } else if want.is_empty() {
        portal.checked = None;
    }
    synced
}

/// Ask NetworkManager to check the network again, without waiting: the
/// check itself waits for DNS, longer than a tick (`nmcli did not finish in
/// time` in the journal, VM, Build15.2). It is only a nudge, so how it ends
/// does not matter.
fn recheck(paths: &Paths) {
    let nmcli = paths.nmcli.clone();
    thread::spawn(move || {
        let _ = run_command(
            Command::new(nmcli).args(["networking", "connectivity", "check"]),
            None,
        );
    });
}

/// `ip -j route show default` for IPv4 and IPv6.
fn default_routes(paths: &Paths) -> Vec<String> {
    ["-4", "-6"]
        .iter()
        .filter_map(|family| {
            run_command(
                Command::new(&paths.ip).args(["-j", family, "route", "show", "default"]),
                None,
            )
            .ok()
        })
        .collect()
}

fn relaxed_links(paths: &Paths) -> portal_dns::Relaxed {
    fs::File::open(&paths.portal_dns)
        .ok()
        .and_then(|f| {
            let mut t = String::new();
            f.take(MAX_STATE).read_to_string(&mut t).ok().map(|_| t)
        })
        .map(|t| portal_dns::parse_relaxed(&t))
        .unwrap_or_default()
}

/// During a portal window the network links take plain DNS from the
/// network for every name, so the login page can open; after it they are
/// strict again, with their old domains. Only the service does this, every
/// tick: a link that came up during the window is opened too, and a window
/// that ended closes everything, even after a restart (the list is kept in
/// a file).
fn sync_portal_dns(paths: &Paths, want: &BTreeSet<String>) -> Result<(), String> {
    let relaxed = relaxed_links(paths);
    if want.is_empty() && relaxed.is_empty() {
        return Ok(());
    }
    let names: BTreeSet<String> = relaxed.keys().cloned().collect();
    let mut now_relaxed = relaxed.clone();
    let mut failed = None;
    for args in portal_dns::changes(&names, want) {
        let link = &args[1];
        if args[2] == "no" {
            if !now_relaxed.contains_key(link) && now_relaxed.len() >= portal_dns::MAX_LINKS {
                // The file keeps only so many: a link opened past them would
                // never be closed again.
                continue;
            }
            let old = resolvectl(paths, &["domain", link])
                .ok()
                .map(|out| portal_dns::parse_domains(&out));
            if let Err(e) = resolvectl(paths, &args) {
                failed = Some(e);
                continue;
            }
            // Every name goes to this link too, not only to Quad9.
            let mut saved = None;
            if let Some(old) = old {
                let mut every = vec!["domain".to_owned(), link.clone(), "~.".to_owned()];
                every.extend(old.iter().cloned());
                match resolvectl(paths, &every) {
                    Ok(_) => saved = Some(old),
                    Err(e) => failed = Some(e),
                }
            }
            // Only the network's own resolvers: the system's go back when
            // the window closes.
            if let Err(e) = swap_servers(paths, link, portal_dns::network_servers) {
                failed = Some(e);
            }
            now_relaxed.insert(link.clone(), saved);
        } else {
            let closed = resolvectl(paths, &args)
                .map(drop)
                .and_then(|_| match relaxed.get(link) {
                    Some(Some(old)) => restore_domains(paths, link, old),
                    _ => Ok(()),
                });
            // Best effort: the dispatcher adds them again when the check
            // fails, so a link never stays open because of this.
            let closed = closed.inspect(|_| {
                if let Err(e) = swap_servers(paths, link, portal_dns::with_system_servers) {
                    eprintln!("vilna-netguard: {e}");
                }
            });
            match closed {
                Ok(_) => {
                    now_relaxed.remove(link);
                }
                // A link that went away is strict again when it comes back.
                Err(_) if !link_exists(link) => {
                    now_relaxed.remove(link);
                }
                Err(e) => failed = Some(e),
            }
        }
    }
    if now_relaxed != relaxed {
        write_atomic(
            &paths.portal_dns,
            &portal_dns::render_relaxed(&now_relaxed),
            0o600,
        )?;
    }
    failed.map_or(Ok(()), Err)
}

/// Give a link the domains it had before a window.
fn restore_domains(paths: &Paths, link: &str, old: &[String]) -> Result<(), String> {
    let mut back = vec!["domain".to_owned(), link.to_owned()];
    if old.is_empty() {
        back.push(String::new());
    }
    back.extend(old.iter().cloned());
    resolvectl(paths, &back).map(drop)
}

/// Replace a link's DNS servers with what `edit` makes of them and of the
/// system's; nothing when it gives `None`.
fn swap_servers(
    paths: &Paths,
    link: &str,
    edit: fn(&[String], &[String]) -> Option<Vec<String>>,
) -> Result<(), String> {
    let global = portal_dns::parse_global_servers(&resolvectl(paths, &["dns"])?);
    let have = portal_dns::parse_link_servers(&resolvectl(paths, &["dns", link])?);
    if let Some(servers) = edit(&have, &global) {
        let mut args = vec!["dns".to_owned(), link.to_owned()];
        args.extend(servers);
        resolvectl(paths, &args)?;
    }
    Ok(())
}

fn resolvectl<S: AsRef<std::ffi::OsStr>>(paths: &Paths, args: &[S]) -> Result<String, String> {
    run_command(Command::new(&paths.resolvectl).args(args), None)
}

fn link_exists(name: &str) -> bool {
    Path::new("/sys/class/net").join(name).exists()
}

fn run_command(command: &mut Command, input: Option<&str>) -> Result<String, String> {
    let name = command.get_program().to_string_lossy().into_owned();
    command
        .stdin(if input.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    // A program that another thread has just written can be busy for a
    // moment: a child forked meanwhile holds the file open until it execs
    // (ETXTBSY, seen in the tests, whose fake tools are scripts written while
    // other tests run). Try again a few times rather than fail the tick.
    let mut tries = 0;
    let mut child = loop {
        match command.spawn() {
            Ok(child) => break child,
            Err(e) if e.kind() == std::io::ErrorKind::ExecutableFileBusy && tries < 10 => {
                tries += 1;
                thread::sleep(Duration::from_millis(20));
            }
            Err(e) => return Err(format!("{name}: {e}")),
        }
    };
    if let (Some(text), Some(mut stdin)) = (input, child.stdin.take()) {
        stdin
            .write_all(text.as_bytes())
            .map_err(|e| format!("{name}: {e}"))?;
    }
    let reader = |pipe: Option<Box<dyn Read + Send>>| {
        thread::spawn(move || {
            let mut buf = Vec::new();
            if let Some(p) = pipe {
                let _ = p.take(MAX_OUTPUT).read_to_end(&mut buf);
            }
            buf
        })
    };
    let out = reader(child.stdout.take().map(|p| Box::new(p) as _));
    let err = reader(child.stderr.take().map(|p| Box::new(p) as _));
    let start = Instant::now();
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) if start.elapsed() < COMMAND_TIMEOUT => {
                thread::sleep(Duration::from_millis(20));
            }
            Ok(None) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("{name} did not finish in time"));
            }
            Err(e) => return Err(format!("{name}: {e}")),
        }
    };
    let out = out.join().unwrap_or_default();
    let err = err.join().unwrap_or_default();
    if status.success() {
        Ok(String::from_utf8_lossy(&out).into_owned())
    } else {
        Err(format!(
            "{name} failed: {}",
            String::from_utf8_lossy(&err).trim()
        ))
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::expect_used)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    /// Paths whose systemctl is a script that logs its arguments.
    fn paths(name: &str) -> (Paths, PathBuf) {
        let dir = std::env::temp_dir().join(format!("netguard-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let systemctl = dir.join("systemctl");
        fs::write(
            &systemctl,
            format!("#!/bin/sh\necho \"$@\" >> {}/log\n", dir.display()),
        )
        .unwrap();
        fs::set_permissions(&systemctl, fs::Permissions::from_mode(0o755)).unwrap();
        let p = Paths {
            state: dir.join("state.json"),
            nft: dir.join("nft"),
            wg: dir.join("wg"),
            cgroup_root: dir.join("cgroup"),
            resolved_dir: dir.join("resolved"),
            systemctl,
            ip: dir.join("ip"),
            resolvectl: dir.join("resolvectl"),
            nmcli: dir.join("nmcli"),
            mullvad: dir.join("mullvad"),
            portal_dns: dir.join("portal-dns"),
        };
        (p, dir)
    }

    fn script_file(path: &Path, body: &str) {
        fs::write(path, format!("#!/bin/sh\n{body}\n")).unwrap();
        fs::set_permissions(path, fs::Permissions::from_mode(0o755)).unwrap();
    }

    /// A fake resolvectl that logs and says the link has `hotel.test`.
    fn logging_resolvectl(p: &Paths, dir: &Path) {
        script_file(
            &p.resolvectl,
            &format!(
                "echo \"$@\" >> {}/resolvectl.log; if [ \"$1\" = domain ] && [ $# = 2 ]; then echo \"Link 3 ($2): hotel.test\"; fi; if [ \"$1\" = dns ] && [ $# = 1 ]; then echo \"Global: 203.0.113.9#dns.example\"; fi; if [ \"$1\" = dns ] && [ $# = 2 ]; then cat {}/link.dns 2>/dev/null || echo \"Link 3 ($2): 10.0.2.3 203.0.113.9#dns.example\"; fi; if [ \"$1\" = dns ] && [ $# -gt 2 ]; then link=$2; shift 2; echo \"Link 3 ($link): $*\" > {}/link.dns; fi",
                dir.display(),
                dir.display(),
                dir.display()
            ),
        );
    }

    /// The fake ip shows these default routes for IPv4.
    fn routes(p: &Paths, json: &str) {
        script_file(
            &p.ip,
            &format!(r#"case "$2" in -4) echo '{json}';; *) echo '[]';; esac"#),
        );
    }

    const OPENED: &str = "domain wlp2s0\ndnsovertls wlp2s0 no\ndomain wlp2s0 ~. hotel.test\n\
                          dns\ndns wlp2s0\ndns wlp2s0 10.0.2.3\n";
    const CLOSED: &str = "dnsovertls wlp2s0 yes\ndomain wlp2s0 hotel.test\n\
                          dns\ndns wlp2s0\ndns wlp2s0 10.0.2.3 203.0.113.9#dns.example\n";

    /// A Wi-Fi link and a Mullvad tunnel have default routes; resolvectl logs.
    fn network(name: &str) -> (Paths, PathBuf) {
        let (p, dir) = paths(name);
        routes(
            &p,
            r#"[{"dst":"default","gateway":"10.0.2.2","dev":"wlp2s0"},{"dst":"default","dev":"wg0-mullvad"}]"#,
        );
        logging_resolvectl(&p, &dir);
        let d = dir.display();
        script_file(
            &p.nmcli,
            &format!(
                "if [ \"$1\" = -t ]; then cat {d}/connectivity 2>/dev/null || echo full; else echo \"$@\" >> {d}/nmcli.log; fi"
            ),
        );
        (p, dir)
    }

    fn nmcli_log(dir: &Path) -> String {
        fs::read_to_string(dir.join("nmcli.log")).unwrap_or_default()
    }

    fn resolvectl_log(dir: &Path) -> String {
        fs::read_to_string(dir.join("resolvectl.log")).unwrap_or_default()
    }

    fn tick(p: &Paths, state: &State, now: u64, portal: &mut Portal) {
        portal_tick(p, state, now, portal).unwrap();
    }

    /// The nudge to NetworkManager runs on its own thread.
    fn checks_after(dir: &Path, count: usize) -> bool {
        let start = Instant::now();
        while start.elapsed() < Duration::from_secs(5) {
            if nmcli_log(dir)
                .matches("networking connectivity check")
                .count()
                >= count
            {
                return true;
            }
            thread::sleep(Duration::from_millis(20));
        }
        false
    }

    fn connectivity(dir: &Path, word: &str) {
        fs::write(dir.join("connectivity"), word).unwrap();
    }

    #[test]
    fn a_portal_window_opens_the_network_dns_and_closes_it_after() {
        let (p, dir) = network("portal-dns");
        let mut portal = Portal::default();
        let mut state = State {
            enabled: true,
            ..State::default()
        };
        state.open_portal(1000, 300).unwrap();
        tick(&p, &state, 1000, &mut portal);
        assert_eq!(resolvectl_log(&dir), OPENED);
        assert_eq!(
            relaxed_links(&p)["wlp2s0"],
            Some(vec!["hotel.test".to_owned()])
        );
        // Nothing more for the DNS while the window lasts.
        tick(&p, &state, 1100, &mut portal);
        assert_eq!(resolvectl_log(&dir), OPENED);
        // The window ended: strict again, the old domains back, the list
        // empty.
        tick(&p, &state, 1300, &mut portal);
        assert_eq!(resolvectl_log(&dir), format!("{OPENED}{CLOSED}"));
        assert!(relaxed_links(&p).is_empty());
        // NetworkManager was asked to check again during the window.
        assert!(checks_after(&dir, 2));
    }

    #[test]
    fn with_the_kill_switch_off_a_login_page_opens_the_dns_by_itself() {
        let (p, dir) = network("auto");
        let mut portal = Portal::default();
        let state = State::default();
        tick(&p, &state, 1000, &mut portal);
        assert!(resolvectl_log(&dir).is_empty(), "full: nothing to do");
        connectivity(&dir, "limited");
        tick(&p, &state, 1002, &mut portal);
        assert_eq!(resolvectl_log(&dir), OPENED);
        assert!(checks_after(&dir, 1));
        // Asked again every few seconds, not on every tick.
        tick(&p, &state, 1004, &mut portal);
        tick(&p, &state, 1002 + RECHECK_SECONDS, &mut portal);
        assert!(checks_after(&dir, 2));
        thread::sleep(Duration::from_millis(100));
        assert_eq!(nmcli_log(&dir).lines().count(), 2);
        // The person logged in.
        connectivity(&dir, "full");
        tick(&p, &state, 1040, &mut portal);
        assert!(resolvectl_log(&dir).ends_with(CLOSED));
        assert!(relaxed_links(&p).is_empty());
    }

    #[test]
    fn with_the_kill_switch_on_a_login_page_waits_for_the_person() {
        let (p, dir) = network("auto-off");
        let mut portal = Portal::default();
        let state = State {
            enabled: true,
            ..State::default()
        };
        connectivity(&dir, "portal");
        tick(&p, &state, 1000, &mut portal);
        assert!(resolvectl_log(&dir).is_empty());
        assert!(nmcli_log(&dir).is_empty());
    }

    #[test]
    fn without_a_window_nothing_is_touched() {
        let (p, dir) = network("no-portal");
        tick(&p, &State::default(), 1000, &mut Default::default());
        assert!(resolvectl_log(&dir).is_empty());
        assert!(!p.portal_dns.exists());
    }

    #[test]
    fn without_encrypted_dns_a_window_never_turns_it_back_on() {
        let (p, dir) = network("plain-dns");
        set_resolver(&p, Resolver::Network).unwrap();
        assert_eq!(current_resolver(&p), Resolver::Network);
        let log = resolvectl_log(&dir);
        assert!(log.contains("dnsovertls wlp2s0 no"));
        assert!(!log.contains("wg0"));
        // A window opens and ends: no DNS-over-TLS on the links after it.
        let mut state = State {
            enabled: true,
            ..State::default()
        };
        state.open_portal(1000, 300).unwrap();
        let mut portal = Portal::default();
        tick(&p, &state, 1000, &mut portal);
        tick(&p, &state, 1300, &mut portal);
        assert!(!resolvectl_log(&dir).contains("dnsovertls wlp2s0 yes"));
        // Encrypted again: the links are strict again.
        set_resolver(&p, Resolver::Quad9).unwrap();
        assert!(resolvectl_log(&dir).contains("dnsovertls wlp2s0 yes"));
    }

    #[test]
    fn a_failed_close_is_tried_again() {
        let (p, dir) = network("retry");
        // A window opened earlier for a link that exists in every test
        // machine, the loopback; resolvectl fails for now.
        fs::write(&p.portal_dns, "lo\n").unwrap(); // no domains kept
        script_file(&p.resolvectl, "exit 1");
        let mut portal = Portal::default();
        assert!(portal_tick(&p, &State::default(), 1300, &mut portal).is_err());
        assert_eq!(relaxed_links(&p).len(), 1, "kept, to try again");
        logging_resolvectl(&p, &dir);
        tick(&p, &State::default(), 1302, &mut portal);
        assert_eq!(resolvectl_log(&dir), "dnsovertls lo yes\ndns\ndns lo\n");
        assert!(relaxed_links(&p).is_empty());
    }

    #[test]
    fn a_reconnect_keeps_the_five_minutes() {
        let (p, dir) = network("reconnect");
        let mut portal = Portal::default();
        let state = State::default();
        connectivity(&dir, "limited");
        tick(&p, &state, 1000, &mut portal);
        assert_eq!(resolvectl_log(&dir), OPENED);
        // The Wi-Fi drops: no link, nothing to keep open.
        routes(&p, "[]");
        connectivity(&dir, "none");
        tick(&p, &state, 1100, &mut portal);
        assert!(relaxed_links(&p).is_empty());
        // It comes back to the same network: the same window goes on...
        network_again(&p);
        connectivity(&dir, "limited");
        tick(&p, &state, 1110, &mut portal);
        assert_eq!(relaxed_links(&p).len(), 1);
        // ...and ends five minutes after it opened, for good.
        tick(&p, &state, 1300, &mut portal);
        tick(&p, &state, 1400, &mut portal);
        assert!(relaxed_links(&p).is_empty());
        routes(&p, "[]");
        tick(&p, &state, 1500, &mut portal);
        network_again(&p);
        tick(&p, &state, 1510, &mut portal);
        assert!(relaxed_links(&p).is_empty());
    }

    fn network_again(p: &Paths) {
        routes(
            p,
            r#"[{"dst":"default","gateway":"10.0.2.2","dev":"wlp2s0"}]"#,
        );
    }

    #[test]
    fn choosing_mullvad_starts_and_enables_its_service() {
        let (p, dir) = paths("provider");
        let out = run(&p, &["provider", "mullvad"]).unwrap();
        assert!(out.contains("\"started\""));
        let log = fs::read_to_string(dir.join("log")).unwrap();
        assert_eq!(log, "enable --now mullvad-daemon.service\n");
    }

    #[test]
    fn no_other_service_can_be_started() {
        let (p, dir) = paths("other");
        for words in [
            &["provider", "proton"][..],
            &["provider", "sshd"],
            &["provider"],
            &["provider", "mullvad", "x"],
        ] {
            assert!(run(&p, words).is_err(), "{words:?}");
        }
        assert!(!dir.join("log").exists());
    }

    /// A fake nmcli that lists two VPN profiles and one Wi-Fi, one VPN active, and logs `up`/`down`.
    fn vpn_nmcli(p: &Paths, dir: &Path) {
        let d = dir.display();
        script_file(
            &p.nmcli,
            &format!(
                "case \"$*\" in\n*'connection show --active'*) echo 'Work VPN';;\n*'connection show'*) printf 'Cafe:802-11-wireless\\nWork VPN:vpn\\nhome:wireguard\\n';;\n*) echo \"$@\" >> {d}/nmcli.log;;\nesac"
            ),
        );
    }

    #[test]
    fn tunnels_lists_profiles_and_who_is_up() {
        let (p, dir) = paths("tunnels");
        vpn_nmcli(&p, &dir);
        let out: serde_json::Value = serde_json::from_str(&run(&p, &["tunnels"]).unwrap()).unwrap();
        let list = out["tunnels"].as_array().unwrap();
        assert_eq!(list.len(), 2);
        assert_eq!(list[0]["name"], "Work VPN");
        assert_eq!(list[0]["active"], true);
        assert_eq!(list[1]["active"], false);
        assert_eq!(out["killswitch"], false);
    }

    #[test]
    fn connect_and_disconnect_only_known_profiles() {
        let (p, dir) = paths("connect");
        vpn_nmcli(&p, &dir);
        run(&p, &["connect", "home"]).unwrap();
        run(&p, &["disconnect", "Work VPN"]).unwrap();
        assert_eq!(
            nmcli_log(&dir),
            "--wait 8 connection up id home\n--wait 8 connection down id Work VPN\n"
        );
        for name in ["Cafe", "--help", "nope", ""] {
            assert!(run(&p, &["connect", name]).is_err(), "{name}");
            assert!(run(&p, &["disconnect", name]).is_err(), "{name}");
        }
        assert_eq!(nmcli_log(&dir).lines().count(), 2);
    }

    #[test]
    fn a_new_tunnel_waits_for_the_kill_switch_but_mullvad_does_not() {
        let (p, dir) = paths("ks");
        vpn_nmcli(&p, &dir);
        script_file(
            &p.mullvad,
            &format!(
                "echo \"$@\" >> {}/mullvad.log; echo Connected",
                dir.display()
            ),
        );
        let state = State {
            enabled: true,
            ..State::default()
        };
        save(&p.state, &state).unwrap();
        let e = run(&p, &["connect", "home"]).unwrap_err();
        assert!(e.contains("kill switch"));
        assert!(nmcli_log(&dir).is_empty());
        let out = run(&p, &["connect", "mullvad"]).unwrap();
        assert!(out.contains("\"connected\""));
        assert_eq!(
            fs::read_to_string(dir.join("mullvad.log")).unwrap(),
            "connect\nstatus\n"
        );
        // taking a tunnel down is always allowed here; Sandro asked the person first
        let out = run(&p, &["disconnect", "home"]).unwrap();
        assert!(out.contains("\"killswitch\":true"));
    }
}
