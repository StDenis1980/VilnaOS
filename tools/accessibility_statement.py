#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Draft accessibility statement in Ukrainian, English and Spanish (D194).

The draft is built from a TOML list of known issues (the spec calls it
accessibility_known_issues.toml; its path is given with --issues). Every
[[issue]] table has:

* id: unique, lower-case letters, digits, '.', '_' and '-';
* area: the part of Vilna the issue is in;
* description: what is wrong;
* affects: who is affected;
* workaround: how to get around it, or "" when there is none;
* status: open, fixed or wontfix;
* version: the Vilna version the issue was seen in;
* date: when it was recorded (TOML date or YYYY-MM-DD).

description, affects, workaround and area may also be a table with uk, en
and es texts. A text that has no translation into the language of the
statement is shown in the language it was written in, marked
"(not translated)".

An optional [[supported]] table lists what is known to work, with a text
and a source (a path or a link in the repository). Without any [[supported]]
entry, the "What works" section says "not verified".

    python3 tools/accessibility_statement.py build --issues FILE --contact ADDR \
        --checked-on DATE [--lang uk|en|es|all] [--out DIR]
    python3 tools/accessibility_statement.py check FILE...

build writes the drafts (to stdout, or one file per language in --out).
The contact address and the date of the last check come from parameters and
are never built in. Legal statements (which standard applies, the level of
conformance, the enforcement body) are left as a placeholder in the language
of the draft: "[check with a lawyer]".

Honesty rules, checked by the tool on its own output before it is printed:

* every issue with status open or wontfix appears in the draft of every
  language; fixed issues are listed separately;
* the draft never says "fully accessible", "meets all requirements" or their
  Ukrainian and Spanish forms (also with look-alike letters or invisible
  characters);
* nothing claims conformance: the conformance line is the lawyer placeholder.

check runs the forbidden-claim rule on statement files written earlier.

Exit codes: 0 done; 1 the issues file has errors, or a draft breaks an
honesty rule; 2 usage, the tool is switched off, or a file cannot be read
(missing, not a regular file, too large, NUL, not UTF-8, not TOML, too
deeply nested).

Limits: a file is at most 1 MiB, 500 issues, arrays and inline tables nested
at most 8 deep, a text at most 2000 characters. Control, format and
line-separator characters are refused in the input and escaped in output.

Stdlib only, no network. Switched off unless VILNA_ACCESSIBILITY_STATEMENT=1.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gettext
import os
import re
import stat
import sys
import tomllib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True

DOMAIN = "accessibility_statement"
ENV_FLAG = "VILNA_ACCESSIBILITY_STATEMENT"

MAX_BYTES = 1 << 20
MAX_ISSUES = 500
MAX_DEPTH = 8
MAX_STRING = 2000

LANGS = ("uk", "en", "es")
STATUSES = ("open", "fixed", "wontfix")
REQUIRED = ("id", "area", "description", "affects", "workaround", "status", "version", "date")
TEXTS = ("area", "description", "affects", "workaround")
ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")
VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+~-]{0,49}")
CONTACT_RE = re.compile(
    r"(https://[^\s<>()\[\]\"'\\`]{1,500}"
    r"|mailto:[^\s<>()\[\]\"'\\`@]{1,64}@[^\s<>()\[\]\"'\\`@]{1,190}"
    r"|[^\s<>()\[\]\"'\\`@]{1,64}@[^\s<>()\[\]\"'\\`@]{1,190}\.[^\s<>()\[\]\"'\\`@]{1,63})"
)


def _(text: str) -> str:
    return gettext.dgettext(DOMAIN, text)


class InputError(Exception):
    """A file cannot be read at all (exit 2)."""


@dataclass
class Finding:
    level: str
    where: str
    text: str


@dataclass
class Issue:
    index: int
    data: dict
    ident: str
    status: str = "open"


@dataclass
class Supported:
    index: int
    data: dict
    ident: str


@dataclass
class Issues:
    issues: list[Issue] = field(default_factory=list)
    supported: list[Supported] = field(default_factory=list)


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def _invisible(ch: str) -> bool:
    return ch != " " and (
        unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp")
        or (not ch.isascii() and ch.isspace())
    )


def clean(text: object, limit: int = 200) -> str:
    """Text safe to print on one line: control characters escaped, length capped."""
    s = str(text)
    out = []
    for ch in s[:limit]:
        if ch in "\t\n":
            out.append(" ")
        elif _invisible(ch):
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    if len(s) > limit:
        out.append("...")
    return "".join(out)


