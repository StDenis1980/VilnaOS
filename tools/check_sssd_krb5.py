#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline linter for sssd.conf and krb5.conf (wave 10, D176).

Reads the files it is given, with a parser of its own (not configparser: krb5.conf has the
same key many times, nested { } sections, include lines and "*" marks), applies the security
rules below and prints every finding with the line, the severity and a piece of advice.
It changes nothing, runs nothing (except "git ls-files" when no file is given) and reads
nothing from the network.

Which file is which: sssd.conf, a file of sssd/conf.d (SSSD) or krb5.conf, a file of
krb5.conf.d (Kerberos) are known by their names; any other name is told apart by its section
names ([sssd], [domain/x] ... or [libdefaults], [realms] ...), or by --kind sssd|krb5.

Rules for SSSD (sssd-ldap(5), sssd.conf(5), checked 15.12.2026):

* enumerate: enumerate = true in a domain (warning: the size of the domain is not known
  offline; --allow-enumerate NAME says that a domain is small);
* tls-reqcert: ldap_tls_reqcert = never or allow (error: the server certificate is not
  checked); an unknown value is a warning;
* start-tls-off: ldap_id_use_start_tls = false while the domain uses ldap:// URIs (error);
  ldap-plain-uri: ldap:// URIs and ldap_id_use_start_tls not set (warning: the default is true
  in current SSSD, older versions differ);
* plaintext-password: ldap_default_authtok holds a password (error), an obfuscated one
  (warning: obfuscation is not encryption); plaintext-secret: any other key that ends in
  password, passwd, secret or authtok and has a value (warning); url-credentials: user:password
  in a URL, in any file (error). A value is never printed;
* cache-credentials: cache_credentials = true and no offline_credentials_expiration (it is an
  option of [pam]) or 0 = no limit (warning); krb5_store_password_if_offline = true (warning);
* file-mode: sssd.conf and its snippets must have the mode 0600 (error);
* file-owner: with --live, a file that root does not own (error);
* unknown-section: a section SSSD does not know (warning);
* domains: a domain named in [sssd] domains has no [domain/x] section, or a [domain/x] section
  is not named there (warning); config_file_version other than 2 (warning).

Rules for Kerberos (krb5.conf(5) of MIT Kerberos 1.23, checked 15.12.2026):

* weak-crypto: allow_weak_crypto, allow_rc4 or allow_des3 true, or a des, des3 or rc4 type in
  permitted_enctypes, default_tkt_enctypes, default_tgs_enctypes, supported_enctypes or
  master_key_type, unless it is removed with "-" (error);
* url-credentials, plaintext-secret as above; unknown-section (warning); include: an include
  or includedir that is not an absolute path (warning; included files are not read: give them
  as files too); duplicate-key: default_realm or allow_weak_crypto twice in a section
  (warning; krb5 allows other keys many times, e.g. kdc);
* file-writable: krb5.conf that the group or others can write (error).

For both: syntax (error: a line that is not a section, comment or key = value; an unclosed
header or brace; a key outside a section), limit (error: more than 512 KiB, 20000 lines,
4096 characters in a line, 20000 keys, 2000 sections, 8 levels of { }), encoding (a NUL byte, a
byte order mark: error; bytes that are not UTF-8: warning), hidden-chars (control, invisible
or direction-changing characters in a line: warning). What the files hold is untrusted data:
names that are printed have their control and invisible characters escaped and are cut to 80
characters; nothing from a file is executed, put into a command or used as a path.

Several SSSD files are one configuration: give them in the order SSSD reads them (sssd.conf,
then the files of conf.d in alphabetical order); a later value overrides an earlier one.
With no file the tracked files of the repo that are named like that are checked (none today).

Run: python3 tools/check_sssd_krb5.py [--kind auto|sssd|krb5] [--format text|json]
         [--allow-enumerate DOMAIN] [--ignore-mode] [--live] [--strict] [--lang CODE --localedir DIR] [FILE ...]
With --live the files are the ones a running system reads, so their owner must be root; with
--strict a warning gives the exit code 1 too (CI does not use it: it checks the repo).
Exit code: 0 no error (warnings allowed), 1 errors found, 2 wrong call or a file that cannot
be read. Findings go to stderr, the summary line to stdout (--format json: all to stdout).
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOMAIN = "vilna-check-sssd-krb5"
LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip
ERROR, WARNING = "error", "warning"
SSSD, KRB5 = "sssd", "krb5"

MAX_BYTES = 512 * 1024  # a real sssd.conf or krb5.conf is a few KiB
MAX_LINES = 20000
MAX_LINE = 4096
MAX_ENTRIES = 20000
MAX_SECTIONS = 2000
MAX_DEPTH = 8  # levels of { } in krb5.conf; a real file has two or three
MAX_FINDINGS = 500  # per file; the rest is counted in one line
MAX_FILES = 200
SHOWN = 80  # characters of a name that are printed

