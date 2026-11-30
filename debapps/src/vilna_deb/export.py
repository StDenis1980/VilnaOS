# SPDX-License-Identifier: GPL-3.0-or-later
"""Putting a program of the container into Vilna's menu.

distrobox has ``distrobox-export``, but it finds launchers by a loose text
match (``Exec=.*name.*``) and so can export the wrong ones. Here the list
of files comes from dpkg itself (``dpkg-query -L``), the files are read
from the container as one tar archive, and only what Vilna writes is
recorded, so removing the program removes exactly that:

- launchers (``/usr/share/applications/*.desktop``) become
  ``~/.local/share/applications/vilna-deb-<id>.desktop``; every ``Exec``
  runs the command through ``distrobox-enter``, ``TryExec`` and
  ``DBusActivatable`` go (they would look on Vilna, not in the container),
  ``StartupWMClass`` keeps the window under its icon in the dock, and the
  launcher gets the action "Uninstall" (right click in the dock and the
  overview);
- the package's hicolor icons go to ``~/.local/share/icons/hicolor``, its
  pixmaps to ``~/.local/share/icons``, and an icon given as a path to
  ``~/.local/share/vilna-deb/icons/<package>/``;
- commands in ``/usr/bin`` and ``/usr/games`` get a small starter in
  ``~/.local/bin``, only when Vilna has no command of that name: a .deb
  never hides a command of the system.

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


def rewrite_desktop(
    text: str,
    package: str,
    desktop_id: str,
    container: str = NAME,
    icon_path: str | None = None,
    remove_command: str = "vilna-deb remove --gui",
) -> tuple[str, bool] | None:
    """The launcher for Vilna, and whether it shows in the menu.

    None when the file is not a launcher of a program (a link, a folder, a
    broken file): nothing is exported for it.
    """
    groups = parse_desktop(text)
    entry = next((lines for name, lines in groups if name == "Desktop Entry"), None)
    if entry is None or _get(entry, "Type") != "Application" or not _get(entry, "Exec"):
        return None
    enter = f"distrobox-enter -n {shlex.quote(container)} -- "
    for name, lines in groups:
        if name == "Desktop Entry" or name.startswith("Desktop Action "):
            exec_ = _get(lines, "Exec")
            if exec_:
                _set(lines, "Exec", enter + exec_)
            _drop(lines, ("TryExec", "DBusActivatable"))
    if icon_path is not None:
        _set(entry, "Icon", icon_path)
    if _get(entry, "StartupWMClass") is None:
        _set(entry, "StartupWMClass", desktop_id.removesuffix(".desktop"))
    hidden = (_get(entry, "NoDisplay") or "").lower() == "true" or (
        _get(entry, "Hidden") or ""
    ).lower() == "true"
    _set(entry, MARK, package)
    _set(entry, "X-Vilna-Deb-Container", container)
    if not hidden:
        actions = [a for a in (_get(entry, "Actions") or "").split(";") if a]
        if REMOVE_ACTION not in actions:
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
) -> Exported:
    """Writes the package's launchers, icons and commands for Vilna.

    ``read_files`` returns the given container files as a tar archive.
    ``previous`` are the files this package had before (an update): those may
    be replaced, and the ones no longer needed are removed.
    """
    kinds = wanted(files)
    result = Exported(services=sorted(set(kinds["services"])))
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
        made = rewrite_desktop(text, package, desktop_id, container, icon_paths.get(path))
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