def bad_chars(text: str) -> bool:
    return any(_invisible(ch) and ch not in "\t\n" for ch in text)


# --- reading -------------------------------------------------------------------------


def read_bytes(path: Path, what: str) -> bytes:
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise InputError(_("{what} is not a regular file").format(what=what))
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with open(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                raise InputError(_("{what} is not a regular file").format(what=what))
            raw = fh.read(MAX_BYTES + 1)
    except OSError as exc:
        raise InputError(
            _("cannot read {what}: {why}").format(what=what, why=clean(exc.strerror or exc))
        ) from None
    if len(raw) > MAX_BYTES:
        raise InputError(_("{what} is larger than {n} bytes").format(what=what, n=MAX_BYTES))
    if b"\x00" in raw:
        raise InputError(_("{what} contains a NUL byte").format(what=what))
    return raw


def decode(raw: bytes, what: str) -> str:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError(_("{what} is not UTF-8").format(what=what)) from None
    return text[1:] if text.startswith("\ufeff") else text


def read_issues_file(path: Path) -> dict:
    what = _("the issues file")
    text = decode(read_bytes(path, what), what)
    if nesting(text) > MAX_DEPTH:
        raise InputError(_("arrays or inline tables nested deeper than {n}").format(n=MAX_DEPTH))
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise InputError(
            _("the issues file is not valid TOML: {why}").format(why=clean(exc))
        ) from None
    except RecursionError:
        raise InputError(_("the issues file is nested too deeply")) from None


def nesting(text: str) -> int:
    """Deepest nesting of [ and { outside strings and comments."""
    depth = best = 0
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if ch in "\"'":
            if text.startswith(ch * 3, i):
                j = text.find(ch * 3, i + 3)
                i = n if j < 0 else j + 3
                while i < n and text[i] == ch:
                    i += 1
                continue
            j = i + 1
            while j < n and text[j] != ch and text[j] != "\n":
                j += 2 if text[j] == "\\" and ch == '"' else 1
            i = j + 1
            continue
        if ch in "[{":
            depth += 1
            best = max(best, depth)
        elif ch in "]}":
            depth = max(0, depth - 1)
        i += 1
    return best


# --- validation ------------------------------------------------------------------------


def parse_date(value: object) -> dt.date | None:
    if isinstance(value, dt.datetime):
        return None
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            return None
    return None


def check_plain(text: str, key: str, ident: str, out: list[Finding], empty_ok: bool) -> None:
    if not empty_ok and not text.strip():
        out.append(Finding("error", ident, _("{key} is empty").format(key=key)))
    if len(text) > MAX_STRING:
        out.append(
            Finding(
                "error", ident, _("{key}: longer than {n} characters").format(key=key, n=MAX_STRING)
            )
        )
    if bad_chars(text):
        out.append(
            Finding(
                "error", ident, _("{key}: contains control or invisible characters").format(key=key)
            )
        )


def check_text_value(
    value: object, key: str, ident: str, out: list[Finding], empty_ok: bool
) -> None:
    if isinstance(value, dict):
        if not value:
            out.append(Finding("error", ident, _("{key} is empty").format(key=key)))
        for lang, text in value.items():
            if lang not in LANGS:
                out.append(
                    Finding(
                        "error",
                        ident,
                        _("{key}: unknown language {lang}").format(key=key, lang=clean(lang, 20)),
                    )
                )
            elif not isinstance(text, str):
                out.append(
                    Finding(
                        "error", ident, _("{key}.{lang} must be text").format(key=key, lang=lang)
                    )
                )
            else:
                check_plain(text, f"{key}.{lang}", ident, out, empty_ok)
        return
    if not isinstance(value, str):
        out.append(
            Finding("error", ident, _("{key} must be text or a table of texts").format(key=key))
        )
        return
    check_plain(value, key, ident, out, empty_ok)


def tables(doc: dict, key: str, findings: list[Finding]) -> list[dict]:
    value = doc.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        findings.append(
            Finding("error", "-", _("[[{key}]] must be a list of tables").format(key=key))
        )
        return []
    if len(value) > MAX_ISSUES:
        findings.append(
            Finding(
                "error", "-", _("more than {n} [[{key}]] entries").format(n=MAX_ISSUES, key=key)
            )
        )
        return []
    return value


def _check_id(
    raw_id: object, ident: str, seen: dict[str, int] | set[str], i: int, out: list[Finding]
) -> None:
    if not isinstance(raw_id, str) or not ID_RE.fullmatch(raw_id):
        out.append(
            Finding("error", ident, _("id must be lower-case letters, digits, '.', '_' or '-'"))
        )
    elif raw_id in seen:
        if isinstance(seen, dict):
            out.append(
                Finding(
                    "error", ident, _("duplicate id (also issue #{n})").format(n=seen[raw_id] + 1)
                )
            )
        else:
            out.append(Finding("error", ident, _("duplicate id")))
    elif isinstance(seen, dict):
        seen[raw_id] = i
    else:
        seen.add(raw_id)


def validate(doc: dict, today: dt.date) -> tuple[Issues, list[Finding]]:
    findings: list[Finding] = []
    result = Issues()
    for key in doc:
        if key not in ("schema", "issue", "supported"):
            findings.append(
                Finding("warning", "-", _("unknown top-level key {key}").format(key=clean(key, 60)))
            )
    if "schema" in doc and (doc["schema"] != 1 or isinstance(doc["schema"], bool)):
        findings.append(Finding("error", "-", _("schema must be 1")))
    seen: dict[str, int] = {}
    for i, m in enumerate(tables(doc, "issue", findings)):
        raw_id = m.get("id")
        ident = clean(raw_id, 60) if isinstance(raw_id, str) and raw_id else f"#{i + 1}"
        issue = Issue(i, m, ident)
        result.issues.append(issue)
        for key in m:
            if key not in REQUIRED:
                findings.append(
                    Finding("warning", ident, _("unknown field {key}").format(key=clean(key, 40)))
                )
        for key in REQUIRED:
            if key not in m:
                findings.append(Finding("error", ident, _("missing field {key}").format(key=key)))
        if "id" in m:
            _check_id(raw_id, ident, seen, i, findings)
        for key in TEXTS:
            if key in m:
                check_text_value(m[key], key, ident, findings, empty_ok=(key == "workaround"))
        st = m.get("status")
        if "status" in m:
            if not isinstance(st, str) or st not in STATUSES:
                findings.append(Finding("error", ident, _("status must be open, fixed or wontfix")))
            else:
                issue.status = st
        v = m.get("version")
        if "version" in m and (not isinstance(v, str) or not VERSION_RE.fullmatch(v)):
            findings.append(Finding("error", ident, _("version must be a short version string")))
        if "date" in m:
            d = parse_date(m["date"])
            if d is None:
                findings.append(Finding("error", ident, _("date must be a date (YYYY-MM-DD)")))
            elif d > today:
                findings.append(Finding("error", ident, _("date {d} is in the future").format(d=d)))
    seen_s: set[str] = set()
    for i, m in enumerate(tables(doc, "supported", findings)):
        raw_id = m.get("id")
        ident = clean(raw_id, 60) if isinstance(raw_id, str) and raw_id else f"supported #{i + 1}"
        result.supported.append(Supported(i, m, ident))
        for key in ("id", "text", "source"):
            if key not in m:
                findings.append(Finding("error", ident, _("missing field {key}").format(key=key)))
        for key in m:
            if key not in ("id", "text", "source"):
                findings.append(
                    Finding("warning", ident, _("unknown field {key}").format(key=clean(key, 40)))
                )
        if "id" in m:
            _check_id(raw_id, ident, seen_s, i, findings)
        if "text" in m:
            check_text_value(m["text"], "text", ident, findings, empty_ok=False)
        src = m.get("source")
        if "source" in m:
            if not isinstance(src, str):
                findings.append(Finding("error", ident, _("source must be text")))
            else:
                check_plain(src, "source", ident, findings, empty_ok=False)
    return result, findings


# --- rendering ---------------------------------------------------------------------------

LAWYER = {
    "uk": "[перевірити з юристом]",
    "en": "[check with a lawyer]",
    "es": "[comprobar con un abogado]",
}

T: dict[str, dict[str, str]] = {
    "uk": {
        "title": "Декларація доступності Vilna OS (чернетка)",
        "draft": (
            "Це чернетка, складена автоматично зі списку відомих проблем. Її ще не перевірено "
            "і не опубліковано."
        ),
        "checked": "Дата останньої перевірки",
        "scope": "Сфера застосування",
        "scope_text": "Яких продуктів і версій стосується ця декларація: " + LAWYER["uk"] + ".",
        "conformance": "Відповідність стандартам",
        "conformance_text": "Рівень відповідності та стандарт, з яким порівнюють: "
        + LAWYER["uk"]
        + ". Ця чернетка не заявляє відповідності.",
        "works": "Що працює",
        "not_verified": "Не перевірено.",
        "source": "джерело",
        "limits": "Відомі обмеження",
        "no_open": (
            "У списку немає відкритих проблем. Це не означає, що проблем немає: перевірки "
            "могли бути неповними"
        ),
        "area": "Область",
        "affects": "Кого стосується",
        "workaround": "Обхідний шлях",
        "no_workaround": "Обхідного шляху не записано.",
        "status": "Статус",
        "version": "Версія",
        "date": "Дата",
        "open": "відкрита",
        "wontfix": "не буде виправлено",
        "fixed": "виправлено",
        "wontfix_head": "Проблеми, які не буде виправлено",
        "fixed_head": "Виправлені проблеми",
        "report": "Як повідомити про проблему",
        "report_text": "Якщо ви натрапили на проблему доступності, напишіть нам:",
        "untranslated": "(не перекладено)",
        "enforcement": "Куди звернутися, якщо відповідь вас не задовольнила: " + LAWYER["uk"] + ".",
    },
    "en": {
        "title": "Vilna OS accessibility statement (draft)",
        "draft": (
            "This is a draft generated from the list of known issues. It has not been "
            "reviewed or published."
        ),
        "checked": "Date of the last check",
        "scope": "Scope",
        "scope_text": "Which products and versions this statement covers: " + LAWYER["en"] + ".",
        "conformance": "Conformance with standards",
        "conformance_text": "The conformance level and the standard used for comparison: "
        + LAWYER["en"]
        + ". This draft claims no conformance.",
        "works": "What works",
        "not_verified": "Not verified.",
        "source": "source",
        "limits": "Known limitations",
        "no_open": (
            "The list has no open issues. This does not mean there are none: the checks may "
            "have been incomplete"
        ),
        "area": "Area",
        "affects": "Who is affected",
        "workaround": "Workaround",
        "no_workaround": "No workaround recorded.",
        "status": "Status",
        "version": "Version",
        "date": "Date",
        "open": "open",
        "wontfix": "will not be fixed",
        "fixed": "fixed",
        "wontfix_head": "Issues that will not be fixed",
        "fixed_head": "Fixed issues",
        "report": "How to report a problem",
        "report_text": "If you find an accessibility problem, write to us:",
        "untranslated": "(not translated)",
        "enforcement": "Where to turn if the answer does not satisfy you: " + LAWYER["en"] + ".",
    },
    "es": {
        "title": "Declaración de accesibilidad de Vilna OS (borrador)",
        "draft": (
            "Este es un borrador generado a partir de la lista de problemas conocidos. No ha "
            "sido revisado ni publicado."
        ),
        "checked": "Fecha de la última revisión",
        "scope": "Ámbito",
        "scope_text": "Qué productos y versiones cubre esta declaración: " + LAWYER["es"] + ".",
        "conformance": "Conformidad con las normas",
        "conformance_text": "El nivel de conformidad y la norma de comparación: "
        + LAWYER["es"]
        + ". Este borrador no declara conformidad.",
        "works": "Qué funciona",
        "not_verified": "No verificado.",
        "source": "fuente",
        "limits": "Limitaciones conocidas",
        "no_open": (
            "La lista no tiene problemas abiertos. Esto no significa que no existan: las "
            "comprobaciones pueden haber sido incompletas"
        ),
        "area": "Área",
        "affects": "A quién afecta",
        "workaround": "Alternativa",
        "no_workaround": "No se ha registrado ninguna alternativa.",
        "status": "Estado",
        "version": "Versión",
        "date": "Fecha",
        "open": "abierto",
        "wontfix": "no se corregirá",
        "fixed": "corregido",
        "wontfix_head": "Problemas que no se corregirán",
        "fixed_head": "Problemas corregidos",
        "report": "Cómo informar de un problema",
        "report_text": "Si encuentra un problema de accesibilidad, escríbanos:",
        "untranslated": "(sin traducir)",
        "enforcement": "Adónde dirigirse si la respuesta no le satisface: " + LAWYER["es"] + ".",
    },
}

MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~])")


