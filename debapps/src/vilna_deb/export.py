# SPDX-License-Identifier: GPL-3.0-or-later
"""Putting a program of the container into Vilna's menu.

distrobox has ``distrobox-export``, but it finds launchers by a loose text
match (``Exec=.*name.*``) and so can export the wrong ones. Here the list
of files comes from dpkg itself (``dpkg-query -L``), the files are read
from the container as one tar archive, and only what Vilna writes is
recorded, so removing the program removes exactly that:

- launchers (``/usr/share/applications/*.desktop``) become
  ``~/.local/share/applications/vilna-deb-<id>.desktop``; every ``Exec``
  runs the command through ``distrobox-enter`` (by its full path when the
  package has it in ``/usr/bin`` or ``/usr/games``: the home, and so the
  starters in ``~/.local/bin``, is shared with the container and comes
  first in its ``PATH``), ``TryExec`` and
  ``DBusActivatable`` go (they would look on Vilna, not in the container),
  ``StartupWMClass`` keeps the window under its icon in the dock, and the
  launcher gets the action "Uninstall" (right click in the dock and the
  overview); a launcher never claims links, mail, folders or programs
  (``MimeType``), never takes a system program's icon or window class,
  keeps only the first of repeated keys, loses ``Path`` and localised
  ``Exec``/``Icon``, and a name that a program of Vilna already has ends in
  "(Debian)";
- the package's hicolor icons go to ``~/.local/share/icons/hicolor``, its
  pixmaps to ``~/.local/share/icons``, and an icon given as a path to
  ``~/.local/share/vilna-deb/icons/<package>/``;
- commands in ``/usr/bin`` and ``/usr/games`` get a small starter in
  ``~/.local/bin``, only when Vilna has no command of that name: a .deb
  never hides a command of the system. Inside the container the starter
  runs the command itself, since ``distrobox-enter`` is only on Vilna.

A file that exists and is not Vilna's is never overwritten.
"""

from __future__ import annotations

import io
import os
import re
import shlex
import shutil
import tarfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from vilna_deb.container import NAME

MAX_FILE = 32 * 1024 * 1024
MAX_ARCHIVE = 256 * 1024 * 1024
MARK = "X-Vilna-Deb-Package"
REMOVE_ACTION = "vilna-deb-remove"
BIN_MARK = "# vilna-deb starter: "

# The action's name in the 15 languages of Vilna (ADR 0009).
REMOVE_NAMES = {
    "": "Uninstall",
    "uk": "Видалити програму",
    "es": "Desinstalar",
    "pl": "Odinstaluj",
    "de": "Deinstallieren",
    "fr": "Désinstaller",
    "it": "Disinstalla",
    "ro": "Dezinstalează",
    "cs": "Odinstalovat",
    "lt": "Pašalinti programą",
    "ca": "Desinstal·la",
    "ca@valencia": "Desinstal·la",
    "gl": "Desinstalar",
    "eu": "Desinstalatu",
    "pt": "Desinstalar",
}

DESKTOP_DIR = PurePosixPath("/usr/share/applications")
ICON_DIR = PurePosixPath("/usr/share/icons/hicolor")
PIXMAP_DIR = PurePosixPath("/usr/share/pixmaps")
BIN_DIRS = (PurePosixPath("/usr/bin"), PurePosixPath("/usr/games"))
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+@-]*$")
ICON_SUFFIXES = (".png", ".svg", ".svgz", ".xpm")


@dataclass
class Exported:
    desktop: list[str] = field(default_factory=list)  # host paths of launchers
    files: list[str] = field(default_factory=list)  # every host file written
    commands: list[str] = field(default_factory=list)  # names in ~/.local/bin
    services: list[str] = field(default_factory=list)  # systemd units the package has
    visible: list[str] = field(default_factory=list)  # launchers shown in the menu


@dataclass(frozen=True)
class Places:
    data: Path  # $XDG_DATA_HOME
    bin: Path  # ~/.local/bin

    @classmethod
    def of_home(cls, env: dict[str, str] | None = None) -> Places:
        env = dict(os.environ) if env is None else env
        home = Path(env.get("HOME") or os.path.expanduser("~"))
        data = Path(env.get("XDG_DATA_HOME") or home / ".local" / "share")
        return cls(data=data, bin=home / ".local" / "bin")


# --- desktop files -----------------------------------------------------------


def parse_desktop(text: str) -> list[tuple[str, list[tuple[str, str] | str]]]:
    """Groups in order; each line is a ``(key, value)`` or kept as text."""
    groups: list[tuple[str, list[tuple[str, str] | str]]] = [("", [])]
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            groups.append((stripped[1:-1], []))
        elif "=" in line and not stripped.startswith("#"):
            key, _, value = line.partition("=")
            groups[-1][1].append((key.strip(), value.strip()))
        else:
            groups[-1][1].append(line)
    return groups


