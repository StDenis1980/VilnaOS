// SPDX-License-Identifier: GPL-3.0-or-later
//! Settings and file locations: the same `config.toml` and state folder as
//! Sandro-lite (`config.py`), so the two can replace each other.

use std::path::{Path, PathBuf};

use sandro_core::risk::Level;
use toml::{Table, Value};

/// `sandrod serve` runs in the person's session, like Sandro-lite, and so
/// isolates nothing more: R0-R2 only. `sandrod system` raises it to R4.
pub const MAX_LEVEL: Level = Level::R2;
/// A "session" permission lapses after this much idle time (permissions.md 5.3).
pub const SESSION_IDLE_SECONDS: f64 = 30.0 * 60.0;

#[derive(Debug, Clone, PartialEq)]
pub struct Config {
    pub allowed_roots: Vec<PathBuf>,
    /// The person's home: folders under it that Gloxi asks for are judged by it.
    pub home: PathBuf,
    pub bulk_threshold: usize,
    pub confirm_timeout: f64,
    pub max_level: Level,
    /// `None`: off. Used by Keros in step 4.
    pub keros_model: Option<String>,
    pub keros_budget: f64,
    pub state_dir: PathBuf,
    /// An outside agent's gate: its roots stay only while the person's own
    /// configuration still has them (a folder taken back is gone at once).
    pub within: Option<Box<Config>>,
}

impl Config {
    pub fn journal_path(&self) -> PathBuf {
        self.state_dir.join("journal.jsonl")
    }

    pub fn grants_path(&self) -> PathBuf {
        self.state_dir.join("permissions.json")
    }

    /// Folders the person let Gloxi use when it asked (`sandro.allow_folder`).
    pub fn folders_path(&self) -> PathBuf {
        self.state_dir.join("folders.json")
    }

    /// Where the person's Documents are, as their session last told it.
    fn documents_path(&self) -> PathBuf {
        self.state_dir.join("documents.path")
    }

    /// First the current one, then the old `~/Documents` while it is there.
    pub fn documents(&self) -> Vec<PathBuf> {
        // Only `set_documents` writes it, and only paths that lead inside the
        // home: which may itself be a link, so no comparison with `home` here.
        let text = std::fs::read_to_string(self.documents_path()).unwrap_or_default();
        text.lines()
            .map(PathBuf::from)
            .filter(|p| p.is_absolute())
            .collect()
    }

    /// Keep them, or forget them when empty; `true` when something changed.
    pub fn set_documents(&self, paths: &[PathBuf]) -> Result<bool, String> {
        let file = self.documents_path();
        let failed = |e: std::io::Error| format!("{}: {e}", file.display());
        if paths.is_empty() {
            return match std::fs::remove_file(&file) {
                Ok(()) => Ok(true),
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
                Err(e) => Err(failed(e)),
            };
        }
        let lines: Option<Vec<&str>> = paths.iter().map(|p| p.to_str()).collect();
        let Some(lines) = lines else {
            return Ok(false);
        };
        std::fs::create_dir_all(&self.state_dir)
            .and_then(|()| std::fs::write(&file, lines.join("\n")))
            .map_err(failed)?;
        Ok(true)
    }

    /// `allowed_roots` and the folders added later, each once. `~/Documents`
    /// there means the person's Documents, whatever their language calls it,
    /// and the old folder of that name while it still exists.
    pub fn all_roots(&self) -> Vec<PathBuf> {
        let mut roots = self.allowed_roots.clone();
        let documents = self.documents();
        let usual = self.home.join("Documents");
        if let Some(at) = roots.iter().position(|r| *r == usual) {
            if !documents.is_empty() {
                roots.splice(at..=at, documents);
            }
        }
        for folder in crate::folders::FolderStore::new(&self.folders_path()).folders() {
            if !roots.contains(&folder) {
                roots.push(folder);
            }
        }
        if let Some(person) = &self.within {
            let still = person.all_roots();
            roots.retain(|r| still.contains(r));
        }
        roots
    }
}

fn home() -> PathBuf {
    std::env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/"))
}

fn xdg(var: &str, fallback: &str) -> PathBuf {
    match std::env::var_os(var).map(PathBuf::from) {
        Some(p) if p.is_absolute() => p,
        _ => home().join(fallback),
    }
}

