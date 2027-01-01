# SPDX-License-Identifier: Apache-2.0
"""The operations of the "programs" tool (ADR 0012, section 3).

Sandro decides whether an operation may run (search R0, install R3...);
this module only does it, and only in a narrow way of its own:

- apps come only from the remotes in ``ALLOWED_REMOTES``, which must already
  be set up on the computer: the tool never adds a remote, never installs
  from a ``.flatpakref`` or ``.flatpak`` file, and never touches runtimes
  directly (Flatpak brings the ones an app needs);
- removing an app keeps its data in ``~/.var/app`` (removing that is R4 and
  not this tool's job);
- every change returns ``undo_arguments``, so Mitos can undo it through
  ``restore``.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol

from vilna_mcp_apps import purposes as purpose_words
from vilna_mcp_apps.appstream import Component, is_app_id
from vilna_mcp_apps.textindex import TextIndex

# Flathub, and Vilna's own Flatpak repository (ADR 0024, `vilna.flatpakrepo`).
ALLOWED_REMOTES = ("flathub", "vilna")
VILNA_APP_PREFIX = "io.github.stdenis1980."
MAX_RESULTS = 25
MAX_QUERY_CHARS = 200

# Flathub publishes apps on "stable". In Vilna's repository Gloxi is on
# "master" (gloxi/tools/flatpak_repo.py) and Tinta Office on "stable", as its
# release bundles are built (image/tinta-bundles.toml). A remote's own
# DefaultBranch comes first, then the usual branch of the remote, then the
# other one: the first branch the remote has the app on is used.
BRANCHES = {"flathub": "stable", "vilna": "master"}


def branch_candidates(remote: str, own: str | None) -> list[str]:
    """Branches to look for an app on, in order, without repeats."""
    out: list[str] = []
    for b in (own, BRANCHES.get(remote, "stable"), "stable", "master"):
        if b and b not in out:
            out.append(b)
    return out


class AppsError(Exception):
    """An error Gloxi can act on: what was wrong, and what is allowed."""


# What reading a broken, cut off or oddly encoded catalogue can raise.
CATALOGUE_ERRORS = (OSError, ValueError, EOFError, LookupError, zlib.error, ET.ParseError)


@dataclass
class RemoteRef:
    """An app as a remote has it right now."""

    commit: str
    download_size: int
    installed_size: int
    metadata: str  # the ref's metadata keyfile: [Application], [Context]...


@dataclass
class Installed:
    id: str
    origin: str
    commit: str
    version: str = ""
    name: str = ""
    installed_size: int = 0
    # Installed by the person for themselves (flatpak --user): shown, never changed.
    user_only: bool = False


class Backend(Protocol):
    def remotes(self) -> list[str]: ...
    def components(self, remote: str) -> Iterable[Component]: ...
    def remote_ref(self, remote: str, app_id: str) -> RemoteRef | None: ...
    def installed(self) -> list[Installed]: ...
    def install(self, remote: str, app_id: str) -> Installed: ...
    def update(self, app_ids: list[str]) -> list[str]: ...
    def uninstall(self, app_id: str) -> Installed: ...


# What a person should know before saying yes, from the ref's [Context]
# (flatpak-metadata(5)). Only what reaches beyond the app's own sandbox.
_FILESYSTEMS = {
    "host": "all files on the computer",
    "host-os": "the system's programs and libraries",
    "host-etc": "the system's settings (/etc)",
    "home": "your whole home folder",
}
_SOCKETS = {
    "x11": "the X11 display (can see other X11 windows)",
    "session-bus": "every program on your session bus",
    "system-bus": "every service on the system bus",
    "ssh-auth": "your SSH keys (through the agent)",
    "pcsc": "smart cards",
    "cups": "printers",
    "gpg-agent": "your GPG keys (through the agent)",
}
_DEVICES = {"all": "all devices (camera, microphone, USB…)", "input": "input devices"}
_SHARED = {"network": "the internet and local network"}


_FEATURES = {
    "devel": "can watch and change other programs (developer tools)",
    "bluetooth": "Bluetooth devices",
    "canbus": "CAN bus devices",
    "per-app-dev-shm": "shared memory of its own",
}
MAX_PERMISSION_CHARS = 200
MAX_PERMISSIONS = 50
# Bidirectional and zero-width marks: a name that reads differently than it is.
_INVISIBLE = re.compile("[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


def plain(text: str, limit: int = MAX_PERMISSION_CHARS) -> str:
    """One line a person reads as written: no control, line break or direction marks."""
    text = _INVISIBLE.sub("", text)
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def visible(text: str) -> str:
    """Text for the model, as ``plain`` cleans it for a person, but not cut short."""
    text = _INVISIBLE.sub("", text)
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def keyfile(text: str) -> dict[str, dict[str, list[str]]] | None:
    """A keyfile read the way GLib's GKeyFile (and so Flatpak) reads it.

    Every line stands on its own: an indented line is a key of its own, not more of
    the line above. A key given twice keeps both values, so nothing is ever hidden.
    A line GKeyFile would refuse makes the whole file unreadable (None).
    """
    out: dict[str, dict[str, list[str]]] = {}
    group: dict[str, list[str]] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            group = out.setdefault(line[1:-1].strip(), {})
        elif group is not None and "=" in line:
            key, _, value = line.partition("=")
            group.setdefault(key.strip(), []).append(value.strip())
        else:
            return None
    return out


def permissions(metadata: str) -> list[str]:
    """The Flatpak permissions of an app that reach beyond its sandbox, readable."""
    kf = keyfile(metadata)
    if kf is None:
        return ["its permissions could not be read"]
    ctx = kf.get("Context", {})

    def items(key: str) -> list[str]:
        return [x.strip() for v in ctx.get(key, []) for x in v.split(";") if x.strip()]

    # Names that stay inside the sandbox (wayland, pulseaudio, dri...) say nothing.
    out = [_SHARED[x] for x in items("shared") if x in _SHARED]
    out += [_SOCKETS[x] for x in items("sockets") if x in _SOCKETS]
    out += [_DEVICES[x] for x in items("devices") if x in _DEVICES]
    out += [_FEATURES[x] for x in items("features") if x in _FEATURES]
    for fs in items("filesystems"):
        base, _, mode = fs.partition(":")
        if base.startswith("!"):
            continue
        what = _FILESYSTEMS.get(base)
        if what is None and base.startswith(("/", "~/", "xdg-")):
            what = f"the folder {plain(base)}"
        if what:
            out.append(what + (" (read only)" if mode == "ro" else ""))
    for bus, where in (("Session Bus Policy", "session"), ("System Bus Policy", "system")):
        for name, values in kf.get(bus, {}).items():
            if any(v in ("talk", "own") for v in values):
                verb = "own" if "own" in values else "talk to"
                out.append(f"{verb} {plain(name)} on the {where} bus")
    names = [plain(k, 60) for k in kf.get("Environment", {})]
    if names:
        out.append("changes its environment: " + ", ".join(names[:10]))
    out = list(dict.fromkeys(out))
    if len(out) > MAX_PERMISSIONS:
        out = [*out[: MAX_PERMISSIONS - 1], f"and {len(out) - MAX_PERMISSIONS + 1} more"]
    return out


def human_size(n: int) -> str:
    if n <= 0:
        return "unknown"
    size = float(n)
    for unit in ("B", "kB", "MB", "GB"):
        if size < 1000 or unit == "GB":
            return f"{size:.0f} {unit}" if unit in ("B", "kB") else f"{size:.1f} {unit}"
        size /= 1000
    return f"{n} B"


def _in(word: str, text: str) -> bool:
    """A long word matches anywhere (LibreOffice has "office"); a short one only at
    the start of a word ("чат" is no part of «печать»)."""
    if len(word) >= 5:
        return word in text
    return re.search(r"(?<!\w)" + re.escape(word), text) is not None


MAX_CLOSE = 3


def _not_ours(app_id: str, command: str) -> str:
    return (
        f"{app_id} is not installed for the whole computer, only for you, and this tool "
        f"does not change it; in a terminal: flatpak {command} --user {app_id}"
    )


@dataclass
class Apps:
    backend: Backend
    picks: dict[str, str] = field(default_factory=dict)  # app id -> section
    hidden: frozenset[str] = frozenset()  # apps the store does not show (ADR 0037 p. 11)
    _catalogue: dict[str, dict[str, Component]] | None = None
    _unreadable: dict[str, Exception] = field(default_factory=dict)
    _index: TextIndex | None = None

    # ------------------------------------------------------------ helpers

    def _remotes(self) -> list[str]:
        """The allowed remotes that are set up here, in ALLOWED_REMOTES order."""
        here = set(self.backend.remotes())
        return [r for r in ALLOWED_REMOTES if r in here]

    def catalogue(self, need: Iterable[str] | None = None) -> dict[str, dict[str, Component]]:
        """The catalogues of the sources set up here.

        A source whose catalogue cannot be read is an error only when it is needed
        (``need``; all of them by default): one broken catalogue never stops installs
        from the other source.
        """
        if self._catalogue is None:
            self._catalogue, self._unreadable = {}, {}
            for remote in self._remotes():
                try:
                    self._catalogue[remote] = {c.id: c for c in self.backend.components(remote)}
                except CATALOGUE_ERRORS as e:
                    self._unreadable[remote] = e
        for remote in self._remotes() if need is None else need:
            e = self._unreadable.get(remote)
            if isinstance(e, ET.ParseError):
                raise e
            if e is not None:
                raise AppsError(f"the catalogue of {remote} cannot be read: {plain(str(e))}") from e
        return self._catalogue

    def _check_id(self, app_id: object) -> str:
        if not is_app_id(app_id):
            raise AppsError(
                f"'{app_id}' is not a Flatpak app id; use an id from search, "
                "such as org.gnome.Calculator"
            )
        return str(app_id)

    def _remote_for(self, app_id: str, remote: str | None) -> tuple[str, Component | None]:
        allowed = self._remotes()
        if remote is not None:
            if remote not in ALLOWED_REMOTES:
                raise AppsError(
                    f"apps come only from {', '.join(ALLOWED_REMOTES)}; another source "
                    "is something the person adds themselves in Software"
                )
            if remote not in allowed:
                raise AppsError(f"the source {remote} is not set up on this computer")
            return remote, self.catalogue([remote]).get(remote, {}).get(app_id)
        readable = self.catalogue([])
        found = [(r, readable.get(r, {}).get(app_id)) for r in allowed]
        found = [(r, c) for r, c in found if c is not None]
        if not found:
            # An app the catalogue does not describe yet (a new upload).
            found = [(r, None) for r in allowed if self.backend.remote_ref(r, app_id)]
        if not found:
            self.catalogue()  # a source that could not be read says so
            raise AppsError(
                f"{app_id} is not in {' or '.join(allowed) or 'any app source here'}; "
                "search for it first"
            )
        # Vilna's own apps (Tinta Office, ADR 0024) come from Vilna's
        # repository; everything else from Flathub first.
        own = app_id.startswith(VILNA_APP_PREFIX)
        found.sort(key=lambda rc: (rc[0] == "vilna") != own)
        return found[0]

    def _installed(self) -> dict[str, Installed]:
        return {i.id: i for i in self.backend.installed()}

    def _entry(self, remote: str, c: Component, installed: set[str], language: str) -> dict:
        return {
            "app_id": c.id,
            "name": visible(c.name(language)),
            "summary": visible(c.summary(language)),
            "developer": visible(c.developer),
            "license": visible(c.license),
            "remote": remote,
            "verified": c.verified or remote == "vilna",
            "pick": self.picks.get(c.id),
            "installed": c.id in installed,
        }

    # --------------------------------------------------------- operations

    def search(self, query: str, limit: int = 10, language: str = "") -> dict:
        """Apps for ``query``: a name, words of a description, or what the app is for.

        An app is found when every telling word of the query is in its name,
        summary or keywords, or when it serves a purpose the query names in one of
        the 15 languages (``purposes``). An app named exactly so comes first, then
        the installed ones, «Рекомендовано Vilna» (ADR 0012, section 6), then apps verified on
        Flathub, then the rest; among equals the better fit of the words (BM25)
        goes first. Apps the store hides are not offered.

        When no app fits, ``close`` may name a few that share only some words with
        the request. They are not answers to it and are never mixed into ``apps``.
        """
        said = query.casefold().split()
        if not said or len(query) > MAX_QUERY_CHARS:
            raise AppsError(f"say what to look for, in 1 to {MAX_QUERY_CHARS} characters")
        # Punctuation goes with a word ("editor?"), but not out of an id or a name.
        said = [w.strip(".,;:!?…\"'«»„“”()") for w in said]
        telling = [w for w in said if w and purpose_words.fold(w) not in purpose_words.STOP]
        telling = telling or [w for w in said if w]
        wanted = purpose_words.purposes(query)
        exact = " ".join(said)
        limit = max(1, min(limit, MAX_RESULTS))
        installed = set(self._installed())
        hits = []
        seen: set[str] = set()
        catalogue = self.catalogue()
        if self._index is None:
            self._index = TextIndex((r, c) for r, cs in catalogue.items() for c in cs.values())
        fit = self._index.rank(telling)
        for remote, components in catalogue.items():
            for c in components.values():
                if c.id in seen or c.id in self.hidden:
                    continue
                text = c.words()
                by_words = bool(telling) and all(_in(w, text) for w in telling)
                if by_words or any(purpose_words.serves(c, p) for p in wanted):
                    seen.add(c.id)
                    name = c.name(language).casefold()
                    in_name = by_words and all(w in name for w in telling)
                    verified = c.verified or remote == "vilna"
                    # What the person has already comes before what they could get.
                    rank = (name != exact, c.id not in installed, c.id not in self.picks)
                    rank += (not verified,)
                    score = fit.get((remote, c.id), 0.0)
                    plain = purpose_words.strength(c, wanted)
                    hits.append((rank, not in_name, not by_words, score, plain, name, remote, c))
        hits.sort(key=lambda h: h[:6])
        apps = [self._entry(r, c, installed, language) for *_, r, c in hits[:limit]]
        result = {"apps": apps, "more": max(0, len(hits) - limit)}
        if not apps:
            result["close"] = self._close(telling, installed, language)
        return result

    def _close(self, telling: list[str], installed: set[str], language: str) -> list[dict]:
        """Apps that share some words with a request that none of them fits.

        Only for a request of two words or more (one word that found nothing has
        nothing to share), and only by words long enough to say something.
        """
        long = [w for w in telling if len(w) >= 4]
        if len(telling) < 2 or not long or self._index is None:
            return []
        found: dict[str, tuple[str, Component]] = {}
        for (remote, app_id), _ in sorted(self._index.rank(long).items(), key=lambda s: s[1]):
            if app_id not in self.hidden:
                found.setdefault(app_id, (remote, self.catalogue()[remote][app_id]))
            if len(found) == MAX_CLOSE:
                break
        return [self._entry(r, c, installed, language) for r, c in found.values()]

    def describe(self, app_id: str, remote: str | None = None, language: str = "") -> dict:
        """Everything the Sandro dialog shows before an install (ADR 0012, section 5)."""
        app_id = self._check_id(app_id)
        installed = self._installed()
        if remote is None and app_id in installed and installed[app_id].origin in ALLOWED_REMOTES:
            remote = installed[app_id].origin
        remote, c = self._remote_for(app_id, remote)
        ref = self.backend.remote_ref(remote, app_id)
        if c is None and ref is None:
            raise AppsError(f"{app_id} is not in {remote}")
        entry = (
            self._entry(remote, c, set(installed), language)
            if c is not None
            else {
                "app_id": app_id,
                "name": app_id,
                "summary": "",
                "developer": "",
                "license": "",
                "remote": remote,
                "verified": remote == "vilna",
                "pick": self.picks.get(app_id),
                "installed": app_id in installed,
            }
        )
        perms = permissions(ref.metadata) if ref else []
        entry.update(
            download_size=ref.download_size if ref else 0,
            installed_size=ref.installed_size if ref else 0,
            permissions=perms,
        )
        entry["facts"] = facts(entry)
        return entry

    def list_installed(self, language: str = "") -> dict:
        apps = []
        for i in sorted(self._installed().values(), key=lambda i: i.id):
            apps.append(
                {
                    "app_id": i.id,
                    "name": visible(i.name) or i.id,
                    "version": visible(i.version),
                    "remote": i.origin,
                    "pick": self.picks.get(i.id),
                    "installed_size": i.installed_size,
                }
            )
        return {"apps": apps}

    def install(self, app_id: str, remote: str | None = None) -> dict:
        app_id = self._check_id(app_id)
        have = self._installed().get(app_id)
        if have is not None and have.user_only:
            raise AppsError(f"{app_id} is already installed, only for you; do not install it again")
        if have is not None:
            raise AppsError(f"{app_id} is already installed; use update to get a newer version")
        remote, _c = self._remote_for(app_id, remote)
        done = self.backend.install(remote, app_id)
        return {
            "installed": app_id,
            "remote": remote,
            "commit": done.commit,
            "undo_arguments": {"action": "uninstall", "app_id": app_id},
        }

    def update(self, app_id: str | None = None) -> dict:
        installed = self._installed()
        if app_id is not None:
            app_id = self._check_id(app_id)
            if app_id not in installed:
                raise AppsError(f"{app_id} is not installed")
            if installed[app_id].user_only:
                raise AppsError(_not_ours(app_id, "update"))
            ids = [app_id]
        else:
            ids = sorted(installed)
        ids = [i for i in ids if installed[i].origin in ALLOWED_REMOTES]
        updated = self.backend.update(ids)
        # Flatpak keeps no older version to go back to: an update is undone
        # by the next one, not by Mitos.
        return {"updated": updated}

    def uninstall(self, app_id: str) -> dict:
        app_id = self._check_id(app_id)
        installed = self._installed()
        if app_id not in installed:
            raise AppsError(f"{app_id} is not installed")
        if installed[app_id].user_only:
            raise AppsError(_not_ours(app_id, "uninstall"))
        origin = installed[app_id].origin
        done = self.backend.uninstall(app_id)
        undo = {"action": "install", "app_id": app_id}
        if origin in ALLOWED_REMOTES:
            undo["remote"] = origin
        return {
            "uninstalled": app_id,
            "commit": done.commit,
            "data_kept": f"~/.var/app/{app_id}",
            "undo_arguments": undo,
        }

    def restore(self, action: str, app_id: str, remote: str | None = None) -> dict:
        """Undo an install (remove the app again) or a removal (install it again)."""
        if action == "uninstall":
            return self.uninstall(app_id)
        if action == "install":
            return self.install(app_id, remote)
        raise AppsError("action must be install or uninstall")


def facts(entry: dict) -> dict:
    """The lines of the Sandro dialog, in the order a person reads them."""
    verified = "yes" if entry["verified"] else "no: Flathub has not checked who makes it"
    if entry["remote"] == "vilna":
        verified = "a Vilna app"
    pick = f"yes ({entry['pick']})" if entry.get("pick") else "no: Vilna has not checked this app"
    lines = {
        "App": f"{plain(entry['name'], 100)} ({entry['app_id']})",
        "Developer": plain(entry["developer"]) or "not given",
        "Verified": verified,
        "In Recommended by Vilna": pick,
        "Source": entry["remote"],
        "Download": human_size(entry.get("download_size", 0)),
        "License": plain(entry["license"]) or "not given",
        "Can reach": "; ".join(entry.get("permissions") or []) or "only its own files",
    }
    if entry.get("installed"):
        # The app is already here, so the question is about removing it:
        # what it would download or reach says nothing then (seen in a VM,
        # 2026-11-14).
        del lines["Download"], lines["Can reach"]
    return lines


class MemoryBackend:
    """A computer with Flathub and Vilna set up, in memory (tests, demos)."""

    def __init__(
        self,
        catalogues: dict[str, list[Component]],
        refs: dict[tuple[str, str], RemoteRef] | None = None,
        installed: list[Installed] | None = None,
    ) -> None:
        self._catalogues = catalogues
        self._refs = refs or {}
        self._installed = {i.id: i for i in installed or []}
        self.log: list[tuple[str, ...]] = []

    def remotes(self) -> list[str]:
        return list(self._catalogues)

    def components(self, remote: str) -> list[Component]:
        return self._catalogues[remote]

    def remote_ref(self, remote: str, app_id: str) -> RemoteRef | None:
        if (remote, app_id) in self._refs:
            return self._refs[(remote, app_id)]
        if any(c.id == app_id for c in self._catalogues.get(remote, [])):
            return RemoteRef("c0ffee", 50_000_000, 150_000_000, "[Application]\n")
        return None

    def installed(self) -> list[Installed]:
        return list(self._installed.values())

    def install(self, remote: str, app_id: str) -> Installed:
        ref = self.remote_ref(remote, app_id)
        if ref is None:
            raise AppsError(f"{app_id} is not in {remote}")
        self.log.append(("install", remote, app_id))
        i = Installed(app_id, remote, ref.commit, "1.0", app_id, ref.installed_size)
        self._installed[app_id] = i
        return i

    def update(self, app_ids: list[str]) -> list[str]:
        self.log.append(("update", *app_ids))
        return []

    def uninstall(self, app_id: str) -> Installed:
        self.log.append(("uninstall", app_id))
        return self._installed.pop(app_id)
