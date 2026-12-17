#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Release notes in Ukrainian, English and Spanish from a recorded list of pull requests (D196).

The input is a file with pull requests: a TSV with a header row, or JSON (a list of
objects, or an object with a "prs" list). Each pull request has a number, a title,
labels, whether it is visible to users, and optionally an area. Nothing is fetched:
no network, no gh, no GitHub API.

Groups, in this order: Known issues, New, Fixed, Security, For testers.
A pull request with the label known-issue always goes to Known issues, and within
that group known issues come first. A pull request without the mark "visible to
users" is not listed but is counted in the summary. Forbidden boasting words in a
listed title are reported and give exit code 1. Pull request numbers become links
only of the form https://github.com/StDenis1980/VilnaOS/pull/<n>.

Run: VILNA_RELEASE_NOTES=1 python3 tools/release_notes.py PRS.tsv [--lang uk|en|es|all]
Exit code: 0 notes written, 1 notes written but honesty problems found, 2 wrong call,
switched off, or the input cannot be read.
"""

from __future__ import annotations

import argparse
import gettext
import json
import os
import re
import stat
import sys
import unicodedata
from dataclasses import dataclass, field

sys.dont_write_bytecode = True
DOMAIN = "release_notes"
ENV_FLAG = "VILNA_RELEASE_NOTES"

MAX_BYTES = 5 * 1024 * 1024
MAX_DEPTH = 16
MAX_PRS = 5000
MAX_TITLE = 300
MAX_LABELS = 20
MAX_LABEL = 60
MAX_AREA = 60
MAX_LINE = 4000
MAX_NUMBER = 9_999_999
MAX_VERSION = 40
MAX_SHOWN = 80
PULL_URL = "https://github.com/StDenis1980/VilnaOS/pull/"
LANGS = ("uk", "en", "es")
BT = chr(96)

GROUPS = ("known", "new", "fixed", "security", "testers")


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it."""
    return text


M: dict[str, str] = {
    "switched_off": N_("Release notes are switched off. Set VILNA_RELEASE_NOTES=1 to use them."),
    "missing": N_("{path}: no such file."),
    "denied": N_("{path}: permission denied."),
    "not_regular": N_("{path}: not a regular file (a link, a folder or a device)."),
    "cannot_read": N_("{path}: cannot read ({why})."),
    "too_big": N_("{path}: larger than the limit of {limit} bytes."),
    "not_utf8": N_("{path}: not valid UTF-8."),
    "nul": N_("{path}: contains NUL bytes."),
    "bad_json": N_("{path}: not valid JSON ({why})."),
    "duplicate_key": N_("{path}: the JSON repeats a key."),
    "too_deep": N_("{path}: nested deeper than {limit}."),
    "bad_shape": N_("{path}: expected a list of pull requests or an object with a 'prs' list."),
    "bad_header": N_(
        "{path}: the TSV header needs the columns number, title, labels, user_visible."
    ),
    "dup_column": N_("{path}: the TSV header repeats the column {value}."),
    "long_line": N_("{path}: line {line} is longer than {limit} characters."),
    "columns": N_("{path}: line {line} has {got} columns, the header has {want}."),
    "too_many": N_("{path}: more than {limit} pull requests."),
    "not_object": N_("{path}: pull request {line} is not an object."),
    "unknown_field": N_("{path}: pull request {line} has an unknown field {value}."),
    "bad_number": N_("{path}: pull request {line} has no valid number."),
    "dup_number": N_("{path}: pull request number {value} is listed more than once."),
    "bad_title": N_("{path}: pull request {line} has no title text."),
    "long_title": N_("{path}: pull request {line} has a title longer than {limit} characters."),
    "bad_labels": N_("{path}: pull request {line} has labels that are not text."),
    "many_labels": N_("{path}: pull request {line} has more than {limit} labels."),
    "long_label": N_("{path}: pull request {line} has a label longer than {limit} characters."),
    "bad_visible": N_("{path}: pull request {line} has an unclear 'visible to users' value."),
    "bad_area": N_("{path}: pull request {line} has an area that is not short text."),
    "bad_version": N_("The release version is not short text of letters, digits, dots and dashes."),
    "bad_lang": N_("--lang must be uk, en, es or all."),
    "bad_format": N_("--format must be md or json."),
}

