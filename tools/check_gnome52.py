#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Look for APIs of GNOME Shell extensions that GNOME 51 removed or deprecated,
and for signs that an extension is not ready for GNOME 52.

Every rule has a source URL. A rule is ``confirmed`` when an official porting
guide or release note says the API was removed or deprecated, and ``watch``
when it only says the API "will be removed in future releases" or when the
rule is about GNOME 52, whose porting guide does not exist yet (checked
2026-12-25: https://gjs.guide/extensions/upgrading/gnome-shell-52.html is the
front page of gjs.guide). Confirmed removals are errors; confirmed
deprecations that still work and watch rules are warnings.

JavaScript is read by a small scanner that blanks comments, the text of
strings and regular expressions (line breaks stay), so a name in a comment or
in a string is not reported. Code inside the substitutions of template
literals is kept. Import specifiers and the names of connected signals are
read from the string literals.

The check is off unless ``VILNA_CHECK_GNOME52=1`` or ``--enable`` is given.
Files are opened without following symbolic links and without blocking on
FIFOs; symbolic links, FIFOs, sockets, devices, files that are not UTF-8 and
files with NUL bytes are refused. Nothing is written and nothing is read from
the network.

Without ``--path`` every folder of the repository that holds a
``metadata.json`` of an extension (its folder has an ``extension.js``, or the
file has ``uuid`` or ``shell-version``) is checked: its ``metadata.json`` and
every ``*.js`` below it.

Exit code: 0 no errors (warnings allowed), 1 errors (or warnings with
``--strict``), 2 the check is off, wrong arguments or input that cannot be
read safely.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from gettext import gettext as _
from pathlib import Path

sys.dont_write_bytecode = True

FLAG = "VILNA_CHECK_GNOME52"
ENABLE_ENV = FLAG  # tools/test_hostile_checks.py turns the tool on by this name
DEFAULT_MAX_BYTES = 2_000_000
DEFAULT_MAX_FILES = 5_000
MAX_DEPTH = 64
SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv"})

GJS_GUIDE = "https://gjs.guide/extensions/upgrading/gnome-shell-{}.html"
MUTTER_NEWS = "https://gitlab.gnome.org/GNOME/mutter/-/raw/main/NEWS"
GJS_NEWS = "https://gitlab.gnome.org/GNOME/gjs/-/raw/master/NEWS"


class InputError(Exception):
    """Input that cannot be read safely (exit code 2)."""


@dataclass(frozen=True)
class Rule:
    id: str
    level: str  # "error" or "warning"
    status: str  # "confirmed" or "watch"
    target: str  # GNOME version the rule is about
    summary: str
    source: str
    kind: str  # "code", "import", "string" or "metadata"
    pattern: str = ""
    note: str = ""


