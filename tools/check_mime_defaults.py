#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that every common file type has a default application that is in the image.

What is read (nothing else, nothing is run or written):

* ``obs/packages/vilna-flatpak-defaults/gnome-mimeapps.list``: installed as
  ``/etc/xdg/gnome-mimeapps.list``; its ``[Default Applications]`` group names
  the default application of each file type;
* ``obs/packages/vilna-branding/vilna-gnome-defaults.conf``: installed as
  ``/etc/gnome_defaults.conf`` and read by ``suse-update-mime-defaults``. A line
  ``type=app.desktop`` is a default for that type; a bare ``app.desktop`` makes
  the application preferred for the types it declares; ``!app.desktop`` makes
  it not preferred;
* ``obs/packages/vilna-flatpak-defaults/flatpaks.list`` and
  ``flatpaks-vilna.list``: the Flatpak applications first boot installs;
* ``image/packages.yaml`` (package names) and
  ``obs/packages/patterns-vilna/patterns-vilna.spec`` (its ``Requires``): the
  RPM packages of the image;
* every ``*.desktop`` file in the repository.

The common file types and the mapping from a desktop id to the package that
ships it are data below (``COMMON_TYPES`` and ``DESKTOP_PACKAGES``).

For every common type the check reports an error when:

* ``no-default``: neither defaults file names a default for the type;
* ``empty-default``: the type is listed with no application;
* ``bad-desktop-id``: the default is not a desktop file id;
* ``unknown-handler``: the desktop id is neither in the repository nor in
  ``DESKTOP_PACKAGES`` (a dangling default, or a mapping to add);
* ``handler-not-in-image``: the package that ships the desktop id is not in the
  image (not in the first-boot Flatpak lists, or not required by the pattern);
* ``handler-missing``: the desktop file of a package of the repository is not
  in the repository;
* ``handler-not-shipped``: the ``.spec`` of that package does not install the
  desktop file into ``applications``;
* ``handler-not-application``: the desktop file is not ``Type=Application`` or
  is ``Hidden=true``;
* ``handler-lacks-type``: the desktop file does not declare the type in
  ``MimeType=``;
* ``conflicting-defaults``: the two defaults files name different applications.

It reports a warning (listed, exit code unchanged unless ``--strict``) when:

* ``preferred-only``: the type has no explicit default, but an application
  preferred in ``gnome_defaults.conf`` is in the image and its desktop file in
  the repository declares the type;
* ``mimetype-not-verifiable``: the desktop file of the default comes from a
  Flatpak or an upstream package and is not in the repository, so its
  ``MimeType=`` cannot be checked offline;
* ``duplicate-default``: a type is listed twice (the first entry wins);
* ``flatpak-lists-differ``: ``image/packages.yaml`` and the first-boot lists
  name different Flatpak applications.

Only repository files are read, opened without following symbolic links and
without blocking on FIFOs. A file larger than its limit, or not UTF-8, cannot
be checked (exit code 2). Python 3.11+, standard library, no network.

The check is off unless ``VILNA_CHECK_MIME_DEFAULTS=1`` is set or ``--enable``
is given; without it the exit code is 2.

Run: VILNA_CHECK_MIME_DEFAULTS=1 python3 tools/check_mime_defaults.py [--root DIR] [--json]
Exit code: 0 all good (warnings allowed), 1 problems found, 2 wrong call,
switched off, or an input that cannot be checked.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
ENABLE_ENV = "VILNA_CHECK_MIME_DEFAULTS"

MIMEAPPS = "obs/packages/vilna-flatpak-defaults/gnome-mimeapps.list"
DEFAULTS_CONF = "obs/packages/vilna-branding/vilna-gnome-defaults.conf"
FLATHUB_LIST = "obs/packages/vilna-flatpak-defaults/flatpaks.list"
VILNA_LIST = "obs/packages/vilna-flatpak-defaults/flatpaks-vilna.list"
PACKAGES_YAML = "image/packages.yaml"
PATTERN_SPEC = "obs/packages/patterns-vilna/patterns-vilna.spec"

MAX_FILE_BYTES = 1024 * 1024
MAX_DESKTOP_FILES = 2000
MAX_WALK_ENTRIES = 200_000
MAX_LINES = 20_000
MAX_LINE = 16_384
SKIP_DIRS = frozenset({".git", ".venv", "node_modules", "__pycache__", ".ruff_cache"})