_PLACEHOLDER = re.compile(r"{([a-z_]+)}")


class Translator:
    """gettext of the domain; without a catalogue the English key is used."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        try:
            self._t: gettext.NullTranslations = gettext.translation(
                DOMAIN, localedir=localedir, languages=[lang] if lang else None, fallback=True
            )
        except (OSError, ValueError):
            self._t = gettext.NullTranslations()

    def __call__(self, text: str) -> str:
        got = self._t.gettext(text)
        if not isinstance(got, str):
            return text
        if sorted(_PLACEHOLDER.findall(got)) != sorted(_PLACEHOLDER.findall(text)):
            return text
        return got


class InputError(Exception):
    """The input cannot be read; the exit code is 2."""

    def __init__(self, key: str, **values: object) -> None:
        super().__init__(key)
        self.key = key
        self.values = values

    def text(self, t: Translator) -> str:
        template = t(M[self.key])
        values = {
            k: shown(str(v)) if k in ("path", "why", "value") else v for k, v in self.values.items()
        }
        try:
            return template.format(**values)
        except (KeyError, IndexError, ValueError):
            return M[self.key].format(**values)


def enabled(env: dict[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def clean_char_bad(ch: str) -> bool:
    return ch != " " and (unicodedata.category(ch) in _HIDDEN or not ch.isprintable())


def shown(value: object, limit: int = MAX_SHOWN) -> str:
    """Text safe for a terminal: hidden characters as \\uXXXX."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=True)
    out = []
    for ch in text:
        if clean_char_bad(ch):
            code = ord(ch)
            out.append(f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
        else:
            out.append(ch)
    result = "".join(out)
    return result[:limit] + "..." if len(result) > limit else result


_MD_ESCAPE = frozenset("\\" + chr(96) + "*_" + "{" + "[]()#|<>&~$@")


def md_escape(text: str) -> str:
    """Title text that Markdown and HTML render as itself."""
    out = []
    for ch in text:
        if clean_char_bad(ch):
            code = ord(ch)
            out.append(f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
        elif ch in _MD_ESCAPE or ch == BT:
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


# --- reading -----------------------------------------------------------------------------


def read_regular(path: str, limit: int = MAX_BYTES) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError("missing", path=path) from None
    except PermissionError:
        raise InputError("denied", path=path) from None
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):
            raise InputError("not_regular", path=path) from None
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("not_regular", path=path)
        if st.st_size > limit:
            raise InputError("too_big", path=path, limit=limit)
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError("too_big", path=path, limit=limit)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as e:
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    finally:
        os.close(fd)


class DuplicateKey(ValueError):
    pass


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    seen: set[str] = set()
    for key, _ in pairs:
        if key in seen:
            raise DuplicateKey(key)
        seen.add(key)
    return dict(pairs)


def _constant(name: str) -> object:
    raise ValueError(f"{name} is not allowed")


def depth_of(obj: object) -> int:
    best = 0
    stack: list[tuple[object, int]] = [(obj, 1)]
    while stack:
        node, depth = stack.pop()
        best = max(best, depth)
        if best > MAX_DEPTH:
            return best
        if isinstance(node, dict):
            stack.extend((v, depth + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, depth + 1) for v in node)
    return best


def decode(data: bytes, path: str) -> str:
    if b"\x00" in data:
        raise InputError("nul", path=path)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("not_utf8", path=path) from None


# --- the list of pull requests -------------------------------------------------------------

COLUMNS = {
    "number": "number",
    "pr": "number",
    "title": "title",
    "labels": "labels",
    "label": "labels",
    "user_visible": "user_visible",
    "visible": "user_visible",
    "user-visible": "user_visible",
    "area": "area",
}
FIELDS = frozenset({"number", "title", "labels", "user_visible", "area"})
TOP_FIELDS = frozenset({"prs", "version"})


@dataclass
class Pull:
    number: int
    title: str
    labels: list[str]
    visible: bool
    area: str
    line: int


TRUE_WORDS = frozenset({"yes", "true", "1", "y", "так", "sí", "si", "visible", "user-visible"})
FALSE_WORDS = frozenset({"", "no", "false", "0", "n", "ні", "internal", "hidden"})


def parse_visible(value: object, path: str, line: int) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, str):
        word = value.strip().casefold()
        if word in TRUE_WORDS:
            return True
        if word in FALSE_WORDS:
            return False
    raise InputError("bad_visible", path=path, line=line)


