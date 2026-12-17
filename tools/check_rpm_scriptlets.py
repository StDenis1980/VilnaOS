#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Linter of the scriptlets of RPM spec files (wave 11, D187).

A scriptlet (%pre, %post, %preun, %postun, %pretrans, %posttrans and the trigger scriptlets)
runs on the machine while a package is installed, updated or removed. A %pre that ends with a
status other than 0 stops the installation or the update of the package (rpm keeps the old
version), so a small mistake there stops an update. This linter reads spec files as text
(rpm and rpmspec are not needed and not run), finds the scriptlets, reads their shell code
with a small scanner of its own and prints every finding with the line, the severity and a
piece of advice. It changes nothing, runs nothing of a spec (the only command in the code is
"git ls-files" when no file is given) and reads nothing from the network.

tools/check_spec.py checks the layout, tags, sources, changelog and licences of the specs;
this linter does not repeat any of that. It only looks at scriptlets.

Rules (the first four are about failures that stop an update):

* user-add: useradd, groupadd, adduser or addgroup without an earlier getent (or id) check for
  the same name, and without "|| :" (error in %pre: a name that exists makes it fail);
* systemd-macros: a %systemd_*, %service_add_*, %service_del_*, %tmpfiles_* or
  %sysusers_create* macro without BuildRequires: systemd-rpm-macros (warning: rpmbuild may leave
  the macro as it is, the shell cannot find the command and the scriptlet fails);
* shell-syntax: ( ) { } if/fi or do/done that do not match, also across the lines of -f files
  (error in %pre/%preun);
* last-status, exit-nonzero: the status of the scriptlet is that of its last command, so a
  last command that can fail, or exit N with N > 0 (error in %pre/%preun);
* systemd-call: systemctl, udevadm or systemd-tmpfiles without "|| :" and without an earlier
  check that systemd runs (/run/systemd/system) (warning; error in %pre when nothing handles
  a failure);
* path-change: chown, chmod, chgrp, setfacl on a path that may not exist, without a test of
  the path and without "|| :" (warning; error in %pre);
* errexit: set -e (or -o errexit) while a later command can fail and nothing handles it;
* network: curl, wget, a package manager, git, ssh and the like in a scriptlet;
* other-owner: use of a user or group that another spec of the run makes (sysusers file or
  useradd) without Requires(pre): on that package (warning: the order of packages is not
  fixed);
* home: a path under /home, or ~user (warning: homes may be missing, elsewhere or encrypted);
* file-body: %pre -f FILE whose file is not in the folder of the spec and is not made by
  %sysusers_generate_pre (warning: the body was not read); generated: a generated body is
  not in the repository, so it is not read (note, with --notes);
* interpreter, lua-body, lua-exec: a scriptlet in Lua or another language is not read as
  shell; a Lua scriptlet that runs rpm.execute is noted;
* lookalike: a command or a section name written with letters of another alphabet that look
  like Latin ones (for example Cyrillic "а"), or a fullwidth letter.

Limits: 1 MiB and 50000 lines per file, 8192 characters per line, 16 levels of %{ } and
nested ( ) or $( ), 500 findings per file, 500 files per run. NUL bytes, a byte order mark,
bytes that are not UTF-8 and hidden or direction-changing characters are findings too.
What a spec holds is untrusted data: names that are printed have their control and invisible
characters escaped and are cut to 80 characters; nothing from a spec is executed.

Run: python3 tools/check_rpm_scriptlets.py [--format text|json] [--strict] [--notes]
         [--lang CODE --localedir DIR] [FILE.spec | FOLDER ...]