RULES: tuple[Rule, ...] = (
    Rule(
        "st-vertical-removed",
        "error",
        "confirmed",
        "51",
        "the 'vertical' property of St widgets was removed in GNOME Shell 51 "
        "(deprecated in 48); use 'orientation' with Clutter.Orientation",
        GJS_GUIDE.format(51),
        "code",
        r"(?:\.\s*vertical\b(?!\s*\()|(?<![.\w$])vertical\s*:(?!:))",
        "an extension that also supports Shell 46 or 47 may name 'vertical' on purpose, "
        "behind a check of the running Shell",
    ),
    Rule(
        "glsl-effect-removed",
        "error",
        "confirmed",
        "51",
        "Shell.GLSLEffect was removed in GNOME Shell 51; use Clutter.ShaderEffect",
        GJS_GUIDE.format(51),
        "code",
        r"\bGLSLEffect\b",
    ),
    Rule(
        "clutter-default-backend-removed",
        "error",
        "confirmed",
        "51",
        "Clutter.get_default_backend() was removed in GNOME 51; use "
        "global.stage.context.get_backend() or actor.get_context().get_backend()",
        GJS_GUIDE.format(51),
        "code",
        r"\bget_default_backend\b",
        "a feature test such as 'Clutter.get_default_backend ? ... : ...' names it on purpose",
    ),
    Rule(
        "pointer-watcher-removed",
        "error",
        "confirmed",
        "51",
        "ui/pointerWatcher.js was removed in GNOME Shell 51; use "
        "global.backend.get_cursor_tracker()",
        GJS_GUIDE.format(51),
        "import",
        r"(?:^|/)ui/pointerWatcher\.js$",
    ),
    Rule(
        "async-disable",
        "error",
        "confirmed",
        "51",
        "GNOME Shell 51 throws an error when disable() of an extension is async",
        GJS_GUIDE.format(51),
        "code",
        r"(?:\basync\s+disable\s*\(|\bdisable\s*[:=]\s*async\b)",
    ),
    Rule(
        "cogl-program-removed",
        "error",
        "confirmed",
        "51",
        "the CoglProgram/Shader API was removed in Mutter 51 (GNOME 51)",
        MUTTER_NEWS,
        "code",
        r"\bCogl\s*\.\s*(?:Program|Shader)\b",
    ),
    Rule(
        "meta-rectangle-removed",
        "error",
        "confirmed",
        "49",
        "Meta.Rectangle was removed in GNOME 49; use Mtk.Rectangle",
        GJS_GUIDE.format(49),
        "code",
        r"\bMeta\s*\.\s*Rectangle\b",
    ),
    Rule(
        "app-menu-button-removed",
        "error",
        "confirmed",
        "49",
        "AppMenuButton was removed from ui/panel.js in GNOME Shell 49",
        GJS_GUIDE.format(49),
        "code",
        r"\bAppMenuButton\b",
    ),
    Rule(
        "dnd-switch-removed",
        "error",
        "confirmed",
        "49",
        "DoNotDisturbSwitch of ui/calendar.js was removed in GNOME Shell 49; "
        "use DoNotDisturbToggle of ui/status/doNotDisturb.js",
        GJS_GUIDE.format(49),
        "code",
        r"\bDoNotDisturbSwitch\b",
    ),
    Rule(
        "clutter-image-removed",
        "error",
        "confirmed",
        "48",
        "Clutter.Image was removed in GNOME 48; use St.ImageContent",
        GJS_GUIDE.format(48),
        "code",
        r"\bClutter\s*\.\s*Image\b",
    ),
    Rule(
        "meta-display-functions-moved",
        "error",
        "confirmed",
        "48",
        "Meta functions for the display were moved to Meta.Compositor or removed in GNOME 48",
        GJS_GUIDE.format(48),
        "code",
        r"\bMeta\s*\.\s*(?:disable_unredirect_for_display|enable_unredirect_for_display|"
        r"get_top_window_group_for_display|get_window_actors|get_window_group_for_display|"
        r"get_clutter_debug_flags|add_clutter_debug_flags|remove_clutter_debug_flags)\b"
        r"|\bMeta\s*\.\s*CursorTracker\s*\.\s*get_for_display\b",
    ),
    Rule(
        "clutter-color-removed",
        "error",
        "confirmed",
        "47",
        "Clutter.Color was removed in GNOME 47; use Cogl.Color",
        GJS_GUIDE.format(47),
        "code",
        r"\bClutter\s*\.\s*Color\b",
    ),
    Rule(
        "clutter-container-removed",
        "error",
        "confirmed",
        "46",
        "Clutter.Container was removed in GNOME 46; use Clutter.Actor add_child()/remove_child()",
        GJS_GUIDE.format(46),
        "code",
        r"\bClutter\s*\.\s*Container\b",
    ),
    Rule(
        "legacy-imports-removed",
        "error",
        "confirmed",
        "45",
        "the legacy imports.* syntax stopped working with the ESM modules of GNOME 45; "
        "use import with gi:// or resource:/// specifiers",
        GJS_GUIDE.format(45),
        "code",
        r"(?<![.\w$])imports\s*\.\s*(?:gi|ui|misc|lang|byteArray|mainloop|tweener|signals|"
        r"searchPath)\b",
    ),
    Rule(
        "button-mask-renamed",
        "warning",
        "confirmed",
        "51",
        "St.ButtonMask.ONE/TWO/THREE are deprecated since GNOME Shell 51 "
        "(use PRIMARY/MIDDLE/SECONDARY); they still work",
        GJS_GUIDE.format(51),
        "code",
        r"\bButtonMask\s*\.\s*(?:ONE|TWO|THREE)\b",
    ),
    Rule(
        "make-proxy-wrapper-call",
        "warning",
        "confirmed",
        "51",
        "Gio.DBus.makeProxyWrapper() returns a class since GJS of GNOME 51; calling it "
        "without 'new' prints a deprecation warning",
        GJS_NEWS,
        "code",
        r"\bmakeProxyWrapper\s*\(",
    ),
    Rule(
        "event-signals-deprecated",
        "warning",
        "watch",
        "51",
        "connecting event signals such as 'key-press-event' directly to an actor is "
        "deprecated since GNOME 51 and will be removed in a future release; use event "
        "controllers (Clutter.ClickGesture, Clutter.KeyController, ...)",
        GJS_GUIDE.format(51),
        "string",
        r"^(?:captured-event|(?:key-press|key-release|button-press|button-release|motion|"
        r"scroll|enter|leave|touch)-event)$",
    ),
    Rule(
        "popup-animation-argument",
        "warning",
        "watch",
        "51",
        "PopupMenu open()/close() take a parameters object since GNOME Shell 51 "
        "({animate: false}); an old boolean or PopupAnimation argument is ignored",
        GJS_GUIDE.format(51),
        "code",
        r"\bPopupAnimation\b|\.\s*(?:open|close)\s*\(\s*(?:true|false)\s*\)",
        "open(true)/close(true) is also used by other classes, so check the receiver",
    ),
    Rule(
        "shell-version-51",
        "warning",
        "confirmed",
        "51",
        "shell-version does not list '51': GNOME Shell loads an extension only when "
        "shell-version names its major version",
        GJS_GUIDE.format(45),
        "metadata",
    ),
    Rule(
        "shell-version-52",
        "warning",
        "watch",
        "52",
        "shell-version does not list '52': provisional readiness for GNOME 52, whose "
        "porting guide is not published yet",
        "https://release.gnome.org/calendar/",
        "metadata",
    ),
)
RULE_BY_ID = {rule.id: rule for rule in RULES}