def parse_number(value: object, path: str, line: int) -> int:
    if isinstance(value, bool):
        raise InputError("bad_number", path=path, line=line)
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        text = value.strip()
        if text.startswith("#"):
            text = text[1:]
        if not text or len(text) > 7 or not all("0" <= c <= "9" for c in text):
            raise InputError("bad_number", path=path, line=line)
        number = int(text)
    else:
        raise InputError("bad_number", path=path, line=line)
    if not 1 <= number <= MAX_NUMBER:
        raise InputError("bad_number", path=path, line=line)
    return number


def parse_labels(value: object, path: str, line: int) -> list[str]:
    if value is None:
        items: list[object] = []
    elif isinstance(value, str):
        items = list(re.split(r"[,;]", value))
    elif isinstance(value, list):
        items = list(value)
    else:
        raise InputError("bad_labels", path=path, line=line)
    labels = []
    for item in items:
        if not isinstance(item, str):
            raise InputError("bad_labels", path=path, line=line)
        text = item.strip()
        if not text:
            continue
        if len(text) > MAX_LABEL:
            raise InputError("long_label", path=path, line=line, limit=MAX_LABEL)
        labels.append(text)
    if len(labels) > MAX_LABELS:
        raise InputError("many_labels", path=path, line=line, limit=MAX_LABELS)
    return labels


def parse_title(value: object, path: str, line: int) -> str:
    if not isinstance(value, str):
        raise InputError("bad_title", path=path, line=line)
    title = value.strip()
    if not title:
        raise InputError("bad_title", path=path, line=line)
    if len(title) > MAX_TITLE:
        raise InputError("long_title", path=path, line=line, limit=MAX_TITLE)
    return title


