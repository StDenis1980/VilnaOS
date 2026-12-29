// SPDX-License-Identifier: GPL-3.0-or-later
//! Folders the person let Gloxi work in later, on request
//! (`sandro.allow_folder`), same rules as `folders.py` in Sandro-lite.
//!
//! `allowed_roots` in the config is what the person wrote by hand. A folder
//! Gloxi asked for goes to `folders.json` in the state folder once the person
//! said yes in Sandro's own window. Sandro refuses to ask about a folder that
//! would give Gloxi secrets or the whole home (`vet_folder`).

use std::fs;
use std::io::Write;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Component, Path, PathBuf};
use std::sync::Mutex;

use serde_json::{Value, json};

const MAX_FOLDERS: usize = 64;
const MAX_BYTES: u64 = 256 * 1024;
const MAX_PATH: usize = 4096;

/// Outside the home, system folders are never offered.
const SYSTEM_DIRS: [&str; 10] = [
    "/etc", "/proc", "/sys", "/dev", "/boot", "/usr", "/bin", "/sbin", "/lib", "/var",
];

/// A folder in the documents portal's mount, as a sandbox sees it. There
/// `/run/user/<uid>/doc` leads to `/run/flatpak/doc`, so the resolved path of a
/// folder the person picked starts with the latter.
fn portal_folder(real: &Path) -> bool {
    let parts: Vec<_> = real.components().collect();
    if real.starts_with("/run/flatpak/doc") {
        return parts.len() > 5; // /run/flatpak/doc/<id>/<folder>
    }
    real.starts_with("/run/user") && parts.len() > 6 && parts[4].as_os_str() == "doc"
}

/// Where a path leads and whether that is a folder, or None if nothing is there.
pub type Look<'a> = dyn Fn(&Path) -> Option<(PathBuf, bool)> + 'a;

/// [`Look`] with this process's own eyes.
pub fn look_here(path: &Path) -> Option<(PathBuf, bool)> {
    let real = fs::canonicalize(path).ok()?;
    let dir = real.is_dir();
    Some((real, dir))
}

/// The folder to ask the person about, or why it is never offered (English,
/// short). Refused: a path that is not absolute or has `..`; a file or a
/// missing folder; `/`, the home or a folder that contains it; anything hidden
/// inside the home (`~/.ssh`, `~/.config`…); system folders; Sandro's own
/// folders. A symbolic link is judged by where it leads.
#[cfg(test)]
fn vet_folder(raw: &str, home: &Path, protected: &[PathBuf]) -> Result<PathBuf, String> {
    vet_folder_seen(raw, home, protected, &look_here).map(|(given, _)| given)
}

/// [`vet_folder`] by the eyes of `look`: the system `sandrod` cannot see any
/// home, so the person's session agent looks for it. Also gives where the
/// folder leads.
pub fn vet_folder_seen(
    raw: &str,
    home: &Path,
    protected: &[PathBuf],
    look: &Look<'_>,
) -> Result<(PathBuf, PathBuf), String> {
    if raw.is_empty() || raw.len() > MAX_PATH || raw.contains('\0') {
        return Err("the folder must be a path".into());
    }
    let given = PathBuf::from(raw);
    if !given.is_absolute() || given.components().any(|c| c == Component::ParentDir) {
        return Err("the folder must be an absolute path without '..'".into());
    }
    let (real, dir) = look(&given).ok_or_else(|| "there is no such folder".to_owned())?;
    if !real.is_absolute() || real.components().any(|c| c == Component::ParentDir) {
        return Err("there is no such folder".into());
    }
    if !dir {
        return Err("this is not a folder".into());
    }
    let real_home = look(home).map_or_else(|| home.to_path_buf(), |(h, _)| h);
    for candidate in [&given, &real] {
        if candidate.parent().is_none() || real_home.starts_with(candidate) {
            return Err("this folder contains the whole home".into());
        }
    }
    if let Ok(inside) = real.strip_prefix(&real_home) {
        if inside
            .components()
            .any(|c| c.as_os_str().to_string_lossy().starts_with('.'))
        {
            return Err("hidden folders of the home hold settings and keys".into());
        }
    } else {
        let system = SYSTEM_DIRS.iter().any(|d| real.starts_with(d)) || real == Path::new("/root");
        if (real.starts_with("/run") && !portal_folder(&real)) || system {
            return Err("system folders are not for Gloxi".into());
        }
    }
    for p in protected {
        let guard = fs::canonicalize(p).unwrap_or_else(|_| p.clone());
        if real.starts_with(&guard) || guard.starts_with(&real) {
            return Err("Sandro's own folders are not for Gloxi".into());
        }
    }
    Ok((given, real))
}