def md(text: str) -> str:
    """Text safe inside Markdown: one line, control characters escaped, markup escaped."""
    s = " ".join(clean(text, MAX_STRING + 10).split())
    return MD_SPECIAL.sub(r"\\\1", s)


def localised(value: object, lang: str, marker: str) -> str:
    if isinstance(value, str):
        return md(value)
    if isinstance(value, dict):
        if lang in value and isinstance(value[lang], str):
            return md(value[lang])
        for other in LANGS:
            if other in value and isinstance(value[other], str):
                return md(value[other]) + " " + marker
    return ""


def date_text(value: object) -> str:
    d = parse_date(value)
    return d.isoformat() if d else "?"


def issue_block(issue: Issue, lang: str) -> list[str]:
    t = T[lang]
    m = issue.data
    mark = t["untranslated"]
    lines = [f"### {md(issue.ident)}: {localised(m.get('description'), lang, mark)}", ""]
    lines.append(f"- {t['area']}: {localised(m.get('area'), lang, mark)}")
    lines.append(f"- {t['affects']}: {localised(m.get('affects'), lang, mark)}")
    raw = m.get("workaround")
    work = localised(raw, lang, mark)
    empty = raw is None or (isinstance(raw, str) and not raw.strip()) or raw == {}
    lines.append(f"- {t['workaround']}: {t['no_workaround'] if empty or not work else work}")
    lines.append(f"- {t['status']}: {t[issue.status]}")
    v = m.get("version")
    lines.append(f"- {t['version']}: {md(v) if isinstance(v, str) else '?'}")
    lines.append(f"- {t['date']}: {date_text(m.get('date'))}")
    lines.append("")
    return lines