pub fn default_config_path() -> PathBuf {
    xdg("XDG_CONFIG_HOME", ".config")
        .join("sandro")
        .join("config.toml")
}

fn expand_user(path: &str, home: &Path) -> PathBuf {
    if path == "~" {
        home.to_path_buf()
    } else if let Some(rest) = path.strip_prefix("~/") {
        home.join(rest)
    } else {
        PathBuf::from(path)
    }
}

/// Whose settings these are: `~` in `allowed_roots` is this person's home,
/// and Sandro keeps their permissions and journal in `state_dir`.
pub struct Owner {
    pub home: PathBuf,
    pub state_dir: PathBuf,
}

impl Owner {
    /// The person running this sandrod, as Sandro-lite does it.
    pub fn current() -> Owner {
        Owner {
            home: home(),
            state_dir: xdg("XDG_STATE_HOME", ".local/state").join("sandro"),
        }
    }
}

/// sandrod.service names the socket of Vilna's model here (vilna-llm.service).
const KEROS_MODEL_ENV: &str = "SANDRO_KEROS_MODEL";

/// Without a `keros_model` in the settings: the model of the service's
/// environment, else a llama-server started by hand on this computer. A value
/// that is not on this computer is not used.
fn default_keros_model(from_env: Option<String>) -> String {
    from_env
        .and_then(|url| crate::keros_model::require_loopback(&url).ok())
        .unwrap_or_else(|| "http://127.0.0.1:8080/v1".to_owned())
}

fn defaults(owner: &Owner) -> Config {
    Config {
        allowed_roots: vec![expand_user("~/Documents", &owner.home)],
        home: owner.home.clone(),
        bulk_threshold: 20,
        confirm_timeout: 300.0, // no answer is a refusal (#1104)
        max_level: MAX_LEVEL,
        keros_model: Some(default_keros_model(std::env::var(KEROS_MODEL_ENV).ok())),
        keros_budget: 60.0,
        state_dir: owner.state_dir.clone(),
        within: None,
    }
}

fn number(v: &Value) -> Option<f64> {
    match v {
        Value::Integer(i) => Some(*i as f64),
        Value::Float(f) => Some(*f),
        _ => None,
    }
}

#[cfg(test)]
pub fn parse_config(text: &str, source: &Path) -> Result<Config, String> {
    parse_config_for(text, source, &Owner::current())
}

pub fn parse_config_for(text: &str, source: &Path, owner: &Owner) -> Result<Config, String> {
    let at = source.display();
    let data: Table = text.parse().map_err(|e| format!("{at}: {e}"))?;
    let known = [
        "allowed_roots",
        "bulk_threshold",
        "confirm_timeout",
        "keros_model",
        "keros_budget",
    ];
    let mut unknown: Vec<&String> = data
        .keys()
        .filter(|k| !known.contains(&k.as_str()))
        .collect();
    if !unknown.is_empty() {
        unknown.sort();
        return Err(format!("{at}: unknown keys {unknown:?}"));
    }
    let mut c = defaults(owner);
    if let Some(roots) = data.get("allowed_roots") {
        let list: Option<Vec<PathBuf>> = roots.as_array().and_then(|items| {
            items
                .iter()
                .map(|r| {
                    r.as_str()
                        .filter(|s| !s.is_empty())
                        .map(|s| expand_user(s, &owner.home))
                })
                .collect()
        });
        let list = list.ok_or_else(|| format!("{at}: allowed_roots must be a list of folders"))?;
        if !list.iter().all(|r| r.is_absolute()) {
            return Err(format!(
                "{at}: allowed_roots must be absolute or start with ~"
            ));
        }
        c.allowed_roots = list;
    }
    if let Some(n) = data.get("bulk_threshold") {
        c.bulk_threshold = n
            .as_integer()
            .filter(|n| *n >= 1)
            .and_then(|n| usize::try_from(n).ok())
            .ok_or_else(|| format!("{at}: bulk_threshold must be a positive integer"))?;
    }
    if let Some(t) = data.get("confirm_timeout") {
        c.confirm_timeout = number(t)
            .filter(|t| (1.0..=3600.0).contains(t))
            .ok_or_else(|| format!("{at}: confirm_timeout must be 1-3600 seconds"))?;
    }
    if let Some(m) = data.get("keros_model") {
        c.keros_model = match m.as_str() {
            Some("off") => None,
            Some(url) => Some(
                crate::keros_model::require_loopback(url)
                    .map_err(|e| format!("{at}: keros_model: {e}"))?,
            ),
            None => return Err(format!("{at}: keros_model must be a URL or \"off\"")),
        };
    }
    if let Some(b) = data.get("keros_budget") {
        c.keros_budget = number(b)
            .filter(|b| (1.0..=300.0).contains(b))
            .ok_or_else(|| format!("{at}: keros_budget must be 1-300 seconds"))?;
    }
    Ok(c)
}