SSSD_FIXED = frozenset(
    {
        "sssd",
        "nss",
        "pam",
        "sudo",
        "autofs",
        "ssh",
        "pac",
        "ifp",
        "session_recording",
        "kcm",
        "secrets",
    }
)
PROMPTING = frozenset({"password", "passkey", "cert_auth", "2fa", "2fa_single"})
KRB5_SECTIONS = frozenset(
    {
        "libdefaults", "realms", "domain_realm", "capaths", "appdefaults", "plugins",
        "logging", "login", "kdcdefaults", "dbdefaults", "dbmodules",
    }
)  # fmt: skip  # the first six are those of krb5.conf(5); the rest are kdc.conf ones it may hold
KRB5_SNIFF = frozenset(
    {"libdefaults", "realms", "domain_realm", "capaths", "appdefaults", "plugins"}
)
SSSD_SNIFF = frozenset({"sssd", "nss", "pam", "sudo", "autofs", "ssh", "pac", "ifp"})

ENCTYPE_KEYS = frozenset(
    {
        "permitted_enctypes", "default_tkt_enctypes", "default_tgs_enctypes",
        "supported_enctypes", "master_key_type",
    }
)  # fmt: skip
WEAK_FLAGS = frozenset({"allow_weak_crypto", "allow_rc4", "allow_des3"})
KRB5_SINGLE = frozenset({"default_realm", "allow_weak_crypto"})
SECRET_KEY = re.compile(r"(?:^|_)(?:password|passwd|secret|authtok)$")
URL_CREDENTIALS = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s@:]+:[^/\s@]+@")
HIDDEN = re.compile("[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
SECTION_NAME = re.compile(r"^\[([^\]]*)\]\s*(\*)?\s*(.*)$")
DIRECTIVE = re.compile(r"^(includedir|include)\s+([^=\s].*)$")

TRUE_SSSD = frozenset({"true"})
FALSE_SSSD = frozenset({"false"})
TRUE_KRB5 = frozenset({"y", "yes", "true", "t", "1", "on"})
FALSE_KRB5 = frozenset({"n", "no", "false", "nil", "0", "off"})


def N_(text: str) -> str:
    """Marks an English sentence as a gettext key without translating it."""
    return text


class Translator:
    """gettext of the domain vilna-check-sssd-krb5; without a catalogue the English key is used."""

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


@dataclass(frozen=True)
class Entry:
    file: int  # the index of the file in the run
    line: int
    section: str
    path: tuple[str, ...]  # the names of the { } sections around it (krb5.conf)
    key: str
    value: str


@dataclass
class Parsed:
    index: int
    display: str
    kind: str | None = None
    mode: int | None = None
    uid: int | None = None
    entries: list[Entry] = field(default_factory=list)
    sections: list[tuple[str, int]] = field(default_factory=list)  # (name, line)
    includes: list[tuple[int, str, str]] = field(default_factory=list)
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


def read_file(path: str, index: int) -> tuple[Parsed, list[str] | None]:
    """The lines of a regular file (never a link, a pipe or a device) and its mode.

    The lines are None when the file was refused or is over a limit; the reason is a finding."""
    parsed = Parsed(index, path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as err:
        if err.errno == errno.ELOOP:
            parsed.add(
                "not-regular", ERROR, 0,
                N_("The file is a symbolic link."),
                N_("Give the real file, so that what is read is what the system reads."),
            )  # fmt: skip
            return parsed, None
        raise Unreadable(
            f"{shown(path, 200)}: cannot read the file ({errno.errorcode.get(err.errno or 0, '?')})"
        ) from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            parsed.add(
                "not-regular", ERROR, 0,
                N_("It is not an ordinary file (a folder, a pipe or a device)."),
                N_("Give a configuration file."),
            )  # fmt: skip
            return parsed, None
        parsed.mode = stat.S_IMODE(info.st_mode)
        parsed.uid = info.st_uid
        chunks, total = [], 0
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError as err:
                raise Unreadable(f"{shown(path, 200)}: cannot read the file") from err
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_BYTES:
                parsed.add(
                    "limit", ERROR, 0,
                    N_("The file is larger than {limit} bytes, so it was not read."),
                    N_("A real configuration file is a few KiB; check where this file comes from."),
                    limit=MAX_BYTES,
                )  # fmt: skip
                return parsed, None
            chunks.append(chunk)
    finally:
        os.close(fd)
    return parsed, decode(b"".join(chunks), parsed)


def decode(data: bytes, parsed: Parsed) -> list[str] | None:
    """Text lines of the bytes; a BOM, a NUL byte and bytes that are not UTF-8 are findings."""
    if data.startswith(b"\xef\xbb\xbf"):
        parsed.add(
            "encoding", ERROR, 1,
            N_(
                "The file starts with a byte order mark, so the first line is not read "
                "as it is written."
            ),
            N_("Save the file as UTF-8 without a byte order mark."),
        )  # fmt: skip
        data = data[3:]
    raw_lines = data.split(b"\n")
    if len(raw_lines) > MAX_LINES + 1:
        parsed.add(
            "limit", ERROR, MAX_LINES + 1,
            N_("The file has more than {limit} lines; the rest was not read."),
            N_("A real configuration file is a few hundred lines at most."),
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
            parsed.add(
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
                parsed.add(
                    "encoding", WARNING, number,
                    N_("The line holds bytes that are not UTF-8."),
                    N_("Save the file as UTF-8."),
                )  # fmt: skip
        text = text.replace("\0", "\ufffd")
        if len(text) > MAX_LINE:
            parsed.add(
                "limit", ERROR, number,
                N_("The line is longer than {limit} characters; it was not read."),
                N_("Split it or remove it."),
                limit=MAX_LINE,
            )  # fmt: skip
            text = ""
        elif any(unicodedata.category(c)[0] == "C" and c != "\t" for c in text) or HIDDEN.search(
            text
        ):
            parsed.add(
                "hidden-chars", WARNING, number,
                N_("The line holds control, invisible or direction-changing characters."),
                N_("Remove them: they can make a line look different from what is read."),
            )  # fmt: skip
        lines.append(text)
    return lines


# --- the parsers ----------------------------------------------------------------------


def parse_ini(lines: Sequence[str], parsed: Parsed) -> None:
    """The ini syntax of sssd.conf (sssd.conf(5): # and ; start a comment line, inline comments
    are not supported). A line that starts with a blank continues the value before it."""
    section: str | None = None
    last: int | None = None  # index in parsed.entries of the key a continuation extends
    seen_sections: dict[str, int] = {}
    seen_keys: dict[tuple[str, str], int] = {}
    for number, line in enumerate(lines, 1):
        text = line.strip()
        if not text:
            last = None
            continue
        if text[0] in "#;":
            continue
        if line[0] in " \t" and last is not None:
            old = parsed.entries[last]
            parsed.entries[last] = Entry(
                old.file,
                old.line,
                old.section,
                old.path,
                old.key,
                (old.value + " " + text)[:MAX_LINE],
            )
            if "=" in text:
                parsed.add(
                    "continuation", WARNING, number,
                    N_(
                        "An indented line follows a key: SSSD reads it as a part of the value "
                        "above."
                    ),
                    N_("Start a new key at the beginning of the line."),
                )  # fmt: skip
            continue
        last = None
        if text.startswith("["):
            end = text.find("]")
            if end < 0:
                parsed.add(
                    "syntax", ERROR, number,
                    N_("A section header is not closed with ]."),
                    N_("Write the header as [name]."),
                )  # fmt: skip
                section = None
                continue
            name = text[1:end].strip()
            if text[end + 1 :].strip():
                parsed.add(
                    "syntax", ERROR, number,
                    N_("There is text after the closing ] of a section header."),
                    N_("Put the text on a line of its own, as a comment starting with #."),
                )  # fmt: skip
            if not name:
                parsed.add(
                    "syntax", ERROR, number,
                    N_("A section has no name."),
                    N_("Write the header as [name]."),
                )  # fmt: skip
                section = None
                continue
            if len(parsed.sections) >= MAX_SECTIONS:
                parsed.add(
                    "limit", ERROR, number,
                    N_("The file has more than {limit} sections; the rest was not read."),
                    N_("A real configuration file has a few sections."),
                    limit=MAX_SECTIONS,
                )  # fmt: skip
                return
            if name in seen_sections:
                parsed.add(
                    "duplicate-section", WARNING, number,
                    N_("The section [{name}] appears again (first at line {first})."),
                    N_("Keep each section once, so that it is clear which keys are used."),
                    name=shown(name),
                    first=seen_sections[name],
                )  # fmt: skip
            else:
                seen_sections[name] = number
            parsed.sections.append((name, number))
            section = name
            continue
        key, sep, value = text.partition("=")
        key, value = key.strip(), value.strip()
        if not sep:
            parsed.add(
                "syntax", ERROR, number,
                N_("The line is not a section header, a comment or key = value."),
                N_("Write key = value, or start a comment with #."),
            )  # fmt: skip
            continue
        if not key:
            parsed.add(
                "syntax", ERROR, number,
                N_("A key has no name."),
                N_("Write key = value."),
            )  # fmt: skip
            continue
        if section is None:
            parsed.add(
                "syntax", ERROR, number,
                N_("The key is outside any section."),
                N_("Put it under a section header such as [domain/example.test]."),
            )  # fmt: skip
            continue
        if len(parsed.entries) >= MAX_ENTRIES:
            parsed.add(
                "limit", ERROR, number,
                N_("The file has more than {limit} keys; the rest was not read."),
                N_("A real configuration file has a few dozen keys."),
                limit=MAX_ENTRIES,
            )  # fmt: skip
            return
        mark = (section, key.lower())
        if mark in seen_keys:
            parsed.add(
                "duplicate-key", WARNING, number,
                N_(
                    "The key {key} is set again in [{name}] (first at line {first}); the "
                    "last value is used."
                ),
                N_("Keep one line per key."),
                key=shown(key),
                name=shown(section),
                first=seen_keys[mark],
            )  # fmt: skip
        seen_keys[mark] = number
        parsed.entries.append(Entry(parsed.index, number, section, (), key, value))
        last = len(parsed.entries) - 1


def parse_krb5(lines: Sequence[str], parsed: Parsed) -> None:
    """The syntax of krb5.conf: [section] (with a * after ] for a final one), tag = value,
    tag = { ... } sections that nest, include and includedir lines. A key may appear many
    times. Included files are not read."""
    section: str | None = None
    stack: list[tuple[str, int]] = []
    for number, line in enumerate(lines, 1):
        text = line.strip()
        if not text or text[0] in "#;":
            continue
        directive = DIRECTIVE.match(text)
        if directive and "=" not in text.split()[0]:
            parsed.includes.append((number, directive.group(1), directive.group(2).strip()))
            continue
        if text.startswith("["):
            m = SECTION_NAME.match(text)
            if not m or "]" not in text:
                parsed.add(
                    "syntax", ERROR, number,
                    N_("A section header is not closed with ]."),
                    N_("Write the header as [name]."),
                )  # fmt: skip
                continue
            if m.group(3).strip():
                parsed.add(
                    "syntax", ERROR, number,
                    N_("There is text after the closing ] of a section header."),
                    N_("Put the text on a line of its own, as a comment starting with #."),
                )  # fmt: skip
            if stack:
                parsed.add(
                    "syntax", ERROR, number,
                    N_(
                        "A section starts inside a brace block that was opened at line {opened} "
                        "and not closed."
                    ),
                    N_("Close the brace block before the next section."),
                    opened=stack[-1][1],
                )  # fmt: skip
                stack.clear()
            if len(parsed.sections) >= MAX_SECTIONS:
                parsed.add(
                    "limit", ERROR, number,
                    N_("The file has more than {limit} sections; the rest was not read."),
                    N_("A real configuration file has a few sections."),
                    limit=MAX_SECTIONS,
                )  # fmt: skip
                return
            section = m.group(1).strip()
            parsed.sections.append((section, number))
            continue
        if text.startswith("}"):
            rest = text[1:].strip()
            if rest not in ("", "*"):
                parsed.add(
                    "syntax", ERROR, number,
                    N_("There is text after a closing brace."),
                    N_("Put the text on a line of its own, as a comment starting with #."),
                )  # fmt: skip
            if stack:
                stack.pop()
            else:
                parsed.add(
                    "syntax", ERROR, number,
                    N_("A closing brace closes nothing."),
                    N_("Remove it, or add the opening brace it belongs to."),
                )  # fmt: skip
            continue
        tag, sep, value = text.partition("=")
        tag, value = tag.strip().rstrip("*").strip(), value.strip()
        if not sep or not tag:
            parsed.add(
                "syntax", ERROR, number,
                N_("The line is not a section header, a comment, key = value or a closing brace."),
                N_("Write key = value, or start a comment with #."),
            )  # fmt: skip
            continue
        if section is None:
            parsed.add(
                "syntax", ERROR, number,
                N_("The key is outside any section."),
                N_("Put it under a section header such as [libdefaults]."),
            )  # fmt: skip
            continue
        if value == "{":
            if len(stack) >= MAX_DEPTH:
                parsed.add(
                    "limit", ERROR, number,
                    N_("Braces are nested deeper than {limit} levels; the rest was not read."),
                    N_("A real file nests two or three levels."),
                    limit=MAX_DEPTH,
                )  # fmt: skip
                return
            stack.append((tag, number))
            continue
        if len(parsed.entries) >= MAX_ENTRIES:
            parsed.add(
                "limit", ERROR, number,
                N_("The file has more than {limit} keys; the rest was not read."),
                N_("A real configuration file has a few dozen keys."),
                limit=MAX_ENTRIES,
            )  # fmt: skip
            return
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        parsed.entries.append(
            Entry(parsed.index, number, section, tuple(name for name, _ in stack), tag, value)
        )
    for name, opened in stack:
        parsed.add(
            "syntax", ERROR, opened,
            N_("The brace block {name} is never closed."),
            N_("Add the closing brace."),
            name=shown(name),
        )  # fmt: skip


# --- kinds ------------------------------------------------------------------------------


def kind_by_name(path: str) -> str | None:
    parts = [p for p in os.path.normpath(path).split(os.sep) if p]
    base = parts[-1] if parts else ""
    parent = parts[-2] if len(parts) > 1 else ""
    grand = parts[-3] if len(parts) > 2 else ""
    if base == "sssd.conf" or (parent == "conf.d" and grand == "sssd" and base.endswith(".conf")):
        return SSSD
    if base == "krb5.conf" or parent.endswith("krb5.conf.d"):
        return KRB5
    return None


def sniff_kind(lines: Sequence[str]) -> str | None:
    """sssd or krb5 from the section names of the file; None when it says neither or both."""
    names = []
    for line in lines[:2000]:
        text = line.strip()
        if text.startswith("[") and "]" in text:
            names.append(text[1 : text.find("]")].strip())
    sssd = any(n in SSSD_SNIFF or n.startswith("domain/") for n in names)
    krb5 = any(n in KRB5_SNIFF for n in names)
    return SSSD if sssd and not krb5 else KRB5 if krb5 and not sssd else None


def sssd_section_known(name: str) -> bool:
    if name in SSSD_FIXED:
        return True
    parts = name.split("/")
    head, rest = parts[0], parts[1:]
    if any(not p.strip() for p in rest) or not rest:
        return False
    if head == "domain":
        return len(rest) <= 2
    if head == "application":
        return len(rest) == 1
    if head == "certmap":
        return len(rest) == 2
    if head == "prompting":
        return len(rest) <= 2 and rest[0] in PROMPTING
    return False


# --- the rules --------------------------------------------------------------------------


def as_bool(value: str, kind: str) -> bool | None:
    word = value.strip().lower()
    true, false = (TRUE_SSSD, FALSE_SSSD) if kind == SSSD else (TRUE_KRB5, FALSE_KRB5)
    return True if word in true else False if word in false else None


def weak_family(name: str) -> str | None:
    """des, des3 or rc4 for an encryption type or family of krb5.conf(5); None for the others."""
    name = name.strip().lower()
    if name.startswith("des3"):
        return "des3"
    if name == "des" or name.startswith("des-") or name.startswith("des_"):
        return "des"
    if name.startswith(("rc4", "arcfour")):
        return "rc4"
    return None


def secret_rules(entry: Entry, parsed: Parsed, kind: str) -> None:
    """Rules about secrets in any key: a value is never printed."""
    key = entry.key.lower()
    if URL_CREDENTIALS.search(entry.value):
        parsed.add(
            "url-credentials", ERROR, entry.line,
            N_("{key} holds a URL with a user name and a password."),
            N_(
                "Remove the password from the URL; use a keytab or a credential file "
                "with mode 0600."
            ),
            key=shown(entry.key),
        )  # fmt: skip
        return
    if key == "ldap_default_authtok" or not SECRET_KEY.search(key) or not entry.value:
        return
    parsed.add(
        "plaintext-secret", WARNING, entry.line,
        N_("{key} has a value: a password or a secret may stand in plain text in this file."),
        N_(
            "Keep secrets out of configuration files (a keytab, a credential file); "
            "if it is not a secret, rename the key."
        ),
        key=shown(entry.key),
    )  # fmt: skip


def check_krb5(parsed: Parsed) -> None:
    seen_single: dict[tuple[str, tuple[str, ...], str], int] = {}
    for name, line in parsed.sections:
        if name not in KRB5_SECTIONS:
            parsed.add(
                "unknown-section", WARNING, line,
                N_("Unknown section [{name}]."),
                N_("Check the spelling: Kerberos ignores a section it does not know."),
                name=shown(name),
            )  # fmt: skip
    for line, word, target in parsed.includes:
        if not target.startswith("/"):
            parsed.add(
                "include", WARNING, line,
                N_("{word} names a path that is not absolute; it is not followed."),
                N_("Write an absolute path (krb5.conf(5)) and check that file too."),
                word=word,
            )  # fmt: skip
    for e in parsed.entries:
        key = e.key.lower()
        secret_rules(e, parsed, KRB5)
        if key in WEAK_FLAGS and as_bool(e.value, KRB5):
            parsed.add(
                "weak-crypto", ERROR, e.line,
                N_("{key} is on: weak or deprecated encryption types are allowed."),
                N_(
                    "Set it to false, or remove the line, and fix the clients and services "
                    "that need it."
                ),
                key=shown(e.key),
            )  # fmt: skip
        elif key in WEAK_FLAGS and as_bool(e.value, KRB5) is None:
            parsed.add(
                "bad-boolean", WARNING, e.line,
                N_("{key} is not a boolean krb5.conf understands."),
                N_("Write true or false."),
                key=shown(e.key),
            )  # fmt: skip
        if key in ENCTYPE_KEYS:
            families: list[str] = []
            for token in re.split(r"[\s,]+", e.value):
                token = token.strip()
                if not token or token.startswith("-"):
                    continue
                family = weak_family(token.lstrip("+").split(":")[0])
                if family and family not in families:
                    families.append(family)
            for family in families:
                parsed.add(
                    "weak-crypto", ERROR, e.line,
                    N_("{key} lists the weak or deprecated encryption type family {family}."),
                    N_("Remove it, or write DEFAULT -{family} to take the defaults without it."),
                    key=shown(e.key),
                    family=family,
                )  # fmt: skip
        if key in KRB5_SINGLE:
            mark = (e.section, e.path, key)
            if mark in seen_single:
                parsed.add(
                    "duplicate-key", WARNING, e.line,
                    N_("{key} is set again (first at line {first}); krb5 may use the first value."),
                    N_("Keep one line for it."),
                    key=shown(e.key),
                    first=seen_single[mark],
                )  # fmt: skip
            else:
                seen_single[mark] = e.line
    if parsed.mode is not None and parsed.mode & 0o022:
        parsed.add(
            "file-writable", ERROR, 0,
            N_("The group or others can change this file (mode {mode})."),
            N_("Make it writable by the owner only: chmod 644 (or 600)."),
            mode=f"{parsed.mode:04o}",
        )  # fmt: skip


def check_sssd(files: Sequence[Parsed], allow_enumerate: frozenset[str]) -> None:
    """The rules of SSSD over the files as one configuration (the later file wins)."""
    effective: dict[tuple[str, str], Entry] = {}
    for parsed in files:
        for e in parsed.entries:
            effective[(e.section, e.key.lower())] = e
            secret_rules(e, parsed, SSSD)
    by_index = {p.index: p for p in files}
    section_line: dict[str, tuple[int, int]] = {}
    for parsed in files:
        for name, line in parsed.sections:
            section_line.setdefault(name, (parsed.index, line))
            if not sssd_section_known(name):
                parsed.add(
                    "unknown-section", WARNING, line,
                    N_("Unknown section [{name}]."),
                    N_("Check the spelling: SSSD ignores a section it does not know."),
                    name=shown(name),
                )  # fmt: skip
        if parsed.mode is not None and parsed.mode != 0o600:
            extra = bool(parsed.mode & 0o077)
            parsed.add(
                "file-mode", ERROR, 0,
                N_(
                    "The file mode is {mode}; SSSD wants 0600 and the file may hold a bind "
                    "password."
                )
                if extra
                else N_("The file mode is {mode}; SSSD wants 0600."),
                N_("chmod 600 the file, owned by root (or the SSSD user)."),
                mode=f"{parsed.mode:04o}",
            )  # fmt: skip

    def get(section: str, key: str) -> Entry | None:
        return effective.get((section, key))

    def report(entry: Entry, rule: str, severity: str, message: str, advice: str, **params) -> None:
        by_index[entry.file].add(rule, severity, entry.line, message, advice, **params)

    def is_true(entry: Entry | None) -> bool:
        return entry is not None and as_bool(entry.value, SSSD) is True

    def boolean(entry: Entry | None) -> bool | None:
        """The value of a boolean key; a value that is not TRUE or FALSE is a warning."""
        if entry is None:
            return None
        value = as_bool(entry.value, SSSD)
        if value is None:
            report(
                entry, "bad-boolean", WARNING,
                N_("{key} is not TRUE or FALSE, so SSSD does not read it as a boolean."),
                N_("Write true or false, and no comment on the same line."),
                key=shown(entry.key),
            )  # fmt: skip
        return value

    pam_expiry = get("pam", "offline_credentials_expiration")
    for name in sorted({n for (n, _k) in effective if n.startswith("domain/")}):
        label = shown(name.split("/", 1)[1])
        enumerate_ = get(name, "enumerate")
        if boolean(enumerate_) and enumerate_ and name.split("/")[1] not in allow_enumerate:
            report(
                enumerate_, "enumerate", WARNING,
                N_(
                    "Enumeration is on for the domain {domain}: SSSD downloads every user "
                    "and group of it."
                ),
                N_(
                    "Set enumerate = false unless the domain is small; --allow-enumerate "
                    "DOMAIN says that it is."
                ),
                domain=label,
            )  # fmt: skip
        reqcert = get(name, "ldap_tls_reqcert")
        if reqcert:
            word = reqcert.value.strip().lower()
            if word in ("never", "allow"):
                report(
                    reqcert, "tls-reqcert", ERROR,
                    N_(
                        "ldap_tls_reqcert = {value}: the certificate of the LDAP server is not "
                        "checked."
                    ),
                    N_(
                        "Use ldap_tls_reqcert = demand (or hard), with the CA certificate in "
                        "ldap_tls_cacert."
                    ),
                    value=word,
                )  # fmt: skip
            elif word not in ("try", "demand", "hard"):
                report(
                    reqcert, "tls-reqcert", WARNING,
                    N_("ldap_tls_reqcert has a value SSSD does not know."),
                    N_(
                        "Use demand, hard, try, allow or never (sssd-ldap(5)); demand or hard "
                        "is the safe choice."
                    ),
                )  # fmt: skip
        uris = []
        for key in ("ldap_uri", "ldap_backup_uri"):
            entry = get(name, key)
            if entry:
                uris += [u.strip().lower() for u in re.split(r"[,\s]+", entry.value) if u.strip()]
        plain = [u for u in uris if u.startswith("ldap://")]
        start_tls = get(name, "ldap_id_use_start_tls")
        start_value = boolean(start_tls)
        if start_tls and start_value is False:
            if plain or not uris:
                report(
                    start_tls, "start-tls-off", ERROR,
                    N_(
                        "Start TLS is off (ldap_id_use_start_tls = false) and ldap:// is used: "
                        "LDAP traffic, passwords included, can be read on the network."
                    ),
                    N_("Set ldap_id_use_start_tls = true, or use ldaps:// URIs."),
                )  # fmt: skip
            else:
                report(
                    start_tls, "start-tls-off", WARNING,
                    N_(
                        "ldap_id_use_start_tls = false has no effect with ldaps:// URIs only, "
                        "and it is unsafe if copied to an ldap:// domain."
                    ),
                    N_("Remove the line."),
                )  # fmt: skip
        elif plain and start_tls is None:
            uri_entry = get(name, "ldap_uri") or get(name, "ldap_backup_uri")
            if uri_entry:
                report(
                    uri_entry, "ldap-plain-uri", WARNING,
                    N_(
                        "ldap:// is used and ldap_id_use_start_tls is not set; the default is "
                        "true in current SSSD, but older versions differ."
                    ),
                    N_("Set ldap_id_use_start_tls = true, or use ldaps://."),
                )  # fmt: skip
        authtok = get(name, "ldap_default_authtok")
        if authtok and authtok.value:
            kind_entry = get(name, "ldap_default_authtok_type")
            obfuscated = (
                kind_entry is not None and kind_entry.value.strip().lower() == "obfuscated_password"
            )
            if obfuscated:
                report(
                    authtok, "plaintext-password", WARNING,
                    N_(
                        "ldap_default_authtok is obfuscated, not encrypted: whoever can read "
                        "the file can recover the password."
                    ),
                    N_("Use a keytab (SASL GSSAPI) instead; keep the file at mode 0600."),
                )  # fmt: skip
            else:
                report(
                    authtok, "plaintext-password", ERROR,
                    N_("ldap_default_authtok holds a password in plain text."),
                    N_(
                        "Use a keytab (SASL GSSAPI) instead; if you must keep a password, use "
                        "sss_obfuscate and mode 0600."
                    ),
                )  # fmt: skip
        cache = get(name, "cache_credentials")
        if cache and boolean(cache):
            expiry_value = pam_expiry.value.strip() if pam_expiry else ""
            if (
                pam_expiry is None
                or expiry_value in ("", "0")
                or not expiry_value.isascii()
                or not expiry_value.isdigit()
            ):
                report(
                    cache, "cache-credentials", WARNING,
                    N_(
                        "cache_credentials is on and offline_credentials_expiration (in [pam]) "
                        "is not set or is 0: cached logins never expire."
                    ),
                    N_(
                        "Set offline_credentials_expiration in [pam] to a number of days that "
                        "you choose."
                    ),
                )  # fmt: skip
        store = get(name, "krb5_store_password_if_offline")
        if store and boolean(store):
            report(
                store, "offline-password", WARNING,
                N_(
                    "krb5_store_password_if_offline = true keeps the password of the person "
                    "while the server is offline."
                ),
                N_(
                    "Turn it off unless the person must get a Kerberos ticket after the "
                    "server is back."
                ),
            )  # fmt: skip
    sssd_domains = get("sssd", "domains")
    if sssd_domains:
        listed = [d.strip() for d in sssd_domains.value.split(",") if d.strip()]
        defined = {
            n.split("/", 1)[1]
            for n in section_line
            if n.startswith("domain/") and n.count("/") == 1
        }
        for domain in listed:
            if domain not in defined:
                report(
                    sssd_domains, "domains", WARNING,
                    N_(
                        "The domain {domain} is listed in [sssd] domains but has no "
                        "[domain/{domain}] section."
                    ),
                    N_("Add the section, or remove the name from the list."),
                    domain=shown(domain),
                )  # fmt: skip
        for domain in sorted(defined - set(listed)):
            index, line = section_line["domain/" + domain]
            by_index[index].add(
                "domains", WARNING, line,
                N_(
                    "The section [domain/{domain}] is not named in [sssd] domains, so SSSD "
                    "ignores it."
                ),
                N_("Add the domain to the domains list, or remove the section."),
                domain=shown(domain),
            )  # fmt: skip
    version = get("sssd", "config_file_version")
    if version and version.value.strip() != "2":
        report(
            version, "domains", WARNING,
            N_("config_file_version is not 2."),
            N_("Use config_file_version = 2, the current format."),
        )  # fmt: skip


# --- running ------------------------------------------------------------------------------


def lint(
    paths: Sequence[str],
    kind: str = "auto",
    allow_enumerate: Sequence[str] = (),
    check_mode: bool = True,
    kinds: Mapping[str, str] | None = None,
    check_owner: bool = False,
) -> list[Parsed]:
    """All findings for the files, as one Parsed per file (in the order given)."""
    results: list[Parsed] = []
    sssd_files: list[Parsed] = []
    for index, path in enumerate(paths):
        parsed, lines = read_file(path, index)
        results.append(parsed)
        if not check_mode:
            parsed.mode = None
        if check_owner and parsed.uid is not None and parsed.uid != 0:
            parsed.add(
                "file-owner", ERROR, 0,
                N_("The file is not owned by root."),
                N_("Run chown root:root on it: whoever owns it can change how the whole machine signs in."),
            )  # fmt: skip
        if lines is None:
            continue
        chosen = (
            kind
            if kind != "auto"
            else (kinds or {}).get(path) or kind_by_name(path) or sniff_kind(lines)
        )
        if chosen not in (SSSD, KRB5):
            parsed.add(
                "kind", ERROR, 0,
                N_("Cannot tell whether this is sssd.conf or krb5.conf."),
                N_("Use --kind sssd or --kind krb5."),
            )  # fmt: skip
            continue
        parsed.kind = chosen
        if chosen == SSSD:
            parse_ini(lines, parsed)
            sssd_files.append(parsed)
        else:
            parse_krb5(lines, parsed)
            check_krb5(parsed)
    if sssd_files:
        check_sssd(sssd_files, frozenset(allow_enumerate))
    for parsed in results:
        parsed.findings.sort(key=lambda f: (f.line, f.rule))
    return results


def tracked_files(root: Path) -> list[tuple[str, str]]:
    """The tracked files named like an sssd.conf or a krb5.conf, with their kind."""
    done = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True, timeout=60
    )
    found = []
    for raw in done.stdout.split(b"\0"):
        name = raw.decode("utf-8", errors="surrogateescape")
        kind = kind_by_name(name) if name else None
        if kind:
            found.append((name, kind))
    return found


def summary(results: Sequence[Parsed]) -> tuple[int, int]:
    errors = sum(1 for p in results for f in p.findings if f.severity == ERROR)
    warnings = sum(1 for p in results for f in p.findings if f.severity == WARNING)
    return errors, warnings


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="check_sssd_krb5.py",
        description="Offline linter for sssd.conf and krb5.conf. Reads only the files given.",
    )
    p.add_argument("files", nargs="*", metavar="FILE")
    p.add_argument("--kind", choices=("auto", SSSD, KRB5), default="auto")
    p.add_argument("--format", choices=("text", "json"), default="text")
    p.add_argument("--allow-enumerate", action="append", default=[], metavar="DOMAIN")
    p.add_argument("--ignore-mode", action="store_true", help="do not check the file mode (a copy)")
    p.add_argument(
        "--live",
        action="store_true",
        help="the files are the ones a running system reads: their owner must be root",
    )
    p.add_argument("--strict", action="store_true", help="warnings give the exit code 1 too")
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
    if len(args.files) > MAX_FILES:
        print(f"error: more than {MAX_FILES} files", file=sys.stderr)
        return 2
    translate = Translator(args.lang, args.localedir)
    try:
        if args.files:
            paths, kinds, check_mode = args.files, None, not args.ignore_mode
            if args.live and args.ignore_mode:
                print("error: --live and --ignore-mode do not go together", file=sys.stderr)
                return 2
        else:
            try:
                tracked = tracked_files(ROOT)
            except (OSError, subprocess.SubprocessError) as err:
                print(f"cannot list files with git ls-files: {type(err).__name__}", file=sys.stderr)
                return 2
            paths = [str(ROOT / name) for name, _ in tracked]
            kinds = {str(ROOT / name): kind for name, kind in tracked}
            check_mode = False  # git keeps no 0600: the mode of a checkout says nothing
        if args.live and not args.files:
            print("error: --live needs the files of the running system as arguments", file=sys.stderr)
            return 2
        results = lint(paths, args.kind, args.allow_enumerate, check_mode, kinds, args.live)
    except Unreadable as err:
        print(str(err), file=sys.stderr)
        return 2
    errors, warnings = summary(results)
    skipped = sum(p.skipped for p in results)
    if args.format == "json":
        findings = [f.to_dict() for p in results for f in p.findings]
        print(
            json.dumps(
                {
                    "files": len(results),
                    "errors": errors,
                    "warnings": warnings,
                    "not_shown": skipped,
                    "findings": findings,
                },
                indent=2,
                ensure_ascii=True,
            )
        )
    else:
        for p in results:
            for f in p.findings:
                print(f.text(translate), file=sys.stderr)
            if p.skipped:
                print(
                    f"{shown(p.display, 200)}: {p.skipped} more findings are not shown",
                    file=sys.stderr,
                )
        print(f"{len(results)} files checked: {errors} errors, {warnings} warnings")
    return 1 if errors or (args.strict and warnings) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