# Common file types: (MIME type, what it is). Data of this check.
COMMON_TYPES: tuple[tuple[str, str], ...] = (
    ("application/pdf", "PDF document"),
    ("application/vnd.oasis.opendocument.text", "OpenDocument text (.odt)"),
    (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "Word document (.docx)",
    ),
    ("application/msword", "Word 97-2003 document (.doc)"),
    ("application/rtf", "Rich text (.rtf)"),
    ("application/vnd.oasis.opendocument.spreadsheet", "OpenDocument spreadsheet (.ods)"),
    (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "Excel workbook (.xlsx)",
    ),
    ("application/vnd.ms-excel", "Excel 97-2003 workbook (.xls)"),
    ("text/csv", "CSV table (.csv)"),
    ("application/vnd.oasis.opendocument.presentation", "OpenDocument presentation (.odp)"),
    (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "PowerPoint presentation (.pptx)",
    ),
    ("text/plain", "plain text (.txt)"),
    ("text/markdown", "Markdown text (.md)"),
    ("application/epub+zip", "EPUB book (.epub)"),
    ("text/html", "saved web page (.html)"),
    ("application/xhtml+xml", "XHTML page (.xhtml)"),
    ("image/jpeg", "JPEG picture (.jpg)"),
    ("image/png", "PNG picture (.png)"),
    ("image/gif", "GIF picture (.gif)"),
    ("image/webp", "WebP picture (.webp)"),
    ("image/svg+xml", "SVG drawing (.svg)"),
    ("image/tiff", "TIFF picture (.tif)"),
    ("image/bmp", "BMP picture (.bmp)"),
    ("image/heif", "HEIF picture (.heif)"),
    ("audio/mpeg", "MP3 audio (.mp3)"),
    ("audio/ogg", "Ogg audio (.ogg, .oga)"),
    ("audio/flac", "FLAC audio (.flac)"),
    ("audio/x-wav", "WAV audio (.wav)"),
    ("audio/mp4", "AAC audio (.m4a)"),
    ("video/mp4", "MP4 video (.mp4)"),
    ("video/webm", "WebM video (.webm)"),
    ("video/x-matroska", "Matroska video (.mkv)"),
    ("video/quicktime", "QuickTime video (.mov)"),
    ("video/x-msvideo", "AVI video (.avi)"),
    ("application/zip", "ZIP archive (.zip)"),
    ("application/x-compressed-tar", "compressed tar archive (.tar.gz)"),
    ("application/x-7z-compressed", "7-Zip archive (.7z)"),
    ("application/vnd.rar", "RAR archive (.rar)"),
    ("application/x-tar", "tar archive (.tar)"),
    ("message/rfc822", "saved mail (.eml)"),
    ("text/calendar", "calendar file (.ics)"),
    ("text/vcard", "contact card (.vcf)"),
    ("application/vnd.debian.binary-package", "Debian package (.deb)"),
    ("x-scheme-handler/http", "web link (http)"),
    ("x-scheme-handler/https", "web link (https)"),
    ("x-scheme-handler/mailto", "mail link (mailto)"),
    ("inode/directory", "folder"),
)

# Desktop id -> where it comes from. Data of this check; the mapping is
# conservative: an id that is not here and not in the repository is reported.
#   ("flatpak", app id): a Flatpak application; in the image when first boot
#       installs it (flatpaks.list or flatpaks-vilna.list). Its desktop file is
#       not in the repository.
#   ("rpm", package, desktop path or None, spec path or None): an RPM package;
#       in the image when the vilna_base pattern requires it (or
#       image/packages.yaml lists it). A desktop path means the file is in the
#       repository and is checked.
DESKTOP_PACKAGES: dict[str, tuple[str, ...]] = {
    "io.github.stdenis1980.tintatexto.desktop": ("flatpak", "io.github.stdenis1980.tintatexto"),
    "io.github.stdenis1980.tintacalculo.desktop": ("flatpak", "io.github.stdenis1980.tintacalculo"),
    "io.github.stdenis1980.tintapresenta.desktop": (
        "flatpak",
        "io.github.stdenis1980.tintapresenta",
    ),
    "io.github.stdenis1980.tintapdf.desktop": ("flatpak", "io.github.stdenis1980.tintapdf"),
    "io.github.stdenis1980.ibercorreo.desktop": ("flatpak", "io.github.stdenis1980.ibercorreo"),
    "org.mozilla.firefox.desktop": ("flatpak", "org.mozilla.firefox"),
    "org.gnome.TextEditor.desktop": ("flatpak", "org.gnome.TextEditor"),
    "org.gnome.Loupe.desktop": ("flatpak", "org.gnome.Loupe"),
    "io.github.stdenis1980.DebApps.desktop": (
        "rpm",
        "vilna-deb",
        "debapps/data/io.github.stdenis1980.DebApps.desktop",
        "obs/packages/vilna-deb/vilna-deb.spec",
    ),
    # GNOME Files comes with the Aeon base (patterns-vilna requires nautilus).
    "org.gnome.Nautilus.desktop": ("rpm", "nautilus", None, None),
}