/// The longest settings or state file sandrod reads.
pub const MAX_FILE_BYTES: u64 = 16 * 1024 * 1024;

/// A settings or state file of at most `limit` bytes. Only a plain file is
/// read: a link to `/dev/zero` filled the memory and a pipe never answered.
pub fn read_small(path: &Path, limit: u64) -> std::io::Result<String> {
    use std::io::{Error, ErrorKind, Read};
    use std::os::unix::fs::OpenOptionsExt;
    let nonblock = rustix::fs::OFlags::NONBLOCK.bits();
    let file = std::fs::OpenOptions::new()
        .read(true)
        .custom_flags(i32::try_from(nonblock).unwrap_or(0))
        .open(path)?;
    if !file.metadata()?.is_file() {
        return Err(Error::new(ErrorKind::InvalidData, "not a regular file"));
    }
    let mut text = String::new();
    file.take(limit + 1).read_to_string(&mut text)?;
    if u64::try_from(text.len()).unwrap_or(u64::MAX) > limit {
        return Err(Error::new(
            ErrorKind::InvalidData,
            format!("larger than {limit} bytes"),
        ));
    }
    Ok(text)
}

pub fn load_config(path: &Path) -> Result<Config, String> {
    load_config_for(path, &Owner::current())
}

pub fn load_config_for(path: &Path, owner: &Owner) -> Result<Config, String> {
    match read_small(path, MAX_FILE_BYTES) {
        Ok(text) => parse_config_for(&text, path, owner),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(defaults(owner)),
        Err(e) => Err(format!("{}: {e}", path.display())),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_pipe_or_a_device_is_not_read_as_a_settings_file() {
        let dir = std::env::temp_dir().join(format!("sandrod-small-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).expect("dir");
        let fifo = dir.join("config.toml");
        rustix::fs::mknodat(
            rustix::fs::CWD,
            &fifo,
            rustix::fs::FileType::Fifo,
            rustix::fs::Mode::from_raw_mode(0o600),
            0,
        )
        .expect("fifo");
        assert!(read_small(&fifo, 100).is_err(), "a pipe never answers");
        let zero = dir.join("permissions.json");
        std::os::unix::fs::symlink("/dev/zero", &zero).expect("link");
        assert!(read_small(&zero, 100).is_err(), "a device has no end");
        let big = dir.join("big");
        std::fs::write(&big, "x".repeat(101)).expect("write");
        assert!(read_small(&big, 100).is_err());
        assert!(read_small(&big, 101).is_ok());
        let _ = std::fs::remove_dir_all(&dir);
    }

    fn parse(text: &str) -> Result<Config, String> {
        parse_config(text, Path::new("config.toml"))
    }

    #[test]
    fn values() {
        let c = parse(
            "allowed_roots = [\"/srv/a\"]\nbulk_threshold = 5\nconfirm_timeout = 30\nkeros_model = \"off\"",
        )
        .expect("valid");
        assert_eq!(c.allowed_roots, vec![PathBuf::from("/srv/a")]);
        assert_eq!(
            (c.bulk_threshold, c.confirm_timeout, c.keros_model),
            (5, 30.0, None)
        );
        assert_eq!(c.max_level, Level::R2);
    }

    #[test]
    fn bad_values() {
        for text in [
            "what = 1",
            "allowed_roots = [\"relative\"]",
            "allowed_roots = \"/a\"",
            "bulk_threshold = 0",
            "bulk_threshold = true",
            "confirm_timeout = 0.5",
            "keros_model = \"http://192.168.1.2:8080/v1\"",
            "keros_model = \"http://u:p@127.0.0.1/v1\"",
            "keros_model = \"ftp://127.0.0.1/\"",
            "keros_budget = 1000",
        ] {
            assert!(parse(text).is_err(), "{text}");
        }
    }
}