@dataclass
class Finding:
    path: str
    line: int
    rule: Rule
    text: str

    @property
    def level(self) -> str:
        return self.rule.level


# --- JavaScript scanner ------------------------------------------------------


@dataclass
class Scanned:
    code: str  # comments, string text and regex text blanked
    strings: list[tuple[int, str]] = field(default_factory=list)  # (offset of the quote, value)
    calls: list[tuple[int, str]] = field(default_factory=list)  # first string argument of .connect(


_REGEX_BEFORE_WORDS = frozenset(
    {
        "return",
        "typeof",
        "instanceof",
        "in",
        "of",
        "new",
        "delete",
        "void",
        "throw",
        "case",
        "do",
        "else",
        "yield",
        "await",
    }
)
_REGEX_BEFORE_CHARS = frozenset("(,=:[!&|?{};+-*%<>~^")


def _blank(chars: list[str], start: int, end: int) -> None:
    for i in range(start, min(end, len(chars))):
        if chars[i] not in "\n\r":
            chars[i] = " "


def scan_js(text: str) -> Scanned:
    """Split JavaScript into code, strings and comments without executing it."""
    chars = list(text)
    n = len(text)
    strings: list[tuple[int, str]] = []
    # one entry per open template substitution: brace depth inside the substitution
    template_depth: list[int] = []
    i = 0
    last_sig = ""  # last significant code character
    last_word = ""

    def regex_allowed() -> bool:
        if last_sig == "":
            return True
        if last_word:
            return last_word in _REGEX_BEFORE_WORDS
        if last_sig in ")]":
            return False
        return last_sig in _REGEX_BEFORE_CHARS

    def read_string(start: int, quote: str) -> int:
        j = start + 1
        value: list[str] = []
        while j < n and text[j] != quote:
            if text[j] == "\\":
                value.append(text[j + 1 : j + 2])
                j += 2
                continue
            if text[j] == "\n":
                break
            value.append(text[j])
            j += 1
        closed = j < n and text[j] == quote
        end = j + 1 if closed else j
        strings.append((start, "".join(value)))
        _blank(chars, start + 1, j)
        return end

    def read_template(start: int) -> int:
        """Blank template text from ``start`` until the closing backtick or a substitution."""
        j = start
        while j < n:
            c = text[j]
            if c == "\\":
                _blank(chars, j, j + 2)
                j += 2
                continue
            if c == "`":
                return j + 1
            if c == "$" and j + 1 < n and text[j + 1] == "{":
                template_depth.append(0)
                return j + 2
            if c not in "\n\r":
                chars[j] = " "
            j += 1
        return n

    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            j = text.find("\n", i)
            j = n if j < 0 else j
            _blank(chars, i, j)
            i = j
            continue
        if c == "/" and nxt == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            _blank(chars, i, j)
            i = j
            continue
        if c in "'\"":
            i = read_string(i, c)
            last_sig, last_word = c, ""
            continue
        if c == "`":
            i = read_template(i + 1)
            last_sig, last_word = "`", ""
            continue
        if c == "}" and template_depth and template_depth[-1] == 0:
            template_depth.pop()
            i = read_template(i + 1)
            last_sig, last_word = "`", ""
            continue
        if c == "/" and regex_allowed():
            j = i + 1
            in_class = False
            closed = False
            while j < n and text[j] not in "\n\r":
                d = text[j]
                if d == "\\":
                    j += 2
                    continue
                if d == "[":
                    in_class = True
                elif d == "]":
                    in_class = False
                elif d == "/" and not in_class:
                    closed = True
                    break
                j += 1
            if closed:
                _blank(chars, i + 1, j)
                j += 1
                while j < n and text[j].isalpha():
                    chars[j] = " "
                    j += 1
                i = j
                last_sig, last_word = "/", ""
                continue
        if c == "{":
            if template_depth:
                template_depth[-1] += 1
        elif c == "}" and template_depth:
            template_depth[-1] -= 1
        if not c.isspace():
            last_sig = c
            if c.isalnum() or c in "_$":
                j = i
                while j < n and (text[j].isalnum() or text[j] in "_$"):
                    j += 1
                last_word = text[i:j]
                i = j
                continue
            last_word = ""
        i += 1
    code = "".join(chars)
    return Scanned(code, strings, _connect_strings(text, code, strings))