/// `folders.json` in the state folder: `{"folders": [path, ...]}`.
pub struct FolderStore {
    path: PathBuf,
    lock: Mutex<()>,
}

impl FolderStore {
    pub fn new(path: &Path) -> FolderStore {
        FolderStore {
            path: path.to_path_buf(),
            lock: Mutex::new(()),
        }
    }

    /// Read on every call, so a change by another process shows at once. A
    /// broken file allows nothing.
    pub fn folders(&self) -> Vec<PathBuf> {
        let _one = self.lock.lock();
        read(&self.path).unwrap_or_else(|e| {
            eprintln!("sandrod: {}: {e}", self.path.display());
            Vec::new()
        })
    }

    pub fn add(&self, folder: &Path) -> Result<(), String> {
        let _one = self.lock.lock();
        let mut items = read(&self.path).unwrap_or_default();
        if !items.iter().any(|f| f == folder) {
            if items.len() >= MAX_FOLDERS {
                return Err("too many folders".into());
            }
            items.push(folder.to_path_buf());
        }
        write(&self.path, &items)
    }

    /// True when the folder was there.
    pub fn remove(&self, folder: &Path) -> Result<bool, String> {
        let _one = self.lock.lock();
        let items = read(&self.path).unwrap_or_default();
        if !items.iter().any(|f| f == folder) {
            return Ok(false);
        }
        let kept: Vec<PathBuf> = items.into_iter().filter(|f| f != folder).collect();
        write(&self.path, &kept)?;
        Ok(true)
    }
}

/// The host's path of a portal folder given as a sandbox saw it
/// (`/run/flatpak/doc/<id>/…` or `/run/user/<uid>/doc/<id>/…`), or None.
pub fn portal_host_path(path: &str, uid: u32) -> Option<String> {
    let rest = path.strip_prefix("/run/flatpak/doc/").or_else(|| {
        let r = path.strip_prefix("/run/user/")?;
        let (digits, tail) = r.split_once('/')?;
        if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        tail.strip_prefix("doc/")
    })?;
    let (id, tail) = match rest.split_once('/') {
        Some((id, tail)) => (id, Some(tail)),
        None => (rest, None),
    };
    let id_ok = !id.is_empty()
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-');
    if !id_ok || path.contains('\0') || path.split('/').any(|p| p == "..") {
        return None;
    }
    Some(match tail {
        Some(t) if !t.is_empty() => format!("/run/user/{uid}/doc/{id}/{t}"),
        _ => format!("/run/user/{uid}/doc/{id}"),
    })
}

/// Takes the documents portal's access back (`flatpak document-unexport`): a
/// sandboxed app cannot do it for itself. Best effort.
pub fn release_portal(path: &str) -> bool {
    let Some(host) = portal_host_path(path, rustix::process::getuid().as_raw()) else {
        return false;
    };
    std::process::Command::new("flatpak")
        .args(["document-unexport", &host])
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .status()
        .is_ok_and(|s| s.success())
}

fn read(path: &Path) -> Result<Vec<PathBuf>, String> {
    let meta = match fs::metadata(path) {
        Ok(m) => m,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(e.to_string()),
    };
    if meta.len() > MAX_BYTES {
        return Err("too big".into());
    }
    let text = fs::read_to_string(path).map_err(|e| e.to_string())?;
    let data: Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    let Some(list) = data.get("folders").and_then(Value::as_array) else {
        return Err("'folders' must be a list".into());
    };
    Ok(list
        .iter()
        .take(MAX_FOLDERS)
        .filter_map(Value::as_str)
        .filter(|f| f.starts_with('/'))
        .map(PathBuf::from)
        .collect())
}