def render(data: Issues, lang: str, contact: str, checked: dt.date) -> str:
    t = T[lang]
    out = [f"# {t['title']}", "", t["draft"], "", f"{t['checked']}: {checked.isoformat()}", ""]
    out += [f"## {t['scope']}", "", t["scope_text"], ""]
    out += [f"## {t['conformance']}", "", t["conformance_text"], ""]
    out += [f"## {t['works']}", ""]
    if data.supported:
        for s in data.supported:
            src = s.data.get("source")
            line = f"- {localised(s.data.get('text'), lang, t['untranslated'])}"
            if isinstance(src, str):
                line += f" ({t['source']}: {md(src)})"
            out.append(line)
    else:
        out.append(t["not_verified"])
    out.append("")
    opened = [i for i in data.issues if i.status == "open"]
    wontfix = [i for i in data.issues if i.status == "wontfix"]
    fixed = [i for i in data.issues if i.status == "fixed"]
    out += [f"## {t['limits']}", ""]
    if not opened and not wontfix:
        out += [t["no_open"], ""]
    for i in opened:
        out += issue_block(i, lang)
    if wontfix:
        out += ["## " + t["wontfix_head"], ""]
        for i in wontfix:
            out += issue_block(i, lang)
    if fixed:
        out += ["## " + t["fixed_head"], ""]
        for i in fixed:
            out += issue_block(i, lang)
    out += [f"## {t['report']}", "", f"{t['report_text']} {md(contact)}", "", t["enforcement"], ""]
    return "\n".join(out).rstrip() + "\n"