_CONNECT = re.compile(r"\.\s*connect(?:Object)?\s*\(")


def _connect_strings(text: str, code: str, strings: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """String literals that are the first argument of ``.connect(``."""
    found = []
    by_start = dict(strings)
    for m in _CONNECT.finditer(code):
        j = m.end()
        while j < len(code) and code[j].isspace():
            j += 1
        if j in by_start and text[j] in "'\"":
            found.append((j, by_start[j]))
    return found


_IMPORT = re.compile(r"(?<![.\w$])(?:import|export)\b")
_STATEMENT_START = frozenset(
    {"import", "export", "const", "let", "var", "function", "class", "async"}
)


def import_strings(text: str, scanned: Scanned) -> list[tuple[int, str]]:
    """String literals that are module specifiers of import/export or import()."""
    result = []
    by_start = dict(scanned.strings)
    code = scanned.code
    for m in _IMPORT.finditer(code):
        j = m.end()
        limit = min(len(code), j + 4000)
        while j < limit:
            c = code[j]
            if c == ";":
                break
            if j in by_start and text[j] in "'\"":
                result.append((j, by_start[j]))
                break
            # a statement without a specifier ends at the next declaration
            if c.isalpha() and j > 0 and code[j - 1] in "\n\r":
                word = re.match(r"[A-Za-z]+", code[j:])
                if word and word.group(0) in _STATEMENT_START:
                    break
            j += 1
    return result


def line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


# --- files -------------------------------------------------------------------


def _cannot_read(path: object, exc: OSError) -> InputError:
    return InputError(
        _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror or exc)
    )


