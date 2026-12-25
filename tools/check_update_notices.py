#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lint the words of the update notice that the Vilna image shows.

After a background update the image shows its own notice,
``obs/packages/vilna-branding/vilna-update-notice`` (installed as
``/usr/libexec/vilna/update-notice``, issue #803). Its texts are the literal
dictionary ``TEXT``: one key per language, and for each language six strings
(title and body of a ready update, the "Restart" and "Later" buttons, title
and body of a failed update).

For every file the linter checks that:

* ``TEXT`` exists once at the top level, is a literal, and only literal
  strings are in it; a key that is not one of the 15 VilnaOS languages
  (ADR 0009: uk, en, es, pl, de, fr, it, ro, cs, lt, ca, ca@valencia, gl,
  eu, pt) is an error, and so is a repeated key;
* every one of the 15 languages is there, with six non-empty strings;
* no text is left in English: outside English, a string equal to the English
  one (letters and digits only, ignoring case) is an error; Catalan and
  Valencian may share a string, because Valencian falls back to Catalan;
* no technical jargon reaches the person: btrfs, snapshot(s) and their words
  in the other languages, snapper, transactional(-update), rollback, ostree,
  grub, systemd, zypper, rpm, flatpak, tukit, subvolume, written in Latin or
  in Cyrillic letters that look the same. Words are matched from their start;
* every text is valid for ``str.format``: braces are balanced, fields are
  named or numbered simply, and every translation has exactly the fields of
  the English text, with the same names and counts; printf fields
  (``%s``, ``%(name)s``) are checked the same way;
* the two buttons are short enough for a notification (at most 20
  characters, and at most twice the English label plus 4), one line, without
  trailing punctuation, not the same label twice and not only capitals;
  titles are at most 60 characters and bodies at most 200;
* no text has control, invisible or bidirectional characters, leading or
  trailing white space, double spaces, a line break, or letters that are not
  in NFC.

The script is only parsed (``ast.parse``), never imported or run.

Errors (``path:line: error: rule: message``) make the exit code 1. Warnings
(``path:line: warning: rule: message``) are listed but do not fail the check
unless ``--strict`` is given. Messages are English and go through gettext.

The linter only reads files. A file that is a symbolic link, a folder or
another special file is not followed and cannot be checked (exit code 2).
Nothing is written and nothing is read from the network.

The check is off unless ``VILNA_CHECK_UPDATE_NOTICES=1`` is set or
``--enable`` is given; without it the exit code is 2.

Run: VILNA_CHECK_UPDATE_NOTICES=1 python3 tools/check_update_notices.py [FILE ...]
Without FILE, ``obs/packages/vilna-branding/vilna-update-notice`` of this
repository is checked.
Exit code: 0 all good (warnings allowed), 1 problems found, 2 wrong call,
switched off, or an input that cannot be checked.
"""

from __future__ import annotations

import ast
import gettext
import os
import re
import stat
import string
import sys
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = "obs/packages/vilna-branding/vilna-update-notice"
ENABLE_ENV = "VILNA_CHECK_UPDATE_NOTICES"

MAX_FILE_BYTES = 256 * 1024
MAX_FILES = 100
MAX_NODES = 200_000
MAX_STRING = 4_000
MAX_BUTTON = 20
BUTTON_SLACK = 4
MAX_TITLE = 60
MAX_BODY = 200

_translation = gettext.translation("vilna-check-update-notices", fallback=True)


def _(message: str) -> str:
    """Translate a message for people (English source strings, gettext)."""
    return _translation.gettext(message)


# ADR 0009: the 15 languages of VilnaOS.
LANGUAGES: tuple[str, ...] = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)
SOURCE_LANGUAGE = "en"

# title, body, restart button, later button, failed title, failed body
FIELDS: tuple[str, ...] = ("title", "body", "restart", "later", "failed-title", "failed-body")
BUTTONS = (2, 3)
TITLES = (0, 4)

# Technical words that a person should not read in the notice. Latin words
# are matched from the start of a word, so "snapshots" and "transactional"
# are caught too. The localized words for "snapshot" follow the glossary
# (tools/glossary.toml, term "snapshot"), as word starts.
JARGON_LATIN: tuple[str, ...] = (
    "btrfs",
    "snapshot",
    "snapper",
    "transactional",
    "rollback",
    "ostree",
    "grub",
    "systemd",
    "zypper",
    "rpm",
    "flatpak",
    "tukit",
    "subvolume",
)
JARGON_LOCAL: tuple[str, ...] = (
    "знім",  # uk
    "снапшот",  # uk, forbidden by the glossary
    "снепшот",  # uk, a misspelling of the forbidden loanword
    "instantánea",  # es, gl
    "migawk",  # pl
    "schnappschuss",  # de
    "instantané",  # fr
    "istantane",  # it
    "instantaneu",  # ro
    "snímk",  # cs
    "snímek",  # cs
    "momentin",  # lt
    "instantàni",  # ca
    "instantâneo",  # pt
)
# "argazki" (eu, the glossary's word for snapshot) also means "photo" in
# Basque, so it is only a warning.
JARGON_LOCAL_WARN: tuple[str, ...] = ("argazki",)

# Cyrillic and Greek letters that look like Latin ones, folded before the
# jargon search so that "btгfs" or "ѕnapshot" do not slip through.
LOOKALIKE = str.maketrans(
    {
        "а": "a",
        "е": "e",
        "о": "o",
        "р": "p",
        "с": "c",
        "у": "y",
        "х": "x",
        "і": "i",
        "ѕ": "s",
        "ј": "j",
        "һ": "h",
        "ԁ": "d",
        "ԛ": "q",
        "ԝ": "w",
        "Α": "a",
        "α": "a",
        "Β": "b",
        "ο": "o",
        "ρ": "p",
        "τ": "t",
    }
)


class InputError(Exception):
    """The input cannot be checked (exit code 2)."""


class _NotUtf8(Exception):
    def __init__(self, line: int) -> None:
        super().__init__(line)
        self.line = line


@dataclass
class Finding:
    path: str
    line: int
    rule: str
    message: str
    warning: bool = False

    def __str__(self) -> str:
        level = "warning" if self.warning else "error"
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: {level}: {self.rule}: {self.message}"


def show(value: object) -> str:
    """A short, safe representation of a value for a message."""
    text = value if isinstance(value, str) else repr(value)
    text = "".join(ch if ch.isprintable() else "?" for ch in text)
    return text if len(text) <= 80 else text[:77] + "..."


def letters(text: str) -> str:
    """Letters and digits only, lower case: for comparing with English."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in folded if ch.isalnum())


# ------------------------------------------------------------------ reading TEXT


@dataclass
class Entry:
    key: str
    line: int
    values: list[tuple[object, int]] | None  # None: not a tuple or list of literals
    problem: str = ""


def _targets_text(node: ast.stmt) -> bool:
    if isinstance(node, ast.Assign):
        return any(isinstance(t, ast.Name) and t.id == "TEXT" for t in node.targets)
    if isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        return isinstance(node.target, ast.Name) and node.target.id == "TEXT"
    return False


def _literal_str(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def find_text(tree: ast.Module) -> tuple[list[ast.stmt], list[Entry] | None, str]:
    """Top-level statements that bind TEXT, its entries, and a problem."""
    bound = [node for node in tree.body if _targets_text(node)]
    if not bound:
        return bound, None, "missing"
    if len(bound) > 1:
        return bound, None, "rebound"
    node = bound[0]
    if isinstance(node, ast.AugAssign):
        return bound, None, "augmented"
    value = node.value
    if value is None or not isinstance(value, ast.Dict):
        return bound, None, "not-dict"
    entries: list[Entry] = []
    for key_node, value_node in zip(value.keys, value.values, strict=True):
        if key_node is None:
            entries.append(Entry("", value_node.lineno, None, "unpacked"))
            continue
        key = _literal_str(key_node)
        if key is None:
            entries.append(Entry("", key_node.lineno, None, "key-not-string"))
            continue
        if not isinstance(value_node, (ast.Tuple, ast.List)):
            entries.append(Entry(key, key_node.lineno, None, "value-not-tuple"))
            continue
        values: list[tuple[object, int]] = []
        problem = ""
        for item in value_node.elts:
            text = _literal_str(item)
            if text is None:
                problem = "item-not-string"
                values.append((item, item.lineno))
            else:
                values.append((text, item.lineno))
        entries.append(Entry(key, key_node.lineno, values, problem))
    return bound, entries, ""


# ------------------------------------------------------------------ placeholders


@dataclass
class Placeholders:
    fields: Counter[str]
    printf: Counter[str]
    broken: list[str]


_PRINTF = re.compile(
    r"%(?:\((?P<name>[^)]*)\))?(?P<flags>[-+#0]*)(?P<width>\d+|\*)?"
    r"(?:\.(?P<prec>\d+|\*))?(?P<length>[hlL])?(?P<type>[diouxXeEfFgGcrsa%])"
)
_NAME = re.compile(r"[^\W\d]\w*")


def placeholders(text: str) -> Placeholders:
    fields: Counter[str] = Counter()
    broken: list[str] = []
    try:
        parts = list(string.Formatter().parse(text))
    except ValueError as err:
        broken.append(str(err))
        parts = []
    auto = 0
    for _literal, name, spec, conversion in parts:
        if name is None:
            continue
        if spec and ("{" in spec or "}" in spec):
            broken.append("nested braces in a format specification")
        if conversion not in (None, "s", "r", "a"):
            broken.append(f"unknown conversion !{conversion}")
        if name == "":
            fields[str(auto)] += 1
            auto += 1
        elif name.isascii() and name.isdigit():
            fields[str(int(name))] += 1
        elif _NAME.fullmatch(name):
            fields[name] += 1
        else:
            broken.append(f"unsupported field {{{show(name)}}}")
    printf: Counter[str] = Counter()
    pos = 0
    while True:
        idx = text.find("%", pos)
        if idx < 0:
            break
        match = _PRINTF.match(text, idx)
        if match is None:
            if idx + 1 >= len(text) or text[idx + 1] in " \t.,;:)":
                pos = idx + 1  # a plain percent sign, as in "50 %"
                continue
            broken.append("a % that is not a placeholder or %%")
            pos = idx + 1
            continue
        if match.group("type") != "%":
            key = match.group("name")
            kind = match.group("type")
            printf[f"({key}){kind}" if key is not None else kind] += 1
        pos = match.end()
    return Placeholders(fields, printf, broken)


def describe(counter: Counter[str], printf: bool = False) -> str:
    items = []
    for key in sorted(counter):
        label = f"%{key}" if printf else "{" + key + "}"
        items.append(label if counter[key] == 1 else f"{label} x{counter[key]}")
    return ", ".join(items) if items else "none"


# ------------------------------------------------------------------ the checker


def _word_start(haystack: str, needle: str) -> bool:
    start = 0
    while True:
        idx = haystack.find(needle, start)
        if idx < 0:
            return False
        if idx == 0 or not (haystack[idx - 1].isalnum() or haystack[idx - 1] == "_"):
            return True
        start = idx + 1


def jargon_in(text: str) -> tuple[list[str], list[str]]:
    folded = unicodedata.normalize("NFKC", text).casefold()
    latin = folded.translate(LOOKALIKE)
    errors = [w for w in JARGON_LATIN if _word_start(latin, w)]
    errors += [w for w in JARGON_LOCAL if _word_start(folded, w)]
    warnings = [w for w in JARGON_LOCAL_WARN if _word_start(folded, w)]
    return errors, warnings


def invisible(ch: str) -> bool:
    if ch in "\n\t\r":
        return True
    return unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")


class Checker:
    def __init__(self, path: str) -> None:
        self.path = path
        self.findings: list[Finding] = []

    def error(self, line: int, rule: str, message: str) -> None:
        self.findings.append(Finding(self.path, line, rule, message))

    def warn(self, line: int, rule: str, message: str) -> None:
        self.findings.append(Finding(self.path, line, rule, message, warning=True))

    def check_string(self, lang: str, field: str, text: str, line: int) -> None:
        where = f"{lang} {field}"
        index = FIELDS.index(field)
        if len(text) > MAX_STRING:
            self.error(
                line,
                "length",
                _("{w}: longer than {n} characters").format(w=where, n=MAX_STRING),
            )
            return
        if not text.strip():
            self.error(line, "empty", _("{w}: empty text").format(w=where))
            return
        bad = sorted({ch for ch in text if invisible(ch)})
        if bad:
            names = ", ".join(f"U+{ord(ch):04X}" for ch in bad)
            self.error(
                line,
                "characters",
                _("{w}: control, invisible or line-break character: {c}").format(w=where, c=names),
            )
        if text != text.strip():
            self.error(
                line, "whitespace", _("{w}: leading or trailing white space").format(w=where)
            )
        if "  " in text:
            self.warn(line, "whitespace", _("{w}: two spaces in a row").format(w=where))
        if unicodedata.normalize("NFC", text) != text:
            self.warn(line, "normalization", _("{w}: not in Unicode NFC").format(w=where))
        errors, warnings = jargon_in(text)
        for word in errors:
            self.error(
                line,
                "jargon",
                _("{w}: technical word {j}: {t}").format(w=where, j=show(word), t=show(text)),
            )
        for word in warnings:
            self.warn(
                line,
                "jargon",
                _("{w}: {j} may be a technical word for snapshot: {t}").format(
                    w=where, j=show(word), t=show(text)
                ),
            )
        if index in BUTTONS:
            limit, rule = MAX_BUTTON, "button-length"
        elif index in TITLES:
            limit, rule = MAX_TITLE, "length"
        else:
            limit, rule = MAX_BODY, "length"
        if len(text) > limit:
            self.error(
                line,
                rule,
                _("{w}: {n} characters, more than {m}: {t}").format(
                    w=where, n=len(text), m=limit, t=show(text)
                ),
            )
        if index in BUTTONS:
            if text.rstrip()[-1:] in ".,;:!?\u2026":
                self.error(
                    line,
                    "button-punctuation",
                    _("{w}: a button label ends with punctuation: {t}").format(
                        w=where, t=show(text)
                    ),
                )
            if len(letters(text)) > 1 and text == text.upper() and text != text.lower():
                self.warn(
                    line,
                    "button-capitals",
                    _("{w}: a button label is all capitals: {t}").format(w=where, t=show(text)),
                )
        for problem in placeholders(text).broken:
            self.error(
                line,
                "placeholder",
                _("{w}: broken placeholder ({p}): {t}").format(
                    w=where, p=show(problem), t=show(text)
                ),
            )

    def check_entries(self, entries: list[Entry]) -> None:
        table: dict[str, list[tuple[str, int]]] = {}
        seen: set[str] = set()
        for entry in entries:
            if entry.problem == "unpacked":
                self.error(entry.line, "structure", _("TEXT unpacks another dictionary (**)"))
                continue
            if entry.problem == "key-not-string":
                self.error(entry.line, "structure", _("a key of TEXT is not a literal string"))
                continue
            key = entry.key
            if key in seen:
                self.error(
                    entry.line,
                    "duplicate-language",
                    _("language {k} is given more than once; the last one wins").format(
                        k=show(key)
                    ),
                )
            seen.add(key)
            if key not in LANGUAGES:
                self.error(
                    entry.line,
                    "unknown-language",
                    _("{k} is not one of the 15 VilnaOS languages").format(k=show(key)),
                )
                continue
            if entry.problem == "value-not-tuple" or entry.values is None:
                self.error(
                    entry.line,
                    "structure",
                    _("{k}: the texts are not a literal tuple").format(k=show(key)),
                )
                continue
            if entry.problem == "item-not-string":
                self.error(
                    entry.line,
                    "structure",
                    _("{k}: a text is not a literal string").format(k=show(key)),
                )
            if len(entry.values) != len(FIELDS):
                self.error(
                    entry.line,
                    "structure",
                    _("{k}: {n} texts, expected {m}").format(
                        k=show(key), n=len(entry.values), m=len(FIELDS)
                    ),
                )
            strings = [(v, ln) for v, ln in entry.values if isinstance(v, str)]
            table[key] = []
            for index, (text, line) in enumerate(strings[: len(FIELDS)]):
                table[key].append((text, line))
                self.check_string(key, FIELDS[index], text, line)
        for lang in LANGUAGES:
            if lang not in seen:
                self.error(0, "missing-language", _("language {k} is missing").format(k=lang))
        self.compare(table)

    def compare(self, table: dict[str, list[tuple[str, int]]]) -> None:
        source = table.get(SOURCE_LANGUAGE)
        for lang, texts in table.items():
            if lang == SOURCE_LANGUAGE:
                continue
            for index, (text, line) in enumerate(texts):
                field = FIELDS[index]
                where = f"{lang} {field}"
                if source is None or index >= len(source):
                    continue
                english = source[index][0]
                if letters(text) and letters(text) == letters(english):
                    self.error(
                        line,
                        "untranslated",
                        _("{w}: the same as the English text: {t}").format(w=where, t=show(text)),
                    )
                if index in BUTTONS and len(text) > 2 * len(english) + BUTTON_SLACK:
                    self.warn(
                        line,
                        "button-length",
                        _("{w}: {n} characters, more than twice the English {e} plus {s}").format(
                            w=where, n=len(text), e=len(english), s=BUTTON_SLACK
                        ),
                    )
                mine, theirs = placeholders(text), placeholders(english)
                if mine.broken or theirs.broken:
                    continue
                if mine.fields != theirs.fields:
                    self.error(
                        line,
                        "placeholder",
                        _("{w}: fields {a}, English has {b}").format(
                            w=where, a=describe(mine.fields), b=describe(theirs.fields)
                        ),
                    )
                if mine.printf != theirs.printf:
                    self.error(
                        line,
                        "placeholder",
                        _("{w}: printf fields {a}, English has {b}").format(
                            w=where,
                            a=describe(mine.printf, True),
                            b=describe(theirs.printf, True),
                        ),
                    )
        for lang, texts in table.items():
            if len(texts) > max(BUTTONS):
                first, second = texts[BUTTONS[0]][0], texts[BUTTONS[1]][0]
                if letters(first) and letters(first) == letters(second):
                    self.error(
                        texts[BUTTONS[1]][1],
                        "button-same",
                        _("{k}: both buttons have the same label: {t}").format(
                            k=lang, t=show(first)
                        ),
                    )


def check_source(label: str, text: str) -> list[Finding]:
    checker = Checker(label)
    try:
        tree = ast.parse(text, filename=label)
    except SyntaxError as err:
        checker.error(
            err.lineno or 1, "syntax", _("not valid Python: {m}").format(m=show(err.msg or ""))
        )
        return checker.findings
    except (RecursionError, MemoryError, ValueError):
        raise InputError(
            _("{p}: cannot be parsed (too deeply nested or invalid)").format(p=label)
        ) from None
    for count, _node in enumerate(ast.walk(tree), start=1):
        if count > MAX_NODES:
            raise InputError(_("{p}: more than {n} syntax nodes").format(p=label, n=MAX_NODES))
    bound, entries, problem = find_text(tree)
    line = bound[0].lineno if bound else 0
    if problem == "missing":
        checker.error(0, "structure", _("no top-level TEXT dictionary"))
        return checker.findings
    if problem == "rebound":
        checker.error(bound[1].lineno, "structure", _("TEXT is assigned more than once"))
        return checker.findings
    if problem == "augmented":
        checker.error(line, "structure", _("TEXT is changed with an augmented assignment"))
        return checker.findings
    if problem == "not-dict" or entries is None:
        checker.error(line, "structure", _("TEXT is not a literal dictionary"))
        return checker.findings
    checker.check_entries(entries)
    return checker.findings


# ------------------------------------------------------------------ files


def read_file(path: Path, label: str) -> str:
    try:
        info = path.lstat()
    except OSError as err:
        raise InputError(f"{label}: {err.strerror}") from None
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("{p}: is a symbolic link; not followed").format(p=label))
    if not stat.S_ISREG(info.st_mode):
        raise InputError(_("{p}: not a regular file").format(p=label))
    if info.st_size > MAX_FILE_BYTES:
        raise InputError(_("{p}: larger than {n} bytes").format(p=label, n=MAX_FILE_BYTES))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as fh:
            opened = os.fstat(fh.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise InputError(_("{p}: not a regular file").format(p=label))
            data = fh.read(MAX_FILE_BYTES + 1)
    except OSError as err:
        raise InputError(f"{label}: {err.strerror}") from None
    if len(data) > MAX_FILE_BYTES:
        raise InputError(_("{p}: larger than {n} bytes").format(p=label, n=MAX_FILE_BYTES))
    if b"\x00" in data:
        raise InputError(_("{p}: contains a NUL byte").format(p=label))
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        raise _NotUtf8(data[: err.start].count(b"\n") + 1) from None


USAGE = """Usage: check_update_notices.py [--enable] [--strict] [FILE ...]

  --enable   run the check (or set VILNA_CHECK_UPDATE_NOTICES=1)
  --strict   warnings also make the exit code 1
  FILE       an update notice script; default:
             obs/packages/vilna-branding/vilna-update-notice

Exit code: 0 all good, 1 problems found, 2 wrong call, switched off, or input
that cannot be checked."""


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["-h"], ["--help"]):
        print(__doc__.strip().splitlines()[0] if __doc__ else "")
        print(USAGE)
        return 0
    enable = os.environ.get(ENABLE_ENV) == "1"
    strict = False
    files: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--enable":
            enable = True
        elif arg == "--strict":
            strict = True
        elif arg == "--":
            files.extend(args[i + 1 :])
            break
        elif arg.startswith("-") and arg != "-":
            print(_("unknown option {o}").format(o=show(arg)), file=sys.stderr)
            print(USAGE, file=sys.stderr)
            return 2
        else:
            files.append(arg)
        i += 1
    if not enable:
        print(
            _("check_update_notices is off: set {env}=1 or pass --enable").format(env=ENABLE_ENV),
            file=sys.stderr,
        )
        return 2
    if any("\0" in given for given in files):
        print(_("a file name cannot hold a NUL byte"), file=sys.stderr)
        return 2
    if len(files) > MAX_FILES:
        print(_("more than {n} files").format(n=MAX_FILES), file=sys.stderr)
        return 2
    if files:
        labels = [(Path(given), given) for given in files]
    else:
        labels = [(ROOT / DEFAULT_FILE, DEFAULT_FILE)]
    findings: list[Finding] = []
    checked = 0
    for path, label in labels:
        try:
            text = read_file(path, label)
            findings.extend(check_source(label, text))
        except _NotUtf8 as err:
            findings.append(Finding(label, err.line, "encoding", _("not valid UTF-8")))
        except InputError as err:
            print(f"{_('cannot check')}: {err}", file=sys.stderr)
            return 2
        except RecursionError:
            print(f"{_('cannot check')}: {_('input nested too deeply')}", file=sys.stderr)
            return 2
        checked += 1
    findings.sort(key=lambda f: (f.path, f.line, f.warning, f.rule, f.message))
    for finding in findings:
        print(finding, file=sys.stderr)
    errors = sum(not f.warning for f in findings)
    warnings = len(findings) - errors
    print(_("{n} files checked: {e} errors, {w} warnings").format(n=checked, e=errors, w=warnings))
    if errors or (strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