def render_desktop(groups: list[tuple[str, list[tuple[str, str] | str]]]) -> str:
    out: list[str] = []
    for name, lines in groups:
        if name:
            if out and out[-1].strip():
                out.append("")
            out.append(f"[{name}]")
        for line in lines:
            out.append(line if isinstance(line, str) else f"{line[0]}={line[1]}")
    return "\n".join(out).strip("\n") + "\n"


def _get(lines: list[tuple[str, str] | str], key: str) -> str | None:
    for line in lines:
        if not isinstance(line, str) and line[0] == key:
            return line[1]
    return None


def _set(lines: list[tuple[str, str] | str], key: str, value: str) -> None:
    for i, line in enumerate(lines):
        if not isinstance(line, str) and line[0] == key:
            lines[i] = (key, value)
            return
    lines.append((key, value))


def _drop(lines: list[tuple[str, str] | str], keys: Iterable[str]) -> None:
    keys = set(keys)
    lines[:] = [x for x in lines if isinstance(x, str) or x[0] not in keys]


# Links, mail and the files of Vilna itself stay with Vilna's own programs: a
# launcher from the container never offers to open them.
CLAIMED_TYPES = re.compile(
    r"^(?:x-scheme-handler/(?:https?|mailto|file|ftps?|sftp|smb|ssh|tel|sms)"
    r"|inode/directory|application/x-(?:executable|shellscript|desktop|sharedlib"
    r"|pie-executable|msdownload)|application/vnd\.flatpak.*|text/x-shellscript)$",
    re.IGNORECASE,
)
# Ids of the programs of the system: a launcher from the container does not
# take their icon or their place in the dock.
SYSTEM_IDS = re.compile(
    r"^(?:org\.gnome\.|org\.freedesktop\.|org\.vilna|io\.github\.stdenis1980)", re.I
)
# Marks that change the direction or hide letters in a name.
INVISIBLE = re.compile("[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
TEXT_KEYS = ("Name", "GenericName", "Comment", "Keywords", "X-GNOME-FullName")


def _base(key: str) -> str:
    return key.split("[", 1)[0]


def _first_only(lines: list[tuple[str, str] | str]) -> None:
    """The first of keys that repeat: a second ``Exec`` would run on Vilna."""
    seen: set[str] = set()
    out: list[tuple[str, str] | str] = []
    for line in lines:
        if not isinstance(line, str):
            if line[0] in seen:
                continue
            seen.add(line[0])
        out.append(line)
    lines[:] = out


def _clean_texts(lines: list[tuple[str, str] | str], taken: frozenset[str]) -> None:
    for i, line in enumerate(lines):
        if isinstance(line, str) or _base(line[0]) not in TEXT_KEYS:
            continue
        value = INVISIBLE.sub("", line[1]).strip()
        if _base(line[0]) == "Name" and value.casefold() in taken:
            value += " (Debian)"
        lines[i] = (line[0], value)


def _full_path(command: str, full: dict[str, str]) -> str:
    """The command with its first word as a full path, when the package has it."""
    head, sep, rest = command.partition(" ")
    path = full.get(head)
    return path + sep + rest if path else command


def rewrite_desktop(
    text: str,
    package: str,
    desktop_id: str,
    container: str = NAME,
    icon_path: str | None = None,
    remove_command: str = "vilna-deb remove --gui",
    taken_names: Iterable[str] = (),
    commands: Iterable[str] = (),
) -> tuple[str, bool] | None:
    """The launcher for Vilna, and whether it shows in the menu.

    None when the file is not a launcher of a program (a link, a folder, a
    broken file): nothing is exported for it. ``taken_names`` are the names
    of Vilna's own programs: a launcher with such a name says it is from Debian.
    ``commands`` are the package's files in ``/usr/bin`` and ``/usr/games``:
    an ``Exec`` that starts with one of their bare names gets the full path.
    """
    groups = parse_desktop(text)
    groups = [(n, ln) for n, ln in groups if n != f"Desktop Action {REMOVE_ACTION}"]
    entry = next((lines for name, lines in groups if name == "Desktop Entry"), None)
    if entry is None or _get(entry, "Type") != "Application" or not _get(entry, "Exec"):
        return None
    taken = frozenset(n.casefold() for n in taken_names)
    enter = f"distrobox-enter -n {shlex.quote(container)} -- "
    full = {PurePosixPath(c).name: c for c in commands}
    for name, lines in groups:
        _first_only(lines)
        lines[:] = [
            x
            for x in lines
            if isinstance(x, str) or not (x[0].startswith(("Exec[", "Icon[", "TryExec[")))
        ]
        _clean_texts(lines, taken)
        if name == "Desktop Entry" or name.startswith("Desktop Action "):
            exec_ = _get(lines, "Exec")
            if exec_:
                _set(lines, "Exec", enter + _full_path(exec_, full))
            _drop(lines, ("TryExec", "DBusActivatable", "Path"))
            icon = _get(lines, "Icon")
            if icon is not None and ("/" in icon or SYSTEM_IDS.match(icon)):
                _drop(lines, ("Icon",))
    mime = _get(entry, "MimeType")
    if mime is not None:
        kept = [m for m in mime.split(";") if m.strip() and not CLAIMED_TYPES.match(m.strip())]
        _drop(entry, ("MimeType",))
        if kept:
            _set(entry, "MimeType", ";".join(kept) + ";")
    if icon_path is not None:
        _set(entry, "Icon", icon_path)
    wm_class = _get(entry, "StartupWMClass")
    if wm_class is not None and SYSTEM_IDS.match(wm_class):
        _drop(entry, ("StartupWMClass",))
    if _get(entry, "StartupWMClass") is None:
        _set(entry, "StartupWMClass", desktop_id.removesuffix(".desktop"))
    hidden = (_get(entry, "NoDisplay") or "").lower() == "true" or (
        _get(entry, "Hidden") or ""
    ).lower() == "true"
    _set(entry, MARK, package)
    _set(entry, "X-Vilna-Deb-Container", container)
    actions = [a for a in (_get(entry, "Actions") or "").split(";") if a and a != REMOVE_ACTION]
    if actions:
        _set(entry, "Actions", ";".join(actions) + ";")
    else:
        _drop(entry, ("Actions",))
    if not hidden:
        actions.append(REMOVE_ACTION)
        _set(entry, "Actions", ";".join(actions) + ";")
        lines: list[tuple[str, str] | str] = []
        for lang, words in REMOVE_NAMES.items():
            lines.append((f"Name[{lang}]" if lang else "Name", words))
        lines.append(("Exec", f"{remove_command} {shlex.quote(package)}"))
        groups.append((f"Desktop Action {REMOVE_ACTION}", lines))
    return render_desktop(groups), not hidden


def is_ours(path: Path) -> bool:
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[: 64 * 1024]
    except OSError:
        return False
    return f"\n{MARK}=" in head or head.startswith(BIN_MARK) or f"\n{BIN_MARK}" in head


# --- the export --------------------------------------------------------------


def wanted(files: Iterable[str]) -> dict[str, list[str]]:
    """The files of a package that matter for the menu, by kind."""
    out: dict[str, list[str]] = {"desktop": [], "icons": [], "bin": [], "services": []}
    for f in files:
        p = PurePosixPath(f)
        if ".." in p.parts:
            continue
        if p.parent == DESKTOP_DIR and p.suffix == ".desktop":
            out["desktop"].append(f)
        elif (ICON_DIR in p.parents or p.parent == PIXMAP_DIR) and p.suffix in ICON_SUFFIXES:
            out["icons"].append(f)
        elif p.parent in BIN_DIRS and SAFE_NAME.match(p.name):
            out["bin"].append(f)
        elif p.suffix in (".service", ".socket", ".timer") and "systemd" in p.parts:
            out["services"].append(p.name)
    return out


def _members(data: bytes, allowed: Iterable[str]) -> dict[str, bytes]:
    """The files of the archive that were asked for, by their path."""
    allowed = set(allowed)
    out: dict[str, bytes] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            for member in tar:
                name = member.name
                while name.startswith("./"):
                    name = name[2:]
                name = "/" + name.lstrip("/")
                if name not in allowed or ".." in PurePosixPath(name).parts:
                    continue
                if not member.isfile() or member.size > MAX_FILE:
                    continue
                total += member.size
                if total > MAX_ARCHIVE:
                    break
                fh = tar.extractfile(member)
                if fh is not None:
                    out[name] = fh.read()
    except (tarfile.TarError, OSError):
        return out
    return out


def _write(path: Path, data: bytes, mode: int = 0o644) -> bool:
    """Writes ``path`` unless a file that is not ours is there."""
    exists = path.exists() or path.is_symlink()
    if exists and (path.is_symlink() or not path.is_file() or not is_ours(path)):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.vilna-deb")
    tmp.write_bytes(data)
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    return True


def _write_icon(path: Path, data: bytes, written: list[str]) -> None:
    """Icons carry no mark: only a file Vilna wrote before may be replaced."""
    if (path.exists() or path.is_symlink()) and str(path) not in written:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    written.append(str(path))


HOST_APPLICATIONS = (
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
)


def host_program_names(folders: Iterable[Path] = HOST_APPLICATIONS) -> set[str]:
    """The names, in every language, of the programs Vilna itself has."""
    names: set[str] = set()
    for folder in folders:
        try:
            paths = sorted(folder.glob("*.desktop"))[:2000]
        except OSError:
            continue
        for path in paths:
            try:
                if path.stat().st_size > 256 * 1024:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for _group, lines in parse_desktop(text)[:2]:
                for line in lines:
                    if not isinstance(line, str) and _base(line[0]) == "Name" and line[1]:
                        names.add(INVISIBLE.sub("", line[1]).strip().casefold())
    return names


def host_has_command(name: str, places: Places, which=shutil.which) -> bool:
    paths = [
        p
        for p in os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin").split(os.pathsep)
        if p and Path(p) != places.bin
    ]
    return which(name, path=os.pathsep.join(paths)) is not None


def export(
    package: str,
    files: list[str],
    read_files: Callable[[list[str]], bytes | None],
    places: Places,
    container: str = NAME,
    previous: Iterable[str] = (),
    which=shutil.which,
    system_names: Iterable[str] | None = None,
) -> Exported:
    """Writes the package's launchers, icons and commands for Vilna.

    ``read_files`` returns the given container files as a tar archive.
    ``previous`` are the files this package had before (an update): those may
    be replaced, and the ones no longer needed are removed.
    """
    kinds = wanted(files)
    result = Exported(services=sorted(set(kinds["services"])))
    taken = frozenset(host_program_names() if system_names is None else system_names)
    previous = list(previous)

    desktop_texts: dict[str, str] = {}
    absolute_icons: dict[str, str] = {}
    first = (
        _members(read_files(kinds["desktop"]) or b"", kinds["desktop"]) if kinds["desktop"] else {}
    )
    for path, data in first.items():
        text = data.decode("utf-8", "replace")
        desktop_texts[path] = text
        groups = parse_desktop(text)
        entry = next((ln for n, ln in groups if n == "Desktop Entry"), [])
        icon = _get(entry, "Icon") or ""
        if icon.startswith("/") and PurePosixPath(icon).suffix in ICON_SUFFIXES:
            absolute_icons[path] = icon

    extra = sorted(set(absolute_icons.values()))
    asked = kinds["icons"] + extra
    icons = _members(read_files(asked) or b"", asked) if asked else {}

    written: list[str] = list(previous)
    kept: list[str] = []
    icon_root = places.data / "icons"
    own_icons = places.data / "vilna-deb" / "icons" / package
    for path, data in icons.items():
        p = PurePosixPath(path)
        if ICON_DIR in p.parents:
            target = icon_root / "hicolor" / p.relative_to(ICON_DIR)
        elif p.parent == PIXMAP_DIR:
            target = icon_root / p.name
        else:
            continue
        _write_icon(Path(target), data, written)
        kept.append(str(target))
    icon_paths: dict[str, str] = {}
    for desktop, icon in absolute_icons.items():
        data = icons.get(icon)
        if data is not None:
            target = own_icons / PurePosixPath(icon).name
            _write_icon(target, data, written)
            kept.append(str(target))
            icon_paths[desktop] = str(target)

    apps = places.data / "applications"
    for path, text in sorted(desktop_texts.items()):
        desktop_id = PurePosixPath(path).name
        if not SAFE_NAME.match(desktop_id):
            continue
        made = rewrite_desktop(
            text,
            package,
            desktop_id,
            container,
            icon_paths.get(path),
            taken_names=taken,
            commands=kinds["bin"],
        )
        if made is None:
            continue
        body, shown = made
        target = apps / f"vilna-deb-{desktop_id}"
        if _write(target, body.encode("utf-8")):
            result.desktop.append(str(target))
            kept.append(str(target))
            if shown:
                result.visible.append(str(target))

    for path in sorted(kinds["bin"]):
        name = PurePosixPath(path).name
        target = places.bin / name
        ours_before = str(target) in previous
        if not ours_before and host_has_command(name, places, which):
            continue
        script = (
            f"#!/bin/sh\n{BIN_MARK}{package}\n"
            # In the container (distrobox shares the home): run it directly.
            f"if [ -e /run/.containerenv ] && [ -x {shlex.quote(path)} ]; then\n"
            f'    exec {shlex.quote(path)} "$@"\n'
            "fi\n"
            f'exec distrobox-enter -n {shlex.quote(container)} -- {shlex.quote(path)} "$@"\n'
        )
        if _write(target, script.encode("utf-8"), 0o755):
            result.commands.append(name)
            kept.append(str(target))

    for old in previous:
        if old not in kept:
            remove_file(Path(old))
    result.files = sorted(set(kept))
    return result


def remove_file(path: Path) -> None:
    """Removes a file Vilna wrote. Launchers and starters are checked once more."""
    try:
        if path.is_symlink() or not path.is_file():
            return
        if (path.suffix == ".desktop" or path.parent.name == "bin") and not is_ours(path):
            return
        path.unlink()
    except OSError:
        return