def read_regular(path: Path, limit: int) -> bytes:
    """Read a regular file without following a symlink or blocking on a FIFO."""
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise _cannot_read(path, exc) from exc
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("{path} is a symbolic link").format(path=path))
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InputError(_("{path} is a symbolic link").format(path=path)) from exc
        raise _cannot_read(path, exc) from exc
    try:
        info = os.fstat(fd)
        if stat.S_ISDIR(info.st_mode):
            raise InputError(_("{path} is a directory").format(path=path))
        if not stat.S_ISREG(info.st_mode):
            raise InputError(_("{path} is not a regular file").format(path=path))
        if info.st_size > limit:
            raise InputError(
                _("{path} is larger than {limit} bytes").format(path=path, limit=limit)
            )
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise InputError(
                    _("{path} is larger than {limit} bytes").format(path=path, limit=limit)
                )
            chunks.append(chunk)
    except OSError as exc:
        raise _cannot_read(path, exc) from exc
    finally:
        os.close(fd)
    return b"".join(chunks)


def decode(data: bytes, path: Path) -> str:
    if b"\x00" in data:
        raise InputError(_("{path} contains a NUL byte").format(path=path))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(_("{path} is not valid UTF-8").format(path=path)) from exc
    if text.startswith("\ufeff"):
        text = " " + text[1:]
    return text


def is_extension_metadata(folder: Path, data: bytes) -> bool:
    if (folder / "extension.js").is_file():
        return True
    try:
        parsed = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return False
    return isinstance(parsed, dict) and ("uuid" in parsed or "shell-version" in parsed)