# --- honesty rules ---------------------------------------------------------------------

# Letters that look like Latin or Cyrillic ones, for catching disguised claims.
CONFUSABLES = str.maketrans(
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
        "ԁ": "d",
        "һ": "h",
        "ԛ": "q",
        "ԝ": "w",
        "ӏ": "l",
        "ο": "o",
        "α": "a",
        "ν": "v",
        "ι": "i",
        "κ": "k",
        "ρ": "p",
        "А": "a",
        "В": "b",
        "Е": "e",
        "К": "k",
        "М": "m",
        "Н": "h",
        "О": "o",
        "Р": "p",
        "С": "c",
        "Т": "t",
        "Х": "x",
        "І": "i",
    }
)

FORBIDDEN = (
    # Ukrainian ("i" stands for і, и and ї after folding)
    r"пoвнicтю дocтyпн",
    r"цiлкoм дocтyпн",
    r"вiдпoвiдa[єe] вciм вiмoгaм",
    r"вiдпoвiдa[єe] yciм вiмoгaм",
    # English
    r"fully accessible",
    r"completely accessible",
    r"100 ?% accessible",
    r"meets all (the )?(requirements|criteria)",
    r"complies with all",
    r"fully conforms?",
    # Spanish
    r"totalmente accesible",
    r"completamente accesible",
    r"cumple (con )?tod(o|a)s l(o|a)s (requisitos|criterios)",
)
FORBIDDEN_RE = [re.compile(p) for p in FORBIDDEN]