def parse_area(value: object, path: str, line: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InputError("bad_area", path=path, line=line)
    area = value.strip()
    if len(area) > MAX_AREA:
        raise InputError("bad_area", path=path, line=line)
    return area


def make_pull(rec: dict[str, object], path: str, line: int) -> Pull:
    for key in rec:
        if key not in FIELDS:
            raise InputError("unknown_field", path=path, line=line, value=key)
    return Pull(
        number=parse_number(rec.get("number"), path, line),
        title=parse_title(rec.get("title"), path, line),
        labels=parse_labels(rec.get("labels"), path, line),
        visible=parse_visible(rec.get("user_visible"), path, line),
        area=parse_area(rec.get("area"), path, line),
        line=line,
    )


def check_version(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InputError("bad_version")
    text = value.strip()
    if len(text) > MAX_VERSION or not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.\-+]*", text or "!"):
        raise InputError("bad_version")
    return text


def load_json(text: str, path: str) -> tuple[list[Pull], str]:
    try:
        obj = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except DuplicateKey:
        raise InputError("duplicate_key", path=path) from None
    except RecursionError:
        raise InputError("too_deep", path=path, limit=MAX_DEPTH) from None
    except ValueError as e:
        raise InputError("bad_json", path=path, why=str(e)[:80]) from None
    if depth_of(obj) > MAX_DEPTH:
        raise InputError("too_deep", path=path, limit=MAX_DEPTH)
    version = ""
    if isinstance(obj, dict):
        for key in obj:
            if key not in TOP_FIELDS:
                raise InputError("unknown_field", path=path, line=0, value=key)
        version = check_version(obj.get("version"))
        items = obj.get("prs")
    else:
        items = obj
    if not isinstance(items, list):
        raise InputError("bad_shape", path=path)
    if len(items) > MAX_PRS:
        raise InputError("too_many", path=path, limit=MAX_PRS)
    pulls = []
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise InputError("not_object", path=path, line=i)
        pulls.append(make_pull(item, path, i))
    return pulls, version


def load_tsv(text: str, path: str) -> tuple[list[Pull], str]:
    rows = []
    for n, raw in enumerate(text.split("\n"), 1):
        line = raw[:-1] if raw.endswith("\r") else raw
        if len(line) > MAX_LINE:
            raise InputError("long_line", path=path, line=n, limit=MAX_LINE)
        if not line.strip() or (line.lstrip().startswith("#") and "\t" not in line):
            continue
        rows.append((n, line))
    if not rows:
        return [], ""
    _, header = rows[0]
    names: list[str] = []
    for cell in header.split("\t"):
        key = COLUMNS.get(cell.strip().casefold())
        if key is None:
            raise InputError("bad_header", path=path)
        if key in names:
            raise InputError("dup_column", path=path, value=key)
        names.append(key)
    if not {"number", "title", "labels", "user_visible"} <= set(names):
        raise InputError("bad_header", path=path)
    pulls = []
    for n, line in rows[1:]:
        cells = line.split("\t")
        if len(cells) != len(names):
            raise InputError("columns", path=path, line=n, got=len(cells), want=len(names))
        rec: dict[str, object] = dict(zip(names, cells, strict=True))
        pulls.append(make_pull(rec, path, n))
        if len(pulls) > MAX_PRS:
            raise InputError("too_many", path=path, limit=MAX_PRS)
    return pulls, ""


def load(path: str) -> tuple[list[Pull], str]:
    text = decode(read_regular(path), path)
    if text.lstrip().startswith(("[", "{")):
        pulls, version = load_json(text, path)
    else:
        pulls, version = load_tsv(text, path)
    seen: set[int] = set()
    for p in pulls:
        if p.number in seen:
            raise InputError("dup_number", path=path, value=p.number)
        seen.add(p.number)
    return pulls, version


# --- labels and honesty --------------------------------------------------------------------

LABEL_GROUPS: dict[str, str] = {}
for _group, _names in {
    "known": (
        "known-issue",
        "known issue",
        "known-issues",
        "known issues",
        "відома проблема",
        "відомі проблеми",
        "problema conocido",
        "problemas conocidos",
    ),
    "new": ("new", "feature", "enhancement", "нове", "нова функція", "nuevo", "novedad", "mejora"),
    "fixed": (
        "fixed",
        "fix",
        "bug",
        "bugfix",
        "виправлено",
        "виправлення",
        "помилка",
        "corregido",
        "corrección",
        "arreglado",
        "error",
    ),
    "security": ("security", "безпека", "seguridad"),
    "testers": (
        "testers",
        "for-testers",
        "for testers",
        "tester",
        "для тестерів",
        "тестерам",
        "para testers",
        "probadores",
        "para probadores",
    ),
}.items():
    for _name in _names:
        LABEL_GROUPS[_name] = _group

# Letters that look like Latin or Cyrillic ones, used to hide a forbidden word.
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
        "ї": "i",
        "ѕ": "s",
        "ј": "j",
        "һ": "h",
        "ԁ": "d",
        "ӏ": "l",
        "ԛ": "q",
        "ԝ": "w",
        "ѵ": "v",
        "ɡ": "g",
        "α": "a",
        "ο": "o",
        "ρ": "p",
        "ν": "v",
        "τ": "t",
        "ι": "i",
        "κ": "k",
        "0": "o",
        "1": "i",
        "3": "e",
        "4": "a",
        "@": "a",
    }
)

FORBIDDEN = (
    (
        "revolutionary",
        "революційно",
        "революційний",
        "революційна",
        "революційне",
        "revolucionario",
        "revolucionaria",
    ),
    ("best", "найкращий", "найкраща", "найкраще", "найкращі", "найкращим", "найкращою", "mejor"),
    (
        "completely safe",
        "fully safe",
        "totally safe",
        "100% safe",
        "100 % safe",
        "повністю безпечний",
        "повністю безпечна",
        "повністю безпечне",
        "повністю безпечно",
        "completamente seguro",
        "completamente segura",
        "totalmente seguro",
        "totalmente segura",
    ),
)