Without arguments the tracked obs/packages/*/*.spec files of the repo are checked.
Exit code: 0 no error (warnings allowed), 1 errors found (with --strict also warnings),
2 wrong call or a file that cannot be read.
"""

from __future__ import annotations

import argparse
import errno
import gettext
import json
import os
import re
import stat
import subprocess
import sys
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
DOMAIN = "vilna-check-rpm-scriptlets"
LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip
ERROR, WARNING, NOTE = "error", "warning", "note"
PACKAGES = "obs/packages"

MAX_BYTES = 1024 * 1024  # a spec of the repo is a few KiB; patterns-vilna is about 20 KiB
MAX_LINES = 50000
MAX_LINE = 8192
MAX_DEPTH = 16  # levels of %{ } in macros and of ( ) in the shell
MAX_FINDINGS = 500  # per file; the rest is counted in one line
MAX_FILES = 500
MAX_BODY_FILES = 50  # -f files read for one spec
SHOWN = 80

SCRIPTLETS = frozenset({"pre", "post", "preun", "postun", "pretrans", "posttrans", "preuninstall"})
TRIGGERS = frozenset(
    {
        "triggerin", "triggerun", "triggerpostun", "triggerprein", "filetriggerin",
        "filetriggerun", "filetriggerpostun", "transfiletriggerin", "transfiletriggerun",
        "transfiletriggerpostun", "verifyscript",
    }
)  # fmt: skip
OTHER_SECTIONS = frozenset(
    {
        "package", "description", "prep", "generate_buildrequires", "conf", "build", "install",
        "check", "clean", "files", "changelog",
    }
)  # fmt: skip
# A %pre or %preun that fails stops the installation, update or removal of the package.
STOPPING = frozenset({"pre", "preun", "pretrans", "preuninstall"})

SHELLS = frozenset({"sh", "bash", "dash", "ksh", "zsh"})

DEFINE = re.compile(r"^\s*%(?:define|global)\s+(\w+)(?:\([^)]*\))?\s+(.*)$")
SECTION = re.compile(r"^\s*%(\w+)\b(.*)$")
CONDITIONAL = re.compile(r"^\s*%(if|ifdef|ifndef|ifarch|ifnarch|ifos|ifnos|else|elif|endif)\b")
WORD_MACRO = re.compile(r"%\{([?!]*)(\w+)(?::([^{}]*))?\}|%(\w+)|\b(S|P)(?:OURCE|ATCH)(\d+)\b")
HIDDEN = re.compile("[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")

# Letters of other alphabets that look like Latin ones (a small table: the common cases).
CONFUSABLES = str.maketrans(
    {
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
        "ј": "j", "ѕ": "s", "һ": "h", "ԁ": "d", "ӏ": "l", "ԛ": "q", "ԝ": "w", "ѵ": "v",
        "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P",
        "С": "C", "Т": "T", "Х": "X",
        "α": "a", "ο": "o", "ρ": "p", "ν": "v", "ι": "i", "κ": "k", "τ": "t", "χ": "x",
        "Α": "A", "Β": "B", "Ε": "E", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N",
        "Ο": "O", "Ρ": "P", "Τ": "T", "Χ": "X", "Ζ": "Z",
        "ı": "i", "ł": "l",
    }
)  # fmt: skip


def N_(text: str) -> str:
    """Marks an English sentence as a gettext key without translating it."""
    return text


class Translator:
    """gettext of the domain vilna-check-rpm-scriptlets; without a catalogue the English key."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        self._t = gettext.translation(
            DOMAIN, localedir=localedir, languages=[lang] if lang else None, fallback=True
        )

    def __call__(self, text: str) -> str:
        return self._t.gettext(text)


ENGLISH = Translator.__new__(Translator)
ENGLISH._t = gettext.NullTranslations()


def shown(text: str, limit: int = SHOWN) -> str:
    """Text of a file made safe to print: control, invisible and direction characters become
    \\uXXXX, and a long text is cut."""
    out = []
    for ch in text:
        if unicodedata.category(ch)[0] == "C" or ch in "\u2028\u2029" or HIDDEN.match(ch):
            out.append(f"\\u{ord(ch):04x}" if ord(ch) < 0x10000 else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    result = "".join(out)
    return result if len(result) <= limit else result[: limit - 1] + "…"


def clean(text: str) -> str:
    """A translation is data too: control and direction characters become spaces."""
    return "".join(
        " " if unicodedata.category(c)[0] == "C" or c in "\u2028\u2029" else c for c in text
    ).strip()


def fold(word: str) -> str:
    """The word with look-alike letters written as Latin ones and fullwidth forms folded."""
    return unicodedata.normalize("NFKC", word).translate(CONFUSABLES)


@dataclass(frozen=True)
class Finding:
    """One finding. message and advice are English gettext keys; params are numbers or text
    that is already escaped (shown), so a name from a file cannot change the sentence."""

    path: str
    line: int  # 1-based; 0 is the file as a whole
    severity: str
    rule: str
    message: str
    advice: str
    params: Mapping[str, str | int] = field(default_factory=dict)

    def _fill(self, key: str, translate: Callable[[str], str]) -> str:
        for text in (translate(key), key):
            try:
                return clean(text.format(**self.params))
            except (KeyError, IndexError, ValueError, AttributeError):
                continue
        return clean(key)

    def text(self, translate: Callable[[str], str] = ENGLISH) -> str:
        """The finding as a line: path: line N: severity: [rule] message Advice: advice"""
        where = f"line {self.line}: " if self.line else ""
        advice_word = translate(N_("Advice:"))
        return (
            f"{shown(self.path, 200)}: {where}{self.severity}: [{self.rule}] "
            f"{self._fill(self.message, translate)} {clean(advice_word)} "
            f"{self._fill(self.advice, translate)}"
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "line": self.line,
            "severity": self.severity,
            "rule": self.rule,
            "message": self._fill(self.message, ENGLISH),
            "advice": self._fill(self.advice, ENGLISH),
        }


@dataclass
class Result:
    display: str
    spec: Spec | None = None
    findings: list[Finding] = field(default_factory=list)
    skipped: int = 0  # findings dropped over MAX_FINDINGS

    def add(
        self,
        rule: str,
        severity: str,
        line: int,
        message: str,
        advice: str,
        **params: str | int,
    ) -> None:
        if len(self.findings) >= MAX_FINDINGS:
            self.skipped += 1
            return
        self.findings.append(Finding(self.display, line, severity, rule, message, advice, params))


class Unreadable(Exception):
    """A file that cannot be read at all (wrong call, exit code 2)."""


# --- reading a file -------------------------------------------------------------------


def read_regular(path: str, display: str, limit: int = MAX_BYTES) -> bytes:
    """The bytes of a regular file (never a link, a pipe or a device). More than limit bytes
    is reported by returning limit + 1 bytes."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as err:
        if err.errno == errno.ELOOP:
            raise NotRegular(display) from None
        raise Unreadable(
            f"{shown(display, 200)}: cannot read the file "
            f"({errno.errorcode.get(err.errno or 0, '?')})"
        ) from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NotRegular(display)
        chunks, total = [], 0
        while total <= limit:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                raise Unreadable(f"{shown(display, 200)}: cannot read the file") from None
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


class NotRegular(Exception):
    """A link, folder, pipe or device."""


def decode(data: bytes, result: Result, offset_note: bool = True) -> list[str]:
    """Text lines of the bytes; a BOM, a NUL byte and bytes that are not UTF-8 are findings."""
    if data.startswith(b"\xef\xbb\xbf"):
        if offset_note:
            result.add(
                "encoding", ERROR, 1,
                N_("The file starts with a byte order mark: rpm does not read the first tag then."),
                N_("Save the file as UTF-8 without a byte order mark."),
            )  # fmt: skip
        data = data[3:]
    raw_lines = data.split(b"\n")
    if len(raw_lines) > MAX_LINES + 1:
        result.add(
            "limit", ERROR, MAX_LINES + 1,
            N_("The file has more than {limit} lines; the rest was not read."),
            N_("A real spec file has a few hundred lines at most."),
            limit=MAX_LINES,
        )  # fmt: skip
        raw_lines = raw_lines[:MAX_LINES]
    lines: list[str] = []
    nul_seen = bad_seen = False
    for number, raw in enumerate(raw_lines, 1):
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        if b"\0" in raw and not nul_seen:
            nul_seen = True
            result.add(
                "encoding", ERROR, number,
                N_("The line holds a NUL byte."),
                N_("A text file must not hold NUL bytes; this may be a binary file."),
            )  # fmt: skip
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("utf-8", errors="replace")
            if not bad_seen:
                bad_seen = True
                result.add(
                    "encoding", WARNING, number,
                    N_("The line holds bytes that are not UTF-8."),
                    N_("Save the file as UTF-8."),
                )  # fmt: skip
        text = text.replace("\0", "\ufffd")
        if len(text) > MAX_LINE:
            result.add(
                "limit", ERROR, number,
                N_("The line is longer than {limit} characters; it was not read."),
                N_("Split it or remove it: a scriptlet line that long hides what it does."),
                limit=MAX_LINE,
            )  # fmt: skip
            text = ""
        elif any(unicodedata.category(c)[0] == "C" and c != "\t" for c in text) or HIDDEN.search(
            text
        ):
            result.add(
                "hidden-chars", WARNING, number,
                N_("The line holds control, invisible or direction-changing characters."),
                N_("Remove them: they can make a line look different from what rpm reads."),
            )  # fmt: skip
        lines.append(text)
    return lines


# --- macros ---------------------------------------------------------------------------


def macro_depth_ok(text: str) -> bool:
    depth = 0
    for i, ch in enumerate(text):
        if ch == "%" and text[i : i + 2] == "%{":
            depth += 1
            if depth > MAX_DEPTH:
                return False
        elif ch == "}" and depth:
            depth -= 1
    return True


def expand(text: str, macros: Mapping[str, str], depth: int = 0) -> str:
    """Expand %{name}, %{?name}, %{!?name:word}, %name and SOURCE0 of the spec's own macros.
    Unknown macros stay as they are. Nesting is bounded by MAX_DEPTH."""
    if depth > MAX_DEPTH or "%" not in text:
        return text

    def one(m: re.Match[str]) -> str:
        if m.group(2) is not None:
            flags, name, alt = m.group(1), m.group(2), m.group(3)
            if name in macros:
                return alt or "" if "!" in flags else macros[name]
            if "?" in flags:
                return alt or "" if "!" in flags else ""
            return m.group(0)
        name = m.group(4)
        if name in macros:
            return macros[name]
        return m.group(0)

    pattern = re.compile(r"%\{([?!]*)(\w+)(?::([^{}%]*))?\}|%(\w+)|\b([SP])(?:OURCE|ATCH)(\d+)\b")
    out = pattern.sub(one, text)
    if out != text and "%" in out:
        return expand(out, macros, depth + 1)
    return out


# --- the spec -------------------------------------------------------------------------


@dataclass
class BodyLine:
    text: str  # as written
    number: int  # line in the file it comes from (spec or -f file)
    source: str  # "" for the spec itself, else the -f file name


@dataclass
class Scriptlet:
    kind: str  # pre, post, ...
    line: int  # header line in the spec
    package: str  # RPM name of the package the scriptlet belongs to
    header: str
    interpreter: str = "sh"  # sh, lua, other
    body_file: str | None = None  # -f FILE
    body: list[BodyLine] = field(default_factory=list)
    body_read: bool = True  # False when a -f file could not be read
    duplicate: bool = False


@dataclass
class Spec:
    path: str  # path on disk
    folder: Path
    display: str
    name: str = ""
    macros: dict[str, str] = field(default_factory=dict)
    build_requires: list[str] = field(default_factory=list)
    # (kind of requires: "" or "pre" ..., capability) for every Requires tag
    requires: list[tuple[str, str, int]] = field(default_factory=list)
    subpackages: list[str] = field(default_factory=list)
    scriptlets: list[Scriptlet] = field(default_factory=list)
    generated: dict[str, tuple[str, int]] = field(default_factory=dict)  # out file -> (in, line)
    users: set[str] = field(default_factory=set)  # users and groups this spec makes
    sysusers_files: list[tuple[str, int]] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    tags: set[str] = field(default_factory=set)


TAG = re.compile(r"^([A-Za-z][A-Za-z0-9]*)(\([^)]*\))?:\s*(.*)$")
SYSUSERS_GEN = re.compile(r"^\s*%sysusers_generate_pre\s+(\S+)\s+(\S+)\s+(\S+)")


def parse_header(kind: str, rest: str, main: str, spec: Spec) -> Scriptlet | None:
    words = rest.split()
    package = ""
    interpreter = "sh"
    body_file = None
    full = False
    i = 0
    positional: list[str] = []
    while i < len(words):
        w = words[i]
        if w == "-n" and i + 1 < len(words):
            full = True
            package = words[i + 1]
            i += 2
            continue
        if w == "-p" and i + 1 < len(words):
            interpreter = words[i + 1]
            i += 2
            continue
        if w == "-f" and i + 1 < len(words):
            body_file = words[i + 1]
            i += 2
            continue
        if w.startswith("-"):
            i += 1
            continue
        positional.append(w)
        i += 1
    if not package and positional:
        package = positional[0]
    if package:
        package = expand(package, spec.macros)
        if not full and package != main:
            package = f"{main}-{package}"
    else:
        package = main
    interp = expand(interpreter, spec.macros)
    base = PurePosixPath(interp.lstrip("<").rstrip(">")).name
    if base in SHELLS or interp in ("", "%__spec_install_pre", "%__spec_install_post"):
        lang = "sh"
    elif "lua" in base.lower() or interp == "<lua>":
        lang = "lua"
    else:
        lang = "other"
    return Scriptlet(kind, 0, package, rest.strip(), lang, body_file)


def parse_spec(lines: Sequence[str], path: str, display: str) -> Spec:
    spec = Spec(path, Path(path).resolve().parent, display, lines=list(lines))
    # first pass: macros and Name
    for line in lines:
        d = DEFINE.match(line)
        if d and d.group(1) not in spec.macros:
            spec.macros[d.group(1)] = d.group(2).strip()
    for line in lines:
        t = TAG.match(line)
        if t and t.group(1).lower() == "name" and not t.group(2):
            spec.name = expand(t.group(3).strip(), spec.macros)
            break
    if not spec.name:
        spec.name = Path(display).stem
    spec.macros.setdefault("name", spec.name)
    current: Scriptlet | None = None
    section = ""
    in_preamble = True
    in_changelog = False
    for number, line in enumerate(lines, 1):
        if CONDITIONAL.match(line):
            continue
        sec = SECTION.match(line)
        keyword = sec.group(1) if sec and line.lstrip().startswith("%") else ""
        if keyword and (keyword in SCRIPTLETS or keyword in TRIGGERS or keyword in OTHER_SECTIONS):
            if current is not None:
                spec.scriptlets.append(current)
                current = None
            section = keyword
            in_preamble = False
            in_changelog = keyword == "changelog"
            if keyword == "package":
                sub = parse_header("package", sec.group(2) if sec else "", spec.name, spec)
                if sub is not None:
                    spec.subpackages.append(sub.package)
            if keyword in SCRIPTLETS or keyword in TRIGGERS:
                current = parse_header(keyword, sec.group(2) if sec else "", spec.name, spec)
                if current is not None:
                    current.line = number
            continue
        if in_changelog:
            continue
        if current is not None:
            current.body.append(BodyLine(line, number, ""))
            continue
        gen = SYSUSERS_GEN.match(line)
        if gen:
            account = expand(gen.group(2), spec.macros)
            spec.generated[f"{account}.pre"] = (expand(gen.group(1), spec.macros), number)
            spec.sysusers_files.append((expand(gen.group(1), spec.macros), number))
        if section in ("prep", "build", "install", "check"):
            for m in re.finditer(r"(?:^|\s|/)([\w.+-]+\.sysusers)\b", line):
                spec.sysusers_files.append((m.group(1), number))
        t = TAG.match(line)
        if t and in_preamble or (t and section == "package"):
            tag = t.group(1).lower()
            spec.tags.add(tag)
            value = expand(t.group(3).strip(), spec.macros)
            if tag == "buildrequires":
                spec.build_requires.extend(value.replace(",", " ").split())
            elif tag in ("requires", "prereq", "requires(pre)"):
                kinds = (t.group(2) or "").strip("()")
                if tag == "prereq":
                    kinds = "pre"
                for cap in split_caps(value):
                    spec.requires.append((kinds, cap, number))
    if current is not None:
        spec.scriptlets.append(current)
    return spec


def split_caps(value: str) -> list[str]:
    """Capabilities of a Requires line; commas separate them, spaces too outside ( )."""
    caps, depth, cur = [], 0, ""
    for ch in value:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if (ch == "," or ch.isspace()) and depth == 0:
            if cur:
                caps.append(cur)
            cur = ""
            continue
        cur += ch
    if cur:
        caps.append(cur)
    return caps


# --- the shell scanner ----------------------------------------------------------------

OPS = (";;&", "&&", "||", ";;", ";&", ";", "|", "&", "\n", "(", ")")
KEYWORDS_OPEN = {"if": "fi", "while": "done", "until": "done", "for": "done", "case": "esac",
                 "select": "done"}  # fmt: skip
KEYWORDS_CLOSE = {"fi": "if", "done": ("while", "until", "for", "select"), "esac": "case"}


@dataclass
class Token:
    text: str  # word with quotes removed, or operator
    raw: str  # as written
    op: bool
    line: int
    depth: int  # nesting of ( ) and $( ) at this token
    quoted: bool = False


def scan_shell(
    lines: Sequence[BodyLine], result: Result, macros: Mapping[str, str]
) -> tuple[list[Token], bool]:
    """Tokens of the shell code. Returns (tokens, depth_exceeded)."""
    tokens: list[Token] = []
    depth = 0
    too_deep = False
    for bl in lines:
        text = bl.text
        if not macro_depth_ok(text):
            too_deep = True
            result.add(
                "limit", ERROR, bl.number,
                N_(
                    "The macros of the line are nested deeper than {limit} "
                    "levels; it was not read."
                ),
                N_("Write the line with fewer nested macros."),
                limit=MAX_DEPTH,
            )  # fmt: skip
            continue
        text = expand(text, macros)
        n = len(text)
        i = 0
        word = ""
        raw = ""
        quoted = False
        started = False

        def end_word(number: int, level: int) -> None:
            nonlocal word, raw, quoted, started
            if started:
                tokens.append(Token(word, raw, False, number, level, quoted))
            word = raw = ""
            quoted = False
            started = False

        while i < n:
            ch = text[i]
            if ch in " \t":
                end_word(bl.number, depth)
                i += 1
                continue
            if ch == "#" and not started:
                break
            if ch == "\\" and i + 1 < n:
                if text[i + 1] == "\n":
                    i += 2
                    continue
                word += text[i + 1]
                raw += text[i : i + 2]
                started = True
                i += 2
                continue
            if ch == "\\" and i + 1 == n:
                break  # continuation: the next line follows
            if ch == "'":
                j = text.find("'", i + 1)
                if j < 0:
                    j = n
                word += text[i + 1 : j]
                raw += text[i : j + 1]
                started = True
                quoted = True
                i = j + 1
                continue
            if ch == '"':
                j = i + 1
                buf = ""
                while j < n and text[j] != '"':
                    if text[j] == "\\" and j + 1 < n:
                        buf += text[j + 1]
                        j += 2
                        continue
                    buf += text[j]
                    j += 1
                word += buf
                raw += text[i : j + 1]
                started = True
                quoted = True
                i = j + 1
                continue
            two = text[i : i + 2]
            three = text[i : i + 3]
            if ch == "$" and two == "$(":
                end_word(bl.number, depth)
                depth += 1
                if depth > MAX_DEPTH:
                    too_deep = True
                tokens.append(Token("(", "$(", True, bl.number, depth))
                i += 2
                continue
            if ch in "<>" and started is False and i + 1 < n and text[i + 1] in "<>&(":
                pass
            if three in (";;&",):
                end_word(bl.number, depth)
                tokens.append(Token(three, three, True, bl.number, depth))
                i += 3
                continue
            if two in ("&&", "||", ";;", ";&", ">>", "<<"):
                end_word(bl.number, depth)
                tokens.append(Token(two, two, True, bl.number, depth))
                i += 2
                continue
            if ch in ";|&":
                end_word(bl.number, depth)
                tokens.append(Token(ch, ch, True, bl.number, depth))
                i += 1
                continue
            if ch in "()":
                end_word(bl.number, depth)
                if ch == "(":
                    depth += 1
                    if depth > MAX_DEPTH:
                        too_deep = True
                tokens.append(Token(ch, ch, True, bl.number, depth))
                if ch == ")":
                    depth = max(0, depth - 1)
                i += 1
                continue
            if ch in "<>":
                # redirection: keep it as a word so that 2>/dev/null is not a command
                end_word(bl.number, depth)
                j = i
                while j < n and text[j] in "<>&":
                    j += 1
                tokens.append(Token("<redir>", text[i:j], True, bl.number, depth))
                i = j
                continue
            word += ch
            raw += ch
            started = True
            i += 1
        end_word(bl.number, depth)
        # backslash continuation joins lines: only end the line otherwise
        if not text.rstrip().endswith("\\"):
            tokens.append(Token("\n", "", True, bl.number, depth))
    if too_deep:
        result.add(
            "limit", ERROR, lines[0].number if lines else 0,
            N_("The shell code nests ( ) or $( ) deeper than {limit} levels."),
            N_("Write the scriptlet with fewer nested subshells."),
            limit=MAX_DEPTH,
        )  # fmt: skip
    return tokens, too_deep


@dataclass
class Command:
    words: list[str]  # argv, quotes removed; assignments kept
    raws: list[str]
    line: int
    sep_before: str  # the operator before it ("" at the start)
    sep_after: str
    depth: int
    index: int
    keyword: str = ""  # if/then/... when the command starts a keyword

    @property
    def name(self) -> str:
        for k, w in enumerate(self.words):
            if re.fullmatch(r"\w+=.*", self.raws[k]) and not self.words[k].startswith("-"):
                continue
            return w
        return ""

    @property
    def args(self) -> list[str]:
        seen_name = False
        out = []
        for k, w in enumerate(self.words):
            if not seen_name:
                if re.fullmatch(r"\w+=.*", self.raws[k]):
                    continue
                seen_name = True
                continue
            out.append(w)
        return out


def commands_of(tokens: Sequence[Token]) -> list[Command]:
    cmds: list[Command] = []
    words: list[str] = []
    raws: list[str] = []
    line = 0
    sep_before = ""
    depth = 0
    skip_next = False

    def flush(sep_after: str) -> None:
        nonlocal words, raws, sep_before
        if words:
            cmds.append(
                Command(words, raws, line, sep_before, sep_after, depth, len(cmds),
                        words[0] if words else "")
            )  # fmt: skip
        words, raws = [], []
        sep_before = sep_after

    for t in tokens:
        if skip_next:
            skip_next = False
            continue
        if t.op and t.text == "<redir>":
            # 2>/dev/null: the "2" belongs to the redirection, not to the command
            if words and words[-1].isdigit() and raws[-1].isdigit():
                words.pop()
                raws.pop()
            skip_next = True
            continue
        if t.op:
            if t.text in ("\n",):
                flush("\n")
            elif t.text in ("(", ")"):
                flush(t.text)
                depth = t.depth if t.text == "(" else max(0, t.depth - 1)
            else:
                flush(t.text)
            continue
        if not words:
            line = t.line
            depth = t.depth
        words.append(t.text)
        raws.append(t.raw)
    flush("")
    return cmds


# --- what a command is ----------------------------------------------------------------

PREFIXES = frozenset({"!", "then", "do", "else", "elif", "{", "}", "time", "command", "exec",
                      "if", "while", "until"})  # fmt: skip
USER_ADD = frozenset({"useradd", "groupadd", "adduser", "addgroup"})
SYSTEMD_CALLS = frozenset({"systemctl", "udevadm", "systemd-tmpfiles"})
PATH_CHANGE = frozenset({"chown", "chmod", "chgrp", "setfacl", "chattr"})
NETWORK = frozenset(
    {"curl", "wget", "wget2", "aria2c", "fetch", "ftp", "tftp", "scp", "sftp", "ssh", "nc",
     "ncat", "netcat", "socat", "ping", "ping6", "host", "dig", "nslookup", "rsync",
     "zypper", "dnf", "yum", "apt", "apt-get", "flatpak", "git"}
)  # fmt: skip
ALWAYS_OK = frozenset({":", "true", "echo", "printf", "exit", "set", "export", "unset", "shift",
                       "local", "declare", "typeset", "readonly", "return", "break", "continue",
                       "umask", "alias", "trap"})  # fmt: skip
MAY_FAIL = frozenset(
    USER_ADD | SYSTEMD_CALLS | PATH_CHANGE | NETWORK
    | {"grep", "egrep", "fgrep", "sed", "awk", "cat", "rm", "mv", "cp", "ln", "mkdir", "touch",
       "test", "[", "[[", "getent", "id", "userdel", "groupdel", "usermod", "groupmod",
       "passwd", "chpasswd", "semodule", "restorecon", "ldconfig", "glib-compile-schemas",
       "gtk-update-icon-cache", "update-desktop-database", "install", "tee", "find", "xargs",
       "alternatives", "update-alternatives", "pam-config", "sysctl", "modprobe", "depmod",
       "dracut", "mkinitrd", "mount", "umount", "kill", "killall", "pkill", "su", "runuser",
       "systemd-sysusers", "sysusers", "openssl", "gpg", "rpm", "tar", "head", "tail", "cut",
       "sort", "uniq", "read", "fc-cache", "udevadm", "iconv", "python3", "perl"}
)  # fmt: skip
TEST_WORDS = frozenset({"test", "[", "[[", "getent", "id"})
SYSTEMD_MACRO = re.compile(
    r"%\{?\??(systemd_\w+|service_(?:add|del)_\w+|tmpfiles_\w+|sysusers_create\w*|udev_\w+)\b"
)
LUA_SCRIPTLET = re.compile(r"<(lua)>")


@dataclass
class Use:
    """One analysed command of a scriptlet, with its context."""

    cmd: Command
    name: str
    args: list[str]
    condition: bool  # in if/while condition: a failure is handled by the test itself
    guarded: bool  # followed by || : or || true
    status_used: bool  # followed by && or || something
    errexit: bool
    script: Scriptlet


def is_assignment(c: Command) -> bool:
    return bool(c.words) and all(re.fullmatch(r"\w+=.*", r) for r in c.raws)


def command_name(c: Command) -> tuple[str, list[str]]:
    """Name of the command without prefixes such as ! or then, and its arguments."""
    words = list(c.words)
    raws = list(c.raws)
    while words and (words[0] in PREFIXES or re.fullmatch(r"\w+=.*", raws[0])):
        words.pop(0)
        raws.pop(0)
    if not words:
        return "", []
    name = words[0]
    return PurePosixPath(name).name if "/" in name and "%" not in name else name, words[1:]


def analyse(cmds: Sequence[Command], script: Scriptlet) -> list[Use]:
    """Every command with its context: whether it is a condition of if/while, whether a
    failure is caught by "|| :", and whether set -e is on."""
    uses: list[Use] = []
    cond_depth: list[bool] = []  # True while inside the condition of if/while
    errexit = False
    for i, c in enumerate(cmds):
        first = c.words[0] if c.words else ""
        if first in ("if", "while", "until"):
            cond_depth.append(True)
        name, args = command_name(c)
        condition = bool(cond_depth and cond_depth[-1])
        if first in ("then", "do", "else", "elif", "fi", "done"):
            condition = False
        sep = c.sep_after
        guarded = False
        status_used = sep in ("&&", "||")
        if sep == "||":
            nxt = cmds[i + 1] if i + 1 < len(cmds) else None
            if nxt is not None:
                nname, nargs = command_name(nxt)
                if nname in (":", "true") or (nname == "exit" and nargs[:1] in (["0"], [])):
                    guarded = True
        if name == "set":
            flags = " ".join(args)
            if (
                re.search(r"(^|\s)-[a-zA-Z]*e", flags) or "-o errexit" in flags
            ) and "+o errexit" not in flags:
                errexit = True
            if re.search(r"(^|\s)\+[a-zA-Z]*e", flags) or "+o errexit" in flags:
                errexit = False
        uses.append(Use(c, name, args, condition, guarded, status_used, errexit, script))
        if first in ("then", "do") and cond_depth:
            cond_depth[-1] = False
        if first in ("else", "elif") and cond_depth:
            cond_depth[-1] = first == "elif"
        if first in ("fi", "done") and cond_depth:
            cond_depth.pop()
    return uses


def plain_args(args: Sequence[str]) -> list[str]:
    return [a for a in args if not a.startswith("-") or a == "-"]


def names_checked_by(use: Use) -> set[str]:
    """Names that getent or id looks up in this command."""
    if use.name == "getent":
        a = plain_args(use.args)
        return set(a[1:]) if a else set()
    if use.name == "id":
        return set(plain_args(use.args))
    return set()


def added_name(use: Use) -> str:
    a = plain_args(use.args)
    return a[-1] if a else ""


def severity_for(script: Scriptlet) -> str:
    return ERROR if script.kind in STOPPING else WARNING


# --- the rules ------------------------------------------------------------------------

REQ_WITH_ARG = frozenset()
USER_OPTS_ARG = {
    "useradd": set(["c", "d", "e", "f", "g", "G", "k", "m", "p", "s", "u", "b"]),
    "adduser": set(["c", "d", "e", "f", "g", "G", "k", "p", "s", "u"]),
    "groupadd": {"g", "p", "K"},
    "addgroup": set(["g"]),
}  # fmt: skip
PATH_OPTS_ARG = {
    "chown": {"--from", "--reference"},
    "chgrp": {"--reference"},
    "chmod": {"--reference"},
    "setfacl": {"-m", "-x", "-M", "-X", "--modify", "--remove", "--set", "--set-file"},
    "chattr": set(),
}  # fmt: skip
CREATED_BY = frozenset({"mkdir", "touch", "install", "cp", "tee"})


def user_operand(name: str, args: Sequence[str]) -> str:
    takes = USER_OPTS_ARG.get(name, set())
    positional = []
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        if a == "--":
            continue
        if a.startswith("-") and a != "-":
            if a.startswith("--"):
                if "=" not in a and a in {f"--{x}" for x in ()}:
                    skip = True
                continue
            if len(a) == 2 and a[1] in takes:
                skip = True
            continue
        positional.append(a)
    return positional[-1] if positional else ""


def path_operands(name: str, args: Sequence[str]) -> list[str]:
    takes = PATH_OPTS_ARG.get(name, set())
    positional = []
    skip = False
    reference = False
    for a in args:
        if skip:
            skip = False
            continue
        if a == "--":
            continue
        if a in takes:
            skip = True
            reference = reference or a == "--reference"
            continue
        if a.startswith("--reference="):
            reference = True
            continue
        if a.startswith("-") and a != "-":
            continue
        positional.append(a)
    if name in ("chown", "chgrp") and not reference and positional:
        positional = positional[1:]
    if name == "chmod" and not reference and positional:
        positional = positional[1:]
    if name == "chattr":
        positional = [p for p in positional if not p.startswith(("+", "-", "="))]
    return positional


def tested_paths(use: Use) -> set[str]:
    if use.name in ("test", "[", "[["):
        return {a for a in use.args if a not in ("-e", "-f", "-d", "-L", "-s", "-r", "-h")}
    if use.name in CREATED_BY:
        return {a for a in plain_args(use.args)}
    if use.name in ("ls", "stat"):
        return set(plain_args(use.args))
    return set()


def systemd_checked(use: Use) -> bool:
    joined = " ".join(use.cmd.words)
    return "/run/systemd/system" in joined


def lookalike(word: str) -> bool:
    return not word.isascii() and fold(word).isascii()


KNOWN_COMMANDS = (
    USER_ADD | SYSTEMD_CALLS | PATH_CHANGE | NETWORK | ALWAYS_OK | MAY_FAIL
    | {"if", "then", "fi", "else", "for", "while", "do", "done", "case", "esac"}
)  # fmt: skip


def check_scriptlet(
    spec: Spec,
    sc: Scriptlet,
    result: Result,
    others: Mapping[str, str],
    notes: bool,
) -> None:
    pre = f"%{sc.kind}"
    if sc.interpreter != "sh":
        body_text = "\n".join(b.text for b in sc.body)
        if sc.interpreter == "lua":
            result.add(
                "lua-body", NOTE, sc.line,
                N_("{scriptlet} is a Lua scriptlet: the shell rules were not applied to it."),
                N_("Check it by hand, or keep scriptlets in shell."),
                scriptlet=pre,
            )  # fmt: skip
            if "rpm.execute" in body_text or "os.execute" in body_text or "io.popen" in body_text:
                result.add(
                    "lua-exec", WARNING, sc.line,
                    N_("{scriptlet} runs an external program from Lua."),
                    N_(
                        "Lua scriptlets should use rpm's own functions; a failing "
                        "program here is hard to see."
                    ),
                    scriptlet=pre,
                )  # fmt: skip
        else:
            result.add(
                "interpreter", WARNING, sc.line,
                N_("{scriptlet} uses the interpreter {interp}, which this linter does not read."),
                N_("Use the default shell, or check the scriptlet by hand."),
                scriptlet=pre,
                interp=shown(sc.interpreter),
            )  # fmt: skip
        return
    if not sc.body_read:
        return

    # systemd macros without BuildRequires systemd-rpm-macros
    br = {PurePosixPath(b).name for b in spec.build_requires}
    has_macros_pkg = any(b.startswith("systemd-rpm-macros") for b in br)
    for bl in sc.body:
        stripped = bl.text.strip()
        if stripped.startswith("#"):
            continue
        for m in SYSTEMD_MACRO.finditer(bl.text):
            macro = m.group(1)
            if macro.startswith("udev_"):
                continue
            if not has_macros_pkg:
                result.add(
                    "systemd-macros", WARNING, bl.number,
                    N_(
                        "{scriptlet} uses %{macro}, but the spec has no "
                        "BuildRequires: systemd-rpm-macros."
                    ),
                    N_(
                        "Add BuildRequires: systemd-rpm-macros, or write the shell "
                        "commands yourself with || :."
                    ),
                    scriptlet=pre,
                    macro=shown(macro),
                )  # fmt: skip

    tokens, too_deep = scan_shell(sc.body, result, spec.macros)
    cmds = commands_of(tokens)

    # shell syntax
    check_syntax(cmds, tokens, sc, result)

    uses = analyse(cmds, sc)
    sev = severity_for(sc)
    checked_names: set[str] = set()
    known_paths: set[str] = set()
    live_checked = False
    reported_lookalikes: set[int] = set()

    for k, u in enumerate(uses):
        name = u.name
        if not name:
            continue
        if lookalike(name) and fold(name) in KNOWN_COMMANDS and k not in reported_lookalikes:
            reported_lookalikes.add(k)
            result.add(
                "lookalike", WARNING, u.cmd.line,
                N_(
                    "{scriptlet} has a command name written with letters of "
                    "another alphabet: {word}."
                ),
                N_("Write command names with plain Latin letters."),
                scriptlet=pre,
                word=shown(name),
            )  # fmt: skip
            name = fold(name)
        handled = u.guarded or u.condition

        if name in TEST_WORDS or name in ("ls", "stat"):
            checked_names |= names_checked_by(u) if name in ("getent", "id") else set()
            if name in ("getent", "id"):
                checked_names |= names_checked_by(u)
        # a getent in a condition or on the left of || is a check
        if name in ("getent", "id"):
            checked_names |= names_checked_by(u)
        known_paths |= tested_paths(u)
        if systemd_checked(u):
            live_checked = True

        if name in USER_ADD:
            who = user_operand(name, u.args)
            if who and who not in checked_names and not u.guarded:
                # getent on the left of || : "getent passwd x || useradd x"
                left_ok = False
                if u.cmd.sep_before == "||" and k > 0:
                    left_ok = who in names_checked_by(uses[k - 1])
                if not left_ok:
                    result.add(
                        "user-add", sev, u.cmd.line,
                        N_(
                            "{scriptlet} runs {cmd} for {who} without an earlier getent "
                            "check and without || :."
                        ),
                        N_(
                            "Write: getent passwd {who} >/dev/null || {cmd} ..., or add "
                            "|| : so that an existing name does not stop the update."
                        ),
                        scriptlet=pre,
                        cmd=name,
                        who=shown(who),
                    )  # fmt: skip
            if who:
                spec.users.add(who)
        elif name in SYSTEMD_CALLS:
            if not handled and not live_checked:
                result.add(
                    "systemd-call", sev, u.cmd.line,
                    N_(
                        "{scriptlet} runs {cmd} without || : and without a check "
                        "that systemd is running."
                    ),
                    N_(
                        "Add || : or run it only after [ -d /run/systemd/system ]; "
                        "in an image build systemd is not running."
                    ),
                    scriptlet=pre,
                    cmd=name,
                )  # fmt: skip
        elif name in PATH_CHANGE:
            for p in path_operands(name, u.args):
                if handled:
                    continue
                if p in known_paths:
                    continue
                if any(p.startswith(q.rstrip("/") + "/") for q in known_paths if q):
                    continue
                result.add(
                    "path-change", sev, u.cmd.line,
                    N_(
                        "{scriptlet} runs {cmd} on {path}, which may not exist, "
                        "without a test and without || :."
                    ),
                    N_("Test the path first ([ -e path ]) or add || :."),
                    scriptlet=pre,
                    cmd=name,
                    path=shown(p),
                )  # fmt: skip
                break
        if name in NETWORK:
            # flatpak and package managers only count when they talk to a remote
            if name == "flatpak" and not any(
                a in ("install", "update", "remote-add", "remote-ls", "search") for a in u.args
            ):
                pass
            else:
                result.add(
                    "network", ERROR if sc.kind in STOPPING else WARNING, u.cmd.line,
                    N_("{scriptlet} runs {cmd}, which may use the network."),
                    N_("Scriptlets must not use the network: it may be down during an update."),
                    scriptlet=pre,
                    cmd=shown(name),
                )  # fmt: skip
        # /home
        for w in u.cmd.words:
            home = w
            if "/home/" in home or home.rstrip("/") == "/home" or re.match(r"^~[^/]+", home):
                result.add(
                    "home", WARNING, u.cmd.line,
                    N_("{scriptlet} uses a path in /home: {path}."),
                    N_(
                        "Do not touch homes in scriptlets: they may be missing, "
                        "elsewhere or encrypted."
                    ),
                    scriptlet=pre,
                    path=shown(w),
                )  # fmt: skip
                break
        # users of other packages
        used = used_names(u)
        for who in used:
            owner = others.get(who)
            if (
                owner
                and owner != spec.name
                and owner not in spec.subpackages
                and not has_requires_pre(spec, owner)
            ):
                result.add(
                        "other-owner", WARNING, u.cmd.line,
                        N_(
                            "{scriptlet} uses {who}, which the package {pkg} makes, "
                            "without Requires(pre): {pkg}."
                        ),
                        N_("Add Requires(pre): {pkg}, or do not depend on the order of packages."),
                        scriptlet=pre,
                        who=shown(who),
                        pkg=shown(owner),
                    )  # fmt: skip

    # set -e without handling
    check_errexit(uses, sc, result)
    check_last_status(uses, sc, result)


def used_names(u: Use) -> set[str]:
    out: set[str] = set()
    if u.name in ("chown", "chgrp"):
        a = plain_args(u.args)
        if a and u.name == "chown":
            owner = a[0]
            for part in re.split(r"[:.]", owner):
                if part and not part.isdigit():
                    out.add(part)
        elif a:
            out.add(a[0])
    elif u.name in ("usermod", "useradd"):
        for i, a in enumerate(u.args):
            combined = re.fullmatch(r"-[a-zA-Z]*[Gg]", a) is not None
            if (a in ("-G", "-g", "--groups", "--gid") or combined) and i + 1 < len(u.args):
                out.update(g for g in u.args[i + 1].split(",") if g and not g.isdigit())
            elif a.startswith("--groups="):
                out.update(g for g in a.split("=", 1)[1].split(",") if g)
    elif u.name in ("runuser", "su"):
        for i, a in enumerate(u.args):
            if a in ("-u", "--user") and i + 1 < len(u.args):
                out.add(u.args[i + 1])
        a = plain_args(u.args)
        if a and u.name == "su":
            out.add(a[0])
    elif u.name == "setfacl":
        for a in u.args:
            m = re.match(r"^[ug]:([^:]+):", a)
            if m and not m.group(1).isdigit():
                out.add(m.group(1))
    return out


def has_requires_pre(spec: Spec, pkg: str) -> bool:
    for kinds, cap, _ in spec.requires:
        parts = {k.strip() for k in kinds.split(",")} if kinds else set()
        if "pre" in parts and (cap == pkg or cap.startswith(pkg + " ") or cap == f"({pkg})"):
            return True
    return False


def check_errexit(uses: Sequence[Use], sc: Scriptlet, result: Result) -> None:
    for k, u in enumerate(uses):
        if not u.errexit or u.name != "set":
            continue
        flags = " ".join(u.args)
        if not (re.search(r"(^|\s)-[a-zA-Z]*e", flags) or "-o errexit" in flags):
            continue
        if "+o" in flags:
            continue
        for v in uses[k + 1 :]:
            if v.name == "set" and re.search(r"\+[a-zA-Z]*e", " ".join(v.args)):
                break
            if not v.name or v.name in ALWAYS_OK or is_assignment(v.cmd):
                continue
            if v.cmd.words[0] in ("fi", "done", "esac", "}", "then", "do", "else"):
                continue
            if v.guarded or v.condition or v.status_used or v.cmd.sep_after == "|":
                continue
            if v.name in MAY_FAIL:
                result.add(
                        "errexit", severity_for(sc), u.cmd.line,
                        N_(
                            "{scriptlet} turns on set -e, and {cmd} on line {at} can "
                            "fail with nothing to handle it."
                        ),
                        N_(
                            "Do not use set -e in scriptlets, or handle every failure "
                            "with || : or if."
                        ),
                        scriptlet=f"%{sc.kind}",
                        cmd=shown(v.name),
                        at=v.cmd.line,
                    )  # fmt: skip
                break


def last_real(uses: Sequence[Use]) -> Use | None:
    for u in reversed(uses):
        if not u.cmd.words:
            continue
        if u.cmd.words[0] in ("fi", "done", "esac", "}", "elif", "else"):
            continue
        if u.name in ("fi", "done", "esac"):
            continue
        return u
    return None


def check_last_status(uses: Sequence[Use], sc: Scriptlet, result: Result) -> None:
    last = last_real(uses)
    if last is None:
        return
    sev = severity_for(sc)
    if last.name == "exit":
        a = plain_args(last.args)
        if a and a[0].isdigit() and int(a[0]) != 0:
            result.add(
                "exit-nonzero", sev, last.cmd.line,
                N_("{scriptlet} ends with exit {code}: the scriptlet fails."),
                N_(
                    "A scriptlet should end with status 0; report a problem with "
                    "a message instead."
                ),
                scriptlet=f"%{sc.kind}",
                code=a[0],
            )  # fmt: skip
        return
    if last.guarded:
        return
    if last.name in ALWAYS_OK or is_assignment(last.cmd):
        return
    if last.name in ("[", "test", "[[", "grep", "getent", "id") or last.name in MAY_FAIL:
        if last.condition:
            return
        # inside if ... fi where the fi is last: the status is 0 when no branch ran; skip
        result.add(
            "last-status", sev, last.cmd.line,
            N_("{scriptlet} ends with {cmd}, whose failure becomes the status of the scriptlet."),
            N_("End the scriptlet with a command that succeeds, for example add || : or exit 0."),
            scriptlet=f"%{sc.kind}",
            cmd=shown(last.name),
        )  # fmt: skip


def check_syntax(
    cmds: Sequence[Command], tokens: Sequence[Token], sc: Scriptlet, result: Result
) -> None:
    stack: list[tuple[str, int]] = []
    parens = 0
    bad = False
    case_depth = 0
    for t in tokens:
        if not t.op and t.text == "case":
            case_depth += 1
        elif not t.op and t.text == "esac" and case_depth:
            case_depth -= 1
        if t.op and t.text == "(":
            parens += 1
        elif t.op and t.text == ")":
            if parens:
                parens -= 1
            elif case_depth:
                continue  # the ")" that ends a case pattern
            if parens < 0:
                bad = True
                parens = 0
    for c in cmds:
        if not c.words:
            continue
        first = c.words[0]
        if first in KEYWORDS_OPEN:
            stack.append((first, c.line))
        elif first in KEYWORDS_CLOSE:
            want = KEYWORDS_CLOSE[first]
            if stack and (
                stack[-1][0] == want or stack[-1][0] in (want if isinstance(want, tuple) else ())
            ):
                stack.pop()
            else:
                bad = True
        if first == "{":
            stack.append(("{", c.line))
        elif first == "}":
            if stack and stack[-1][0] == "{":
                stack.pop()
            else:
                bad = True
    if stack or parens or bad:
        line = stack[-1][1] if stack else sc.line
        result.add(
            "shell-syntax", severity_for(sc), line,
            N_(
                "{scriptlet} has shell code whose brackets or if/fi or do/done "
                "do not match: the shell stops with an error."
            ),
            N_("Balance the brackets and the if/fi, for/done and case/esac words."),
            scriptlet=f"%{sc.kind}",
        )  # fmt: skip


# --- running --------------------------------------------------------------------------

SYSUSERS_LINE = re.compile(r"^\s*([ugmr])\s+(\S+)(?:\s+(\S+))?")


def safe_relative(name: str) -> bool:
    p = PurePosixPath(name)
    return bool(name) and not p.is_absolute() and ".." not in p.parts and "%" not in name


def read_side_file(folder: Path, name: str) -> bytes | None:
    """A file next to the spec (a -f body or a sysusers file), or None."""
    if not safe_relative(name):
        return None
    path = folder / name
    try:
        return read_regular(str(path), name)
    except (NotRegular, Unreadable):
        return None


def sysusers_names(data: bytes) -> set[str]:
    out: set[str] = set()
    for raw in data.decode("utf-8", errors="replace").splitlines():
        m = SYSUSERS_LINE.match(raw)
        if not m or raw.lstrip().startswith("#"):
            continue
        kind, a = m.group(1), m.group(2)
        if kind in ("u", "g") and not a.isdigit():
            out.add(a.split(":")[0])
        elif kind == "g":
            out.add(a)
    return out


REPO_SYSUSERS: dict[str, list[Path]] | None = None


def find_sysusers(spec: Spec, name: str) -> bytes | None:
    """The sysusers file next to the spec, or, for a spec of this repository, the tracked
    file of the repo with the same name (the sources are packed from their code folders)."""
    global REPO_SYSUSERS
    base = PurePosixPath(name).name
    data = read_side_file(spec.folder, name) or read_side_file(spec.folder, base)
    if data is not None:
        return data
    try:
        inside = spec.folder.resolve().is_relative_to(ROOT.resolve())
    except OSError:
        inside = False
    if not inside:
        return None
    if REPO_SYSUSERS is None:
        REPO_SYSUSERS = {}
        try:
            done = subprocess.run(
                ["git", "ls-files", "-z", "--", "*.sysusers"],
                cwd=ROOT, capture_output=True, check=True, timeout=60,
            )  # fmt: skip
            for raw in done.stdout.split(b"\0"):
                rel = raw.decode("utf-8", errors="surrogateescape")
                if rel:
                    REPO_SYSUSERS.setdefault(PurePosixPath(rel).name, []).append(ROOT / rel)
        except (OSError, subprocess.SubprocessError):
            pass
    found = REPO_SYSUSERS.get(base, [])
    if len(found) != 1:
        return None
    try:
        return read_regular(str(found[0]), base)
    except (NotRegular, Unreadable):
        return None


def attach_bodies(spec: Spec, result: Result, notes: bool) -> None:
    read_count = 0
    for sc in spec.scriptlets:
        if sc.body_file is None:
            continue
        fname = expand(sc.body_file, spec.macros)
        base = PurePosixPath(fname).name
        data = read_side_file(spec.folder, base) if read_count < MAX_BODY_FILES else None
        if data is not None:
            read_count += 1
            sub = Result(f"{spec.display}:{shown(base)}")
            lines = decode(data, sub)
            for f in sub.findings:
                result.findings.append(f)
            extra = [BodyLine(t, n, base) for n, t in enumerate(lines, 1)]
            sc.body = extra + sc.body
            continue
        sc.body_file = base
        if base in spec.generated or fname in spec.generated:
            if notes:
                result.add(
                    "generated", NOTE, sc.line,
                    N_(
                        "{scriptlet} -f {file}: the file is made by "
                        "%sysusers_generate_pre at build time and is not in the repository, "
                        "so it was not read."
                    ),
                    N_(
                        "Build the package and check the generated scriptlet, or "
                        "trust sysuser-tools."
                    ),
                    scriptlet=f"%{sc.kind}",
                    file=shown(base),
                )  # fmt: skip
            continue
        sc.body_read = False
        result.add(
            "file-body", WARNING, sc.line,
            N_(
                "{scriptlet} -f {file}: the file is not next to the spec, so "
                "the body of the scriptlet was not read."
            ),
            N_("Put the file next to the spec, or keep the scriptlet in the spec."),
            scriptlet=f"%{sc.kind}",
            file=shown(base),
        )  # fmt: skip


def collect_users(spec: Spec) -> None:
    for name, _ in spec.sysusers_files:
        data = find_sysusers(spec, name)
        if data is not None:
            spec.users |= sysusers_names(data)
    for sc in spec.scriptlets:
        if sc.interpreter != "sh":
            continue
        tokens, _ = scan_shell(sc.body, Result(spec.display), spec.macros)
        for c in commands_of(tokens):
            name, args = command_name(c)
            if name in USER_ADD:
                who = user_operand(name, args)
                if who and "%" not in who and "$" not in who:
                    spec.users.add(who)


def check_spec_scriptlets(
    spec: Spec, result: Result, owners: Mapping[str, str], notes: bool
) -> None:
    seen: dict[tuple[str, str], int] = {}
    for sc in spec.scriptlets:
        key = (sc.kind, sc.package)
        if key in seen and sc.kind in SCRIPTLETS:
            result.add(
                "repeated-scriptlet", WARNING, sc.line,
                N_("{scriptlet} for {pkg} is given more than once (first on line {first})."),
                N_("Keep one scriptlet of each kind per package: rpm uses one of them."),
                scriptlet=f"%{sc.kind}",
                pkg=shown(sc.package),
                first=seen[key],
            )  # fmt: skip
        seen.setdefault(key, sc.line)
    # lookalike section names are found in parse
    for sc in spec.scriptlets:
        check_scriptlet(spec, sc, result, owners, notes)


def lookalike_sections(lines: Sequence[str], result: Result) -> None:
    for number, line in enumerate(lines, 1):
        s = line.strip()
        if not s.startswith("%"):
            continue
        word = s[1:].split()[0] if len(s) > 1 else ""
        if word.isascii():
            continue
        folded = fold(word)
        if folded != word and folded in (SCRIPTLETS | TRIGGERS | OTHER_SECTIONS):
            result.add(
                "lookalike", ERROR, number,
                N_(
                    "The section name {word} is written with letters of another "
                    "alphabet and only looks like %{name}."
                ),
                N_("Write section names with plain Latin letters."),
                word=shown("%" + word),
                name=folded,
            )  # fmt: skip


def lint_files(paths: Sequence[tuple[str, str]], notes: bool = False) -> list[Result]:
    """paths: (path on disk, name to show)."""
    results: list[Result] = []
    specs: list[tuple[Spec, Result]] = []
    for path, display in paths:
        result = Result(display)
        results.append(result)
        try:
            data = read_regular(path, display)
        except NotRegular:
            result.add(
                "not-regular", ERROR, 0,
                N_("It is not an ordinary file, or it is a symbolic link."),
                N_("Give a spec file."),
            )  # fmt: skip
            continue
        if len(data) > MAX_BYTES:
            result.add(
                "limit", ERROR, 0,
                N_("The file is larger than {limit} bytes, so it was not read."),
                N_("A real spec file is a few KiB; check where this file comes from."),
                limit=MAX_BYTES,
            )  # fmt: skip
            continue
        lines = decode(data, result)
        spec = parse_spec(lines, path, display)
        result.spec = spec
        lookalike_sections(lines, result)
        attach_bodies(spec, result, notes)
        collect_users(spec)
        specs.append((spec, result))
    owners: dict[str, str] = {}
    for spec, _ in specs:
        for u in sorted(spec.users):
            owners.setdefault(u, spec.name)
    for spec, result in specs:
        check_spec_scriptlets(spec, result, owners, notes)
        result.findings.sort(key=lambda f: (f.line, f.rule, f.message))
    return results


def tracked_specs(root: Path) -> list[str]:
    done = subprocess.run(
        ["git", "ls-files", "-z", "--", f"{PACKAGES}/"],
        cwd=root, capture_output=True, check=True, timeout=60,
    )  # fmt: skip
    out = []
    for raw in done.stdout.split(b"\0"):
        name = raw.decode("utf-8", errors="surrogateescape")
        if name.endswith(".spec") and name.startswith(PACKAGES + "/"):
            out.append(name)
    return sorted(out)


def expand_args(args: Sequence[str]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for a in args:
        if os.path.isdir(a) and not os.path.islink(a):
            for child in sorted(Path(a).rglob("*.spec")):
                out.append((str(child), str(child)))
        else:
            out.append((a, a))
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="check_rpm_scriptlets.py",
        description="Linter of the scriptlets of RPM spec files. Reads only the files given.",
    )
    p.add_argument("files", nargs="*", metavar="FILE")
    p.add_argument("--format", choices=("text", "json"), default="text")
    p.add_argument("--strict", action="store_true", help="warnings give the exit code 1 too")
    p.add_argument("--notes", action="store_true", help="also print notes")
    p.add_argument("--lang", help="language of the messages (one of the 15 supported languages)")
    p.add_argument("--localedir")
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as stop:
        return 0 if stop.code == 0 else 2
    if args.lang is not None and args.lang not in LANGUAGES:
        print("error: --lang is not one of the supported languages", file=sys.stderr)
        return 2
    if any("\0" in name for name in args.files):
        print("error: a file name has a NUL character", file=sys.stderr)
        return 2
    translate = Translator(args.lang, args.localedir)
    try:
        if args.files:
            paths = expand_args(args.files)
        else:
            try:
                paths = [(str(ROOT / n), n) for n in tracked_specs(ROOT)]
            except (OSError, subprocess.SubprocessError) as err:
                print(f"cannot list files with git ls-files: {type(err).__name__}", file=sys.stderr)
                return 2
        if len(paths) > MAX_FILES:
            print(f"error: more than {MAX_FILES} files", file=sys.stderr)
            return 2
        results = lint_files(paths, args.notes)
    except Unreadable as err:
        print(str(err), file=sys.stderr)
        return 2
    errors = sum(1 for r in results for f in r.findings if f.severity == ERROR)
    warnings = sum(1 for r in results for f in r.findings if f.severity == WARNING)
    skipped = sum(r.skipped for r in results)
    if args.format == "json":
        print(
            json.dumps(
                {
                    "files": len(results),
                    "errors": errors,
                    "warnings": warnings,
                    "not_shown": skipped,
                    "findings": [
                        f.to_dict()
                        for r in results
                        for f in r.findings
                        if args.notes or f.severity != NOTE
                    ],
                },
                indent=2,
                ensure_ascii=True,
            )
        )
    else:
        for r in results:
            for f in r.findings:
                if f.severity == NOTE and not args.notes:
                    continue
                print(f.text(translate), file=sys.stderr)
            if r.skipped:
                print(f"{shown(r.display, 200)}: {r.skipped} more findings are not shown",
                      file=sys.stderr)  # fmt: skip
        print(f"{len(results)} files checked: {errors} errors, {warnings} warnings")
    return 1 if errors or (args.strict and warnings) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