def fold(text: str) -> str:
    """Lower case, compatibility forms folded, invisible characters removed, look-alikes mapped."""
    s = unicodedata.normalize("NFKC", text)
    s = "".join(ch for ch in s if not _invisible(ch) or ch in "\n\t")
    s = s.replace("\\", "")
    for mark in "*_~":
        s = s.replace(mark, "")
    s = s.lower().translate(CONFUSABLES)
    s = s.replace("ї", "i").replace("и", "i").replace("і", "i")
    return " ".join(s.split())


def honesty(text: str, data: Issues | None) -> list[str]:
    problems = []
    folded = fold(text)
    for rx in FORBIDDEN_RE:
        m = rx.search(folded)
        if m:
            problems.append(_("forbidden claim: '{claim}'").format(claim=m.group(0)))
    if data is not None:
        for issue in data.issues:
            if issue.status in ("open", "wontfix"):
                heading = f"### {md(issue.ident)}:"
                if heading not in text:
                    problems.append(
                        _("issue {id} ({status}) is missing from the statement").format(
                            id=clean(issue.ident, 60), status=issue.status
                        )
                    )
    return problems


# --- CLI ---------------------------------------------------------------------------------


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{DOMAIN}: {clean(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = Parser(
        prog="accessibility_statement.py", description=_("Draft accessibility statement.")
    )
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build")
    b.add_argument("--issues", required=True, metavar="FILE")
    b.add_argument("--contact", required=True, metavar="ADDRESS")
    b.add_argument("--checked-on", required=True, metavar="YYYY-MM-DD")
    b.add_argument("--lang", choices=(*LANGS, "all"), default="all")
    b.add_argument("--out", metavar="DIR")
    b.add_argument("--today", metavar="YYYY-MM-DD", help=_("date used to refuse future dates"))
    c = sub.add_parser("check")
    c.add_argument("files", nargs="+", metavar="FILE")
    given = list(sys.argv[1:] if argv is None else argv)
    if not enabled(env) and not any(a in ("-h", "--help") for a in given):
        print(
            _("{d}: switched off. Set {flag}=1 to use it.").format(d=DOMAIN, flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    args = parser.parse_args(argv)
    if args.command == "check":
        bad = False
        for name in args.files:
            try:
                what = _("the statement")
                text = decode(read_bytes(Path(name), what), what)
            except InputError as exc:
                print(f"{DOMAIN}: {exc}", file=sys.stderr)
                return 2
            problems = honesty(text, None)
            for p in problems:
                print(f"error   {clean(name, 200)}: {p}")
            if not problems:
                print(f"ok      {clean(name, 200)}")
            bad |= bool(problems)
        return 1 if bad else 0

    today = dt.date.today()
    if args.today is not None:
        parsed = parse_date(args.today)
        if parsed is None:
            print(_("{d}: --today must be YYYY-MM-DD").format(d=DOMAIN), file=sys.stderr)
            return 2
        today = parsed
    checked = parse_date(args.checked_on)
    if checked is None:
        print(_("{d}: --checked-on must be YYYY-MM-DD").format(d=DOMAIN), file=sys.stderr)
        return 2
    if checked > today:
        print(_("{d}: --checked-on is in the future").format(d=DOMAIN), file=sys.stderr)
        return 2
    if not CONTACT_RE.fullmatch(args.contact) or bad_chars(args.contact):
        print(
            _("{d}: --contact must be an email address, mailto: or https:// link").format(d=DOMAIN),
            file=sys.stderr,
        )
        return 2
    try:
        doc = read_issues_file(Path(args.issues))
    except InputError as exc:
        print(f"{DOMAIN}: {exc}", file=sys.stderr)
        return 2
    data, findings = validate(doc, today)
    for f in findings:
        print(f"{f.level:7} {clean(f.where, 60):30} {f.text}", file=sys.stderr)
    if any(f.level == "error" for f in findings):
        return 1
    langs = LANGS if args.lang == "all" else (args.lang,)
    drafts = {}
    for lang in langs:
        text = render(data, lang, args.contact, checked)
        problems = honesty(text, data)
        if problems:
            for p in problems:
                print(f"error   {lang}: {p}", file=sys.stderr)
            return 1
        drafts[lang] = text
    if args.out:
        out = Path(args.out)
        if not out.is_dir():
            print(_("{d}: --out must be an existing folder").format(d=DOMAIN), file=sys.stderr)
            return 2
        for lang, text in drafts.items():
            (out / f"accessibility-statement.{lang}.md").write_text(text, encoding="utf-8")
    else:
        for lang, text in drafts.items():
            if len(drafts) > 1:
                sys.stdout.write(f"<!-- {lang} -->\n")
            sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