OLD_NAME = "her" + "kos"
SECRET_WORDS = re.compile(
    r"(password|passwd|secret|token|api[ _-]?key|private[ _-]?key|пароль|секрет|токен|"
    r"contraseña|secreto)",
    re.IGNORECASE,
)


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Mn", "Cf"))
    return text.translate(LOOKALIKE)


_FORBIDDEN_RE = [
    re.compile(r"(?<!\w)" + r"\s+".join(re.escape(w) for w in fold(phrase).split()) + r"(?!\w)")
    for group in FORBIDDEN
    for phrase in group
]


def forbidden_in(title: str) -> list[str]:
    folded = fold(title)
    found = []
    for rx in _FORBIDDEN_RE:
        m = rx.search(folded)
        if m:
            found.append(m.group(0))
    return found


def label_key(label: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", label).casefold().replace("_", "-").split())


def group_of(pull: Pull) -> tuple[str | None, bool]:
    """The group of a pull request and whether it is a known issue."""
    groups = set()
    for label in pull.labels:
        key = label_key(label)
        g = LABEL_GROUPS.get(key) or LABEL_GROUPS.get(key.replace("-", " "))
        if g:
            groups.add(g)
    if "known" in groups:
        return "known", True
    for g in ("security", "fixed", "new", "testers"):
        if g in groups:
            return g, False
    return None, False


@dataclass
class Entry:
    pull: Pull
    group: str
    known: bool
    title: str
    notes: list[str] = field(default_factory=list)


@dataclass
class Problem:
    number: int
    kind: str
    detail: str


OLD_NAME_RE = re.compile(OLD_NAME, re.IGNORECASE)


def public_title(title: str) -> tuple[str, list[str]]:
    notes = []
    if SECRET_WORDS.search(title):
        return "(hidden: the title names a secret)", ["secret"]
    if OLD_NAME_RE.search(title):
        title = OLD_NAME_RE.sub("Sandro", title)
        notes.append("old-name")
    return title, notes


def classify(
    pulls: list[Pull],
) -> tuple[dict[str, list[Entry]], list[Problem], dict[str, int]]:
    groups: dict[str, list[Entry]] = {g: [] for g in GROUPS}
    problems: list[Problem] = []
    counts = {"total": len(pulls), "listed": 0, "hidden": 0, "ungrouped": 0}
    for p in pulls:
        group, known = group_of(p)
        if not p.visible and not known:
            counts["hidden"] += 1
            continue
        if group is None:
            group = "new"
            counts["ungrouped"] += 1
            problems.append(Problem(p.number, "no-group", "no label tells the group"))
        title, notes = public_title(p.title)
        bad = forbidden_in(p.title)
        if bad:
            problems.append(Problem(p.number, "forbidden", ", ".join(bad)))
        if "secret" in notes:
            problems.append(Problem(p.number, "secret", "the title names a secret"))
        groups[group].append(Entry(p, group, known, title, notes))
        counts["listed"] += 1
    groups["known"].sort(key=lambda e: (not e.known, e.pull.number))
    for g in GROUPS:
        if g != "known":
            groups[g].sort(key=lambda e: e.pull.number)
    return groups, problems, counts


# --- output ------------------------------------------------------------------------------

TEXT: dict[str, dict[str, str]] = {
    "title": {"uk": "Нотатки випуску", "en": "Release notes", "es": "Notas de la versión"},
    "known": {"uk": "Відомі проблеми", "en": "Known issues", "es": "Problemas conocidos"},
    "new": {"uk": "Нове", "en": "New", "es": "Novedades"},
    "fixed": {"uk": "Виправлено", "en": "Fixed", "es": "Corregido"},
    "security": {"uk": "Безпека", "en": "Security", "es": "Seguridad"},
    "testers": {"uk": "Для тестерів", "en": "For testers", "es": "Para testers"},
    "none": {"uk": "Немає.", "en": "None.", "es": "Ninguno."},
    "summary": {
        "uk": "Усього записів: {total}. Показано: {listed}. Не позначено як видимі "
        "користувачу (не показано): {hidden}.",
        "en": "Entries in all: {total}. Shown: {listed}. Not marked as visible to users "
        "(not shown): {hidden}.",
        "es": "Entradas en total: {total}. Mostradas: {listed}. Sin marcar como visibles "
        "para usuarios (no mostradas): {hidden}.",
    },
    "draft": {
        "uk": "Чернетка, складена автоматично зі списку змін. Перед публікацією її переглядає "
        "людина.",
        "en": "A draft made automatically from the list of changes. A person reviews it before "
        "it is published.",
        "es": "Un borrador hecho automáticamente a partir de la lista de cambios. Una persona lo "
        "revisa antes de publicarlo.",
    },
}


def pull_link(number: int) -> str:
    return f"[#{number}]({PULL_URL}{number})"


def render_md(
    groups: dict[str, list[Entry]], counts: dict[str, int], lang: str, version: str
) -> str:
    head = TEXT["title"][lang] + (f" {md_escape(version)}" if version else "")
    lines = [f"# {head}", "", TEXT["draft"][lang], ""]
    for g in GROUPS:
        lines.append(f"## {TEXT[g][lang]}")
        lines.append("")
        if not groups[g]:
            lines.append(TEXT["none"][lang])
        for e in groups[g]:
            area = f"**{md_escape(e.pull.area)}**: " if e.pull.area else ""
            lines.append(f"- {area}{md_escape(e.title)} ({pull_link(e.pull.number)})")
        lines.append("")
    lines.append(TEXT["summary"][lang].format(**counts))
    return "\n".join(lines) + "\n"


def render_json(
    groups: dict[str, list[Entry]],
    problems: list[Problem],
    counts: dict[str, int],
    langs: tuple[str, ...],
    version: str,
) -> str:
    doc = {
        "version": version,
        "counts": counts,
        "groups": {
            g: [
                {
                    "number": e.pull.number,
                    "url": f"{PULL_URL}{e.pull.number}",
                    "title": shown(e.title, MAX_TITLE * 2),
                    "area": shown(e.pull.area, MAX_AREA * 2),
                }
                for e in groups[g]
            ]
            for g in GROUPS
        },
        "problems": [{"number": p.number, "kind": p.kind, "detail": p.detail} for p in problems],
        "notes": {lang: render_md(groups, counts, lang, version) for lang in langs},
    }
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


# --- command line ------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="release_notes.py",
        description="Release notes in Ukrainian, English and Spanish from a recorded list of "
        "pull requests (TSV or JSON). Switched off unless VILNA_RELEASE_NOTES=1. No network.",
    )
    p.add_argument("input", help="the list of pull requests, TSV or JSON")
    p.add_argument("--lang", default="all", help="uk, en, es or all (default)")
    p.add_argument("--format", default="md", help="md (default) or json")
    p.add_argument("--version", help="the release version for the heading")
    p.add_argument("--localedir", help="where the gettext catalogues are")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    t = Translator(None, args.localedir)
    if not enabled():
        print(f"{DOMAIN}: {t(M['switched_off'])}", file=sys.stderr)
        return 2
    try:
        if args.lang not in (*LANGS, "all"):
            raise InputError("bad_lang")
        if args.format not in ("md", "json"):
            raise InputError("bad_format")
        pulls, version = load(args.input)
        if args.version is not None:
            version = check_version(args.version)
    except InputError as err:
        print(f"{DOMAIN}: {err.text(t)}", file=sys.stderr)
        return 2
    except (OSError, ValueError, RecursionError) as err:
        print(f"{DOMAIN}: cannot read ({type(err).__name__}).", file=sys.stderr)
        return 2
    groups, problems, counts = classify(pulls)
    langs = LANGS if args.lang == "all" else (args.lang,)
    if args.format == "json":
        sys.stdout.write(render_json(groups, problems, counts, langs, version))
    else:
        sys.stdout.write("\n\n".join(render_md(groups, counts, lang, version) for lang in langs))
    for p in problems:
        print(f"{DOMAIN}: #{p.number}: {p.kind}: {shown(p.detail)}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