def _entries(folder: Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as it:
            return sorted(it, key=lambda e: e.name)
    except OSError as exc:
        raise _cannot_read(folder, exc) from exc


def _too_deep(folder: Path, depth: int) -> None:
    if depth > MAX_DEPTH:
        raise InputError(_("{path}: folders are nested too deeply").format(path=folder))


def walk_metadata(folder: Path, depth: int = 0) -> list[Path]:
    """metadata.json files below ``folder``; symbolic links are not followed."""
    _too_deep(folder, depth)
    found: list[Path] = []
    for entry in _entries(folder):
        if entry.is_symlink():
            continue
        if entry.is_dir(follow_symlinks=False):
            if entry.name not in SKIP_DIRS:
                found += walk_metadata(Path(entry.path), depth + 1)
        elif entry.name == "metadata.json" and entry.is_file(follow_symlinks=False):
            found.append(Path(entry.path))
    return found


def extension_files(folder: Path, depth: int = 0) -> tuple[list[Path], list[Path]]:
    """(metadata.json, *.js) files below ``folder``; a symbolic link to one is refused."""
    _too_deep(folder, depth)
    metas: list[Path] = []
    scripts: list[Path] = []
    for entry in _entries(folder):
        path = Path(entry.path)
        wanted = entry.name.endswith(".js") or entry.name == "metadata.json"
        if entry.is_symlink():
            if wanted:
                raise InputError(_("{path} is a symbolic link").format(path=path))
            continue
        if entry.is_dir(follow_symlinks=False):
            if entry.name not in SKIP_DIRS:
                more_metas, more_scripts = extension_files(path, depth + 1)
                metas += more_metas
                scripts += more_scripts
        elif entry.name == "metadata.json":
            metas.append(path)
        elif entry.name.endswith(".js"):
            scripts.append(path)
    return metas, scripts


# --- checks ------------------------------------------------------------------


def snippet(text: str, line: int) -> str:
    lines = text.splitlines()
    if 1 <= line <= len(lines):
        return lines[line - 1].strip()[:160]
    return ""


def _preceded_by_new(code: str, start: int) -> bool:
    before = code[:start].rstrip()
    before = re.sub(r"(?:\bGio\s*\.\s*)?\bDBus\s*\.\s*$", "", before).rstrip()
    return re.search(r"\bnew$", before) is not None


def _deleted_property(code: str, start: int) -> bool:
    """True for ``delete rest.vertical``: the property is removed, not used."""
    return re.search(r"\bdelete\s+[\w$.]+\s*$", code[:start]) is not None


def check_js(rel: str, text: str) -> list[Finding]:
    scanned = scan_js(text)
    findings: list[Finding] = []
    for rule in RULES:
        if rule.kind == "code":
            for m in re.finditer(rule.pattern, scanned.code):
                if rule.id == "make-proxy-wrapper-call" and _preceded_by_new(
                    scanned.code, m.start()
                ):
                    continue
                if rule.id == "st-vertical-removed" and _deleted_property(scanned.code, m.start()):
                    continue
                line = line_of(text, m.start())
                findings.append(Finding(rel, line, rule, snippet(text, line)))
        elif rule.kind == "import":
            for offset, spec in import_strings(text, scanned):
                if re.search(rule.pattern, spec):
                    line = line_of(text, offset)
                    findings.append(Finding(rel, line, rule, snippet(text, line)))
        elif rule.kind == "string":
            for offset, value in scanned.calls:
                if re.search(rule.pattern, value):
                    line = line_of(text, offset)
                    findings.append(Finding(rel, line, rule, snippet(text, line)))
    return findings


def _reject_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _reject_constant(name: str) -> object:
    raise ValueError(name)


def check_metadata(rel: str, text: str) -> tuple[list[Finding], list[str]]:
    """Readiness of shell-version for 51 and 52. Format problems belong to
    check_shell_extension.py and are only noted here."""
    try:
        data = json.loads(
            text, object_pairs_hook=_reject_duplicates, parse_constant=_reject_constant
        )
    except (ValueError, RecursionError):
        return [], [
            _("{path}: not read as JSON; shell-version readiness not checked").format(path=rel)
        ]
    if not isinstance(data, dict):
        return [], [
            _("{path}: not a JSON object; shell-version readiness not checked").format(path=rel)
        ]
    versions = data.get("shell-version")
    if not isinstance(versions, list):
        return [], [_("{path}: no shell-version array; readiness not checked").format(path=rel)]
    majors = {item.split(".", 1)[0] for item in versions if isinstance(item, str)}
    findings = []
    m = re.search(r'"shell-version"', text)
    line = line_of(text, m.start()) if m else 1
    for rule_id, major in (("shell-version-51", "51"), ("shell-version-52", "52")):
        if major not in majors:
            findings.append(Finding(rel, line, RULE_BY_ID[rule_id], snippet(text, line)))
    return findings, []


def show(path: Path, root: Path) -> str:
    try:
        return Path(os.path.abspath(path)).relative_to(os.path.abspath(root)).as_posix()
    except ValueError:
        return path.as_posix()


def _add(items: list[Path], more: list[Path]) -> None:
    for item in more:
        if item not in items:
            items.append(item)


def collect(root: Path, paths: list[str], max_bytes: int) -> tuple[list[Path], list[Path]]:
    """(metadata files, js files) to check."""
    metas: list[Path] = []
    scripts: list[Path] = []
    if not paths:
        if root.is_symlink():
            raise InputError(_("{path} is a symbolic link").format(path=root))
        if not root.is_dir():
            raise InputError(_("{path} is not a directory").format(path=root))
        for meta in walk_metadata(root):
            data = read_regular(meta, max_bytes)
            if is_extension_metadata(meta.parent, data):
                metas.append(meta)
                found = extension_files(meta.parent)[1]
                _add(scripts, found)
        return metas, scripts
    for given in paths:
        path = Path(given)
        if not path.is_absolute():
            path = root / path
        try:
            info = os.lstat(path)
        except OSError as exc:
            raise _cannot_read(path, exc) from exc
        if stat.S_ISLNK(info.st_mode):
            raise InputError(_("{path} is a symbolic link").format(path=path))
        if stat.S_ISDIR(info.st_mode):
            found_metas, found_scripts = extension_files(path)
            _add(metas, found_metas)
            _add(scripts, found_scripts)
        elif path.name == "metadata.json":
            _add(metas, [path])
        elif path.name.endswith(".js"):
            _add(scripts, [path])
        else:
            raise InputError(
                _("{path} is not a .js file, a metadata.json or a folder").format(path=path)
            )
    return metas, scripts


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_gnome52.py",
        description="Look for extension APIs removed or deprecated for GNOME 51/52.",
    )
    parser.add_argument("--enable", action="store_true", help=f"run the check (or {FLAG}=1)")
    parser.add_argument(
        "--root", default=None, help="repository root (default: the repo of this file)"
    )
    parser.add_argument(
        "--path", action="append", default=[], help="a .js file, a metadata.json or a folder"
    )
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--list-rules", action="store_true", help="list the rules and exit")
    parser.add_argument("--strict", action="store_true", help="warnings make the exit code 1")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    return parser