DESKTOP_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*\.desktop")
MIME_TYPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*/[A-Za-z0-9][A-Za-z0-9!#$&^_.+*-]*")
APP_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z_][A-Za-z0-9_-]*)+")
PACKAGE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*")

INVISIBLE = frozenset(
    "\u00ad\u034f\u061c\u180e\u200b\u200c\u200d\u200e\u200f"
    "\u202a\u202b\u202c\u202d\u202e\u2060\u2061\u2062\u2063\u2064"
    "\u2066\u2067\u2068\u2069\ufeff"
)


class InputError(Exception):
    """Input that cannot be read or parsed safely (exit code 2)."""


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    level: str  # "error" or "warning"
    rule: str
    message: str

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "line": self.line,
            "level": self.level,
            "rule": self.rule,
            "message": self.message,
        }


def show(text: object, limit: int = 80) -> str:
    """A short, escaped form of a value for a message (never raw control characters)."""
    value = text if isinstance(text, str) else repr(text)
    out = []
    for ch in value[:limit]:
        if ch.isprintable() and ch not in INVISIBLE:
            out.append(ch)
        else:
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
    return "".join(out) + ("..." if len(value) > limit else "")


# --------------------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------------------


def read_file(path: Path, label: str) -> bytes:
    """Read a regular file without following a symbolic link and without blocking."""
    try:
        info = os.lstat(path)
    except OSError as err:
        raise InputError(f"{label}: {err.strerror or err}") from None
    except ValueError:
        raise InputError(f"{label}: invalid file name") from None
    if stat.S_ISLNK(info.st_mode):
        raise InputError(f"{label}: is a symbolic link; not followed")
    if not stat.S_ISREG(info.st_mode):
        raise InputError(f"{label}: not a regular file")
    if info.st_size > MAX_FILE_BYTES:
        raise InputError(f"{label}: larger than {MAX_FILE_BYTES} bytes")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as fh:
            opened = os.fstat(fh.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise InputError(f"{label}: not a regular file")
            data = fh.read(MAX_FILE_BYTES + 1)
    except OSError as err:
        raise InputError(f"{label}: {err.strerror or err}") from None
    if len(data) > MAX_FILE_BYTES:
        raise InputError(f"{label}: larger than {MAX_FILE_BYTES} bytes")
    return data


def decode(data: bytes, label: str) -> str:
    if b"\x00" in data:
        raise InputError(f"{label}: contains a NUL byte")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as err:
        line = data[: err.start].count(b"\n") + 1
        raise InputError(f"{label}:{line}: not valid UTF-8") from None
    lines = text.split("\n")
    if len(lines) > MAX_LINES:
        raise InputError(f"{label}: more than {MAX_LINES} lines")
    for number, line in enumerate(lines, start=1):
        if len(line) > MAX_LINE:
            raise InputError(f"{label}:{number}: a line longer than {MAX_LINE} characters")
    return text


def read_text(root: Path, rel: str) -> str:
    return decode(read_file(root / rel, rel), rel)


# --------------------------------------------------------------------------------------
# Defaults files
# --------------------------------------------------------------------------------------


@dataclass
class Defaults:
    """Explicit defaults: MIME type -> (desktop ids in order, file, line)."""

    explicit: dict[str, tuple[list[str], str, int]] = field(default_factory=dict)
    preferred: list[str] = field(default_factory=list)
    not_preferred: set[str] = field(default_factory=set)
    findings: list[Finding] = field(default_factory=list)


def split_ids(value: str) -> list[str]:
    return [part.strip() for part in value.split(";") if part.strip()]


def parse_mimeapps(text: str, rel: str, defaults: Defaults) -> None:
    group = ""
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            group = line[1:-1].strip() if line.endswith("]") else line
            continue
        if group != "Default Applications" or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        mime = key.lower()
        if not MIME_TYPE.fullmatch(mime):
            defaults.findings.append(
                Finding(rel, number, "warning", "bad-mime-type", f"{show(key)} is not a MIME type")
            )
            continue
        if mime in defaults.explicit:
            first = defaults.explicit[mime]
            defaults.findings.append(
                Finding(
                    rel,
                    number,
                    "warning",
                    "duplicate-default",
                    f"{mime} is already set on line {first[2]} of {first[1]}; the first wins",
                )
            )
            continue
        defaults.explicit[mime] = (split_ids(value), rel, number)


def parse_defaults_conf(text: str, rel: str, defaults: Defaults) -> None:
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            key, value = (part.strip() for part in line.split("=", 1))
            mime = key.lower()
            if not MIME_TYPE.fullmatch(mime):
                defaults.findings.append(
                    Finding(
                        rel, number, "warning", "bad-mime-type", f"{show(key)} is not a MIME type"
                    )
                )
                continue
            ids = split_ids(value)
            if mime in defaults.explicit:
                first = defaults.explicit[mime]
                same = first[0][:1] == ids[:1]
                defaults.findings.append(
                    Finding(
                        rel,
                        number,
                        "warning" if same else "error",
                        "duplicate-default" if same else "conflicting-defaults",
                        f"{mime}: {show(', '.join(ids) or 'nothing')} here, "
                        f"{show(', '.join(first[0]) or 'nothing')} on line {first[2]} "
                        f"of {first[1]}",
                    )
                )
                continue
            defaults.explicit[mime] = (ids, rel, number)
            continue
        if line.startswith("!"):
            defaults.not_preferred.add(line[1:].strip())
        elif DESKTOP_ID.fullmatch(line):
            defaults.preferred.append(line)
        else:
            defaults.findings.append(
                Finding(
                    rel,
                    number,
                    "warning",
                    "bad-defaults-line",
                    f"{show(line)} is neither a desktop id nor a 'type=desktop id' line",
                )
            )


# --------------------------------------------------------------------------------------
# What the image has
# --------------------------------------------------------------------------------------


def parse_list(text: str) -> set[str]:
    ids: set[str] = set()
    for raw in text.splitlines():
        for word in raw.split("#", 1)[0].split():
            if APP_ID.fullmatch(word):
                ids.add(word)
    return ids


def parse_packages_yaml(text: str) -> tuple[set[str], set[str]]:
    """(RPM package names, Flatpak ids of flatpak_defaults) from image/packages.yaml."""
    rpms: set[str] = set()
    flatpaks: set[str] = set()
    section = ""
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip():
            continue
        if not line[0].isspace() and line.endswith(":"):
            section = line[:-1].strip()
            continue
        stripped = line.strip()
        match = re.match(r"-\s*\{\s*name:\s*([^,}\s]+)", stripped)
        if match and PACKAGE_NAME.fullmatch(match.group(1)):
            rpms.add(match.group(1))
            continue
        if section == "flatpak_defaults" and stripped.startswith("- "):
            word = stripped[2:].strip()
            if APP_ID.fullmatch(word):
                flatpaks.add(word)
    return rpms, flatpaks


def parse_pattern_spec(text: str) -> set[str]:
    names: set[str] = set()
    for raw in text.splitlines():
        match = re.match(r"\s*Requires\s*:\s*(\S+)", raw)
        if match and PACKAGE_NAME.fullmatch(match.group(1)):
            names.add(match.group(1))
    return names


@dataclass
class DesktopFile:
    rel: str
    kind: str
    hidden: bool
    mimes: set[str]


def parse_desktop(text: str, rel: str) -> DesktopFile:
    group = ""
    kind = ""
    hidden = False
    mimes: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            group = line[1:-1].strip()
            continue
        if group != "Desktop Entry" or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key == "Type":
            kind = value
        elif key == "Hidden":
            hidden = value.lower() == "true"
        elif key == "MimeType":
            mimes.update(part.strip().lower() for part in value.split(";") if part.strip())
    return DesktopFile(rel, kind, hidden, mimes)


def find_desktop_files(root: Path) -> dict[str, list[str]]:
    """Desktop file name -> repository paths (relative, sorted). Symbolic links are skipped."""
    found: dict[str, list[str]] = {}
    seen = 0
    count = 0

    def fail(err: OSError) -> None:
        raise InputError(f"cannot list the root: {err.strerror or err}")

    for folder, dirs, files in os.walk(root, onerror=fail, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        seen += len(dirs) + len(files)
        if seen > MAX_WALK_ENTRIES:
            raise InputError(f"more than {MAX_WALK_ENTRIES} files under the root")
        for name in sorted(files):
            if not name.endswith(".desktop"):
                continue
            path = Path(folder) / name
            try:
                if not stat.S_ISREG(os.lstat(path).st_mode):
                    continue
            except OSError:
                continue
            count += 1
            if count > MAX_DESKTOP_FILES:
                raise InputError(f"more than {MAX_DESKTOP_FILES} desktop files under the root")
            found.setdefault(name, []).append(path.relative_to(root).as_posix())
    return found


# --------------------------------------------------------------------------------------
# Checking
# --------------------------------------------------------------------------------------


@dataclass
class Image:
    root: Path
    flatpaks: set[str]
    rpms: set[str]
    desktops: dict[str, list[str]]
    preferred: list[str]
    cache: dict[str, DesktopFile] = field(default_factory=dict)
    specs: dict[str, str] = field(default_factory=dict)

    def desktop(self, rel: str) -> DesktopFile:
        if rel not in self.cache:
            self.cache[rel] = parse_desktop(read_text(self.root, rel), rel)
        return self.cache[rel]

    def spec_ships(self, spec: str, desktop_id: str) -> bool:
        if spec not in self.specs:
            self.specs[spec] = read_text(self.root, spec)
        target = re.compile(r"applications/" + re.escape(desktop_id) + r"(?:\s|$)")
        for raw in self.specs[spec].splitlines():
            line = raw.strip()
            if line.startswith("#"):
                continue
            installs = line.startswith("install ") and "applications" in line
            listed = "%{_datadir}/applications/" in line or "%_datadir/applications/" in line
            if (installs or listed) and target.search(line):
                return True
        return False


@dataclass(frozen=True)
class Handler:
    known: bool
    in_image: bool
    where: str  # human description of the package
    desktop: str | None  # repository path of the desktop file, if any
    problem: tuple[str, str] | None = None  # (rule, message) when not usable


def resolve(desktop_id: str, image: Image) -> Handler:
    mapping = DESKTOP_PACKAGES.get(desktop_id)
    in_repo = image.desktops.get(desktop_id, [])
    if mapping is None:
        if not in_repo:
            return Handler(False, False, "", None)
        return Handler(
            True,
            False,
            "",
            in_repo[0],
            (
                "unknown-handler",
                f"{desktop_id} is in the repository ({in_repo[0]}) but DESKTOP_PACKAGES does "
                "not say which package ships it",
            ),
        )
    if mapping[0] == "flatpak":
        app = mapping[1]
        if app not in image.flatpaks:
            return Handler(
                True,
                False,
                f"Flatpak {app}",
                None,
                (
                    "handler-not-in-image",
                    f"{desktop_id} comes from the Flatpak {app}, which first boot does not install",
                ),
            )
        return Handler(True, True, f"Flatpak {app}", in_repo[0] if in_repo else None)
    package = mapping[1]
    desktop_path = mapping[2] if len(mapping) > 2 else None
    spec = mapping[3] if len(mapping) > 3 else None
    if package not in image.rpms:
        return Handler(
            True,
            False,
            f"RPM {package}",
            None,
            (
                "handler-not-in-image",
                f"{desktop_id} comes from the package {package}, which the image does not have",
            ),
        )
    if desktop_path is None:
        return Handler(True, True, f"RPM {package}", in_repo[0] if in_repo else None)
    if desktop_path not in in_repo:
        return Handler(
            True,
            True,
            f"RPM {package}",
            None,
            ("handler-missing", f"{desktop_id}: {desktop_path} is not in the repository"),
        )
    if spec is not None and not image.spec_ships(spec, desktop_id):
        return Handler(
            True,
            True,
            f"RPM {package}",
            desktop_path,
            (
                "handler-not-shipped",
                f"{desktop_id}: {spec} does not install {desktop_path} into applications",
            ),
        )
    return Handler(True, True, f"RPM {package}", desktop_path)


def declares(desktop: DesktopFile, mime: str) -> bool:
    if mime in desktop.mimes:
        return True
    top = mime.split("/", 1)[0]
    return f"{top}/*" in desktop.mimes


def preferred_for(mime: str, image: Image) -> str | None:
    """A preferred application in the image whose desktop file in the repo declares the type."""
    for desktop_id in image.preferred:
        handler = resolve(desktop_id, image)
        if not handler.known or not handler.in_image or handler.problem is not None:
            continue
        if handler.desktop is None:
            # Not in the repository: nothing here shows which types it declares.
            continue
        desktop = image.desktop(handler.desktop)
        if desktop.kind == "Application" and not desktop.hidden and declares(desktop, mime):
            return desktop_id
    return None


def check(root: Path) -> tuple[list[Finding], list[dict[str, object]]]:
    defaults = Defaults()
    parse_mimeapps(read_text(root, MIMEAPPS), MIMEAPPS, defaults)
    parse_defaults_conf(read_text(root, DEFAULTS_CONF), DEFAULTS_CONF, defaults)
    flathub = parse_list(read_text(root, FLATHUB_LIST))
    vilna = parse_list(read_text(root, VILNA_LIST))
    yaml_rpms, yaml_flatpaks = parse_packages_yaml(read_text(root, PACKAGES_YAML))
    pattern = parse_pattern_spec(read_text(root, PATTERN_SPEC))
    image = Image(
        root=root,
        flatpaks=flathub | vilna,
        rpms=yaml_rpms | pattern,
        desktops=find_desktop_files(root),
        preferred=[p for p in defaults.preferred if p not in defaults.not_preferred],
    )
    findings = list(defaults.findings)
    installed = flathub | vilna
    if yaml_flatpaks and yaml_flatpaks != installed:
        only_yaml = sorted(yaml_flatpaks - installed)
        only_lists = sorted(installed - yaml_flatpaks)
        findings.append(
            Finding(
                PACKAGES_YAML,
                0,
                "warning",
                "flatpak-lists-differ",
                "flatpak_defaults and the first-boot lists differ: only in packages.yaml: "
                f"{show(', '.join(only_yaml) or '-')}; only in the lists: "
                f"{show(', '.join(only_lists) or '-')}",
            )
        )

    rows: list[dict[str, object]] = []
    for mime, label in COMMON_TYPES:
        row: dict[str, object] = {"type": mime, "label": label, "handler": None, "status": "ok"}
        rows.append(row)
        entry = defaults.explicit.get(mime)
        if entry is None:
            preferred = preferred_for(mime, image)
            if preferred:
                row["status"] = "preferred-only"
                row["handler"] = preferred
                findings.append(
                    Finding(
                        MIMEAPPS,
                        0,
                        "warning",
                        "preferred-only",
                        f"{mime} ({label}) has no explicit default; {preferred} is preferred in "
                        f"{DEFAULTS_CONF} and is in the image",
                    )
                )
            else:
                row["status"] = "no-default"
                findings.append(
                    Finding(
                        MIMEAPPS,
                        0,
                        "error",
                        "no-default",
                        f"{mime} ({label}) has no default application",
                    )
                )
            continue
        ids, rel, number = entry
        if not ids:
            row["status"] = "empty-default"
            findings.append(
                Finding(rel, number, "error", "empty-default", f"{mime} ({label}) names no handler")
            )
            continue
        desktop_id = ids[0]
        row["handler"] = desktop_id
        if not DESKTOP_ID.fullmatch(desktop_id):
            row["status"] = "bad-desktop-id"
            findings.append(
                Finding(
                    rel,
                    number,
                    "error",
                    "bad-desktop-id",
                    f"{mime} ({label}): {show(desktop_id)} is not a desktop file id",
                )
            )
            continue
        handler = resolve(desktop_id, image)
        problem = handler.problem
        if not handler.known:
            problem = (
                "unknown-handler",
                f"{show(desktop_id)} is not in the repository and DESKTOP_PACKAGES does not "
                "map it to a package (dangling default?)",
            )
        if problem is not None:
            rule, message = problem
            row["status"] = rule
            findings.append(Finding(rel, number, "error", rule, f"{mime} ({label}): {message}"))
            continue
        if handler.desktop is None:
            row["status"] = "ok-unverified"
            findings.append(
                Finding(
                    rel,
                    number,
                    "warning",
                    "mimetype-not-verifiable",
                    f"{mime} ({label}): {desktop_id} ({handler.where}) is in the image, but its "
                    "desktop file is not in the repository; MimeType= not checked",
                )
            )
            continue
        desktop = image.desktop(handler.desktop)
        if desktop.kind != "Application" or desktop.hidden:
            row["status"] = "handler-not-application"
            why = "Hidden=true" if desktop.hidden else f"Type={show(desktop.kind) or 'missing'}"
            findings.append(
                Finding(
                    rel,
                    number,
                    "error",
                    "handler-not-application",
                    f"{mime} ({label}): {handler.desktop} is not a visible application ({why})",
                )
            )
            continue
        if not declares(desktop, mime):
            row["status"] = "handler-lacks-type"
            findings.append(
                Finding(
                    rel,
                    number,
                    "error",
                    "handler-lacks-type",
                    f"{mime} ({label}): {handler.desktop} does not declare it in MimeType=",
                )
            )
    return findings, rows


# --------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_mime_defaults.py",
        description="Check that every common file type has a default application in the image.",
    )
    parser.add_argument("--enable", action="store_true", help=f"run the check (or {ENABLE_ENV}=1)")
    parser.add_argument(
        "--root", default=None, help="repository root (default: the repo of this file)"
    )
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument(
        "--strict", action="store_true", help="warnings make the exit code 1 as well"
    )
    return parser


def emit_error(message: str, as_json: bool) -> int:
    message = show(message, 400)
    if as_json:
        print(json.dumps({"ok": False, "exit_code": 2, "error": message}, ensure_ascii=False))
    print(f"check_mime_defaults: {message}", file=sys.stderr)
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(None if argv is None else list(argv))
    except SystemExit as err:
        return 0 if err.code in (0, None) else 2
    as_json = bool(args.json)
    enabled = args.enable or os.environ.get(ENABLE_ENV) == "1"
    if not enabled:
        return emit_error(
            f"check_mime_defaults is off: set {ENABLE_ENV}=1 or pass --enable", as_json
        )
    if args.root is not None and (not args.root or "\0" in args.root or len(args.root) > 4096):
        return emit_error("--root needs a usable folder name", as_json)
    root = Path(args.root) if args.root else ROOT
    try:
        if not stat.S_ISDIR(os.stat(root).st_mode):
            return emit_error(f"{show(str(root), 300)}: not a folder", as_json)
        findings, rows = check(root)
    except InputError as err:
        return emit_error(str(err), as_json)
    except (OSError, ValueError, RecursionError, MemoryError) as err:
        return emit_error(f"cannot be checked ({type(err).__name__})", as_json)

    findings.sort(key=lambda f: (f.level != "error", f.rule, f.path, f.line, f.message))
    errors = sum(f.level == "error" for f in findings)
    warnings = len(findings) - errors
    code = 1 if errors or (args.strict and warnings) else 0
    if as_json:
        print(
            json.dumps(
                {
                    "ok": code == 0,
                    "exit_code": code,
                    "types": len(rows),
                    "errors": errors,
                    "warnings": warnings,
                    "results": rows,
                    "findings": [f.as_dict() for f in findings],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        for f in findings:
            where = f"{f.path}:{f.line}" if f.line else f.path
            print(f"{where}: {f.level}: {f.rule}: {f.message}")
        good = sum(r["status"] in ("ok", "ok-unverified", "preferred-only") for r in rows)
        print(
            f"check_mime_defaults: {len(rows)} common types checked, {good} with a default "
            f"in the image, {errors} errors, {warnings} warnings"
        )
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