fn write(path: &Path, items: &[PathBuf]) -> Result<(), String> {
    let shown = path.display();
    if let Some(dir) = path.parent() {
        fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(dir)
            .map_err(|e| format!("{shown}: {e}"))?;
    }
    let names: Vec<String> = items.iter().map(|p| p.display().to_string()).collect();
    let text =
        serde_json::to_string_pretty(&json!({"folders": names})).map_err(|e| e.to_string())?;
    let tmp = path.with_extension("json.tmp");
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
    fs::rename(&tmp, path).map_err(|e| format!("{shown}: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dir(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("sandrod-folders-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).expect("mkdir");
        d
    }

    #[test]
    fn a_portal_folder_is_unexported_by_its_host_path() {
        assert_eq!(
            portal_host_path("/run/flatpak/doc/aB3_x-/Downloads", 1000).as_deref(),
            Some("/run/user/1000/doc/aB3_x-/Downloads")
        );
        for odd in [
            "/home/u/Downloads",
            "/run/flatpak/doc/a/../b",
            "/run/flatpak/doc/",
            "/run/user/x/doc/a/b",
        ] {
            assert_eq!(portal_host_path(odd, 1000), None, "{odd}");
        }
    }

    #[test]
    fn the_store_remembers_and_a_broken_file_allows_nothing() {
        let d = dir("store");
        let path = d.join("folders.json");
        let store = FolderStore::new(&path);
        assert!(store.folders().is_empty());
        store.add(Path::new("/srv/a")).expect("add");
        store.add(Path::new("/srv/a")).expect("twice is once");
        assert_eq!(
            FolderStore::new(&path).folders(),
            vec![PathBuf::from("/srv/a")]
        );
        for text in ["{", "[]", "{\"folders\": \"/x\"}"] {
            fs::write(&path, text).expect("write");
            assert!(FolderStore::new(&path).folders().is_empty(), "{text}");
        }
    }

    #[test]
    fn folders_that_are_never_offered_are_refused() {
        let d = dir("vet");
        let home = d.join("home");
        let docs = home.join("Downloads");
        let secret = home.join(".ssh");
        fs::create_dir_all(&docs).expect("mkdir");
        fs::create_dir_all(&secret).expect("mkdir");
        assert_eq!(
            vet_folder(docs.to_str().unwrap_or(""), &home, &[]),
            Ok(docs.clone())
        );
        let state = home.join("state");
        fs::create_dir_all(&state).expect("mkdir");
        let home_s = home.display().to_string();
        let parent = d.display().to_string();
        for bad in [
            "",
            "relative/dir",
            "/",
            "/etc",
            "/run",
            "/no/such/place",
            "/tmp/../etc",
            home_s.as_str(),
            parent.as_str(),
            secret.to_str().unwrap_or(""),
        ] {
            assert!(vet_folder(bad, &home, &[]).is_err(), "{bad}");
        }
        assert!(
            vet_folder(
                state.to_str().unwrap_or(""),
                &home,
                std::slice::from_ref(&state)
            )
            .is_err()
        );
    }

    #[test]
    fn a_link_into_a_hidden_folder_is_judged_by_where_it_leads() {
        let d = dir("link");
        let home = d.join("home");
        fs::create_dir_all(home.join(".gnupg")).expect("mkdir");
        std::os::unix::fs::symlink(home.join(".gnupg"), home.join("Innocent")).expect("link");
        assert!(vet_folder(home.join("Innocent").to_str().unwrap_or(""), &home, &[]).is_err());
    }

    #[test]
    fn the_documents_portal_is_a_folder_the_person_picked() {
        assert!(portal_folder(Path::new(
            "/run/flatpak/doc/3f9a1c/Downloads"
        )));
        assert!(portal_folder(Path::new(
            "/run/user/1000/doc/3f9a1c/Downloads"
        )));
        assert!(!portal_folder(Path::new("/run/flatpak/doc")));
        assert!(!portal_folder(Path::new("/run/flatpak/other/x/y")));
        assert!(!portal_folder(Path::new("/run/user/1000/bus/x/y/z")));
    }

    #[test]
    fn another_eye_is_believed_and_judged_by_where_the_folder_leads() {
        let home = Path::new("/home/ana");
        let look = |p: &Path| {
            let real = match p.to_str()? {
                "/home/ana/Innocent" => "/home/ana/.ssh",
                other => other,
            };
            Some((PathBuf::from(real), true))
        };
        assert!(vet_folder_seen("/home/ana/Documents", home, &[], &look).is_ok());
        assert!(vet_folder_seen("/home/ana/Innocent", home, &[], &look).is_err());
        assert!(vet_folder_seen("/home/ana/Documents", home, &[], &|_| None).is_err());
    }
}