def list_rules(as_json: bool) -> None:
    if as_json:
        print(json.dumps([rule.__dict__ for rule in RULES], indent=2, ensure_ascii=False))
        return
    for rule in RULES:
        print(f"{rule.id}: {rule.level}, {rule.status}, GNOME {rule.target}: {rule.summary}")
        print(f"  source: {rule.source}")
        if rule.note:
            print(f"  note: {rule.note}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list_rules:
        list_rules(args.json)
        return 0
    enabled = args.enable or os.environ.get(FLAG) == "1"
    if not enabled:
        print(
            _("check_gnome52 is off; set {flag}=1 or pass --enable").format(flag=FLAG),
            file=sys.stderr,
        )
        return 2
    if args.max_bytes <= 0 or args.max_files <= 0:
        print(_("limits must be positive"), file=sys.stderr)
        return 2
    root = Path(args.root) if args.root else Path(__file__).resolve().parent.parent
    findings: list[Finding] = []
    notes: list[str] = []
    metas: list[Path] = []
    scripts: list[Path] = []
    try:
        metas, scripts = collect(root, args.path, args.max_bytes)
        if len(metas) + len(scripts) > args.max_files:
            raise InputError(_("more than {limit} files to check").format(limit=args.max_files))
        for meta in metas:
            rel = show(meta, root)
            text = decode(read_regular(meta, args.max_bytes), meta)
            found, more = check_metadata(rel, text)
            findings += found
            notes += more
        for script in scripts:
            rel = show(script, root)
            text = decode(read_regular(script, args.max_bytes), script)
            findings += check_js(rel, text)
    except InputError as exc:
        print(f"check_gnome52: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(_("check_gnome52: {reason}").format(reason=exc.strerror or exc), file=sys.stderr)
        return 2
    findings.sort(key=lambda f: (f.path, f.line, f.rule.id))
    errors = sum(1 for f in findings if f.level == "error")
    warnings = len(findings) - errors
    if args.json:
        print(
            json.dumps(
                {
                    "files": len(metas) + len(scripts),
                    "errors": errors,
                    "warnings": warnings,
                    "notes": notes,
                    "findings": [
                        {
                            "path": f.path,
                            "line": f.line,
                            "rule": f.rule.id,
                            "level": f.level,
                            "status": f.rule.status,
                            "target": f.rule.target,
                            "message": f.rule.summary,
                            "source": f.rule.source,
                            "text": f.text,
                        }
                        for f in findings
                    ],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        for note in notes:
            print(f"note: {note}")
        for f in findings:
            print(f"{f.path}:{f.line}: {f.level}: {f.rule.id} [{f.rule.status}]: {f.rule.summary}")
            print(f"  source: {f.rule.source}")
        print(
            _("check_gnome52: {files} files, {errors} errors, {warnings} warnings").format(
                files=len(metas) + len(scripts), errors=errors, warnings=warnings
            )
        )
    if errors or (args.strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
