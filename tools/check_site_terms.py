#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check names and tone in people-facing texts (the site, READMEs and docs).

The files that are checked:

* ``site/src`` (pages, layout and every language catalogue);
* every tracked ``README*.md``;
* ``docs/`` written for people. Architecture decision records under
  ``docs/adr/`` are not checked (they keep the names used when the decision
  was written). Generator scripts, images and SVG sources under ``docs/`` are
  not checked either.

Four groups of rules, each problem printed as ``path: line N: message``
(or ``path: message`` when the problem is not on one line):

* **Internal name of the security layer.** The public name is Sandro. The
  internal name in running text is an error. Code paths (``herkos/…``, a
  file name, a dotted module or D-Bus name, an ``href`` / Markdown link
  target) are allowed and are not reported.
* **Sandro in translations.** If an English string in ``site/src/i18n``
  contains Sandro, the translation of that string must keep the name.
* **Marketing wording.** Words such as “revolutionary”, “the best”, “№1”
  and “guaranteed”, with a list for each of the 15 Vilna languages (see
  ``HYPE`` and ADR 0009). Headings like ``## 1.`` are not “#1”. The noun
  “guarantee” / “garantie” / «гарантія» in a licence or security notice
  is not the marketing adverb and is left alone. A lone English “best”
  (“are best sent to…”) is not “the best”.
* **Product name of the cloud.** The usual forms, taken from the wording
  already used in ``docs/`` (there is no separate naming ADR yet), are
  ``Vilna cloud`` in English and ``Vilna хмара`` in Ukrainian, including
  the ordinary Ukrainian case endings (``Vilna хмари``, ``Vilna хмарі``,
  …). Other spellings (``Vilna Cloud``, ``VilnaCloud``, ``хмара Vilna``,
  «Вільна хмара») are an error. Code identifiers such as the icon name
  ``vilna-cloud`` are allowed.

Errors make the exit code 1. Warnings (``path: warning: …``) are listed
but do not fail the check; they mark a UTF-8 byte order mark and anything
in ``LEGACY`` (violations that already exist on main). When the whole
repo is checked, a ``LEGACY`` entry that no longer matches is itself a
warning, so it can be deleted.

Only ``git ls-files`` is run (to find the files). Symbolic links are not
followed. Nothing else is executed, nothing is read from the network and
nothing is written.

Run: python3 tools/check_site_terms.py [--root DIR] [FILE ...]
FILE is a path from the repo root; without it every tracked in-scope file
is checked. Exit code: 0 all good (warnings allowed), 1 problems found,
2 wrong call.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent

# The 15 main languages of Vilna (ADR 0009).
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

# Marketing wording that people-facing text must not use, by language.
# Each term is matched as a whole word or phrase, without regard to case.
# Unaccented spellings are listed too, because they appear in hurried text.
# "rank" signs that are the same in every language live in SHARED_RANK.
HYPE: dict[str, dict[str, tuple[str, ...]]] = {
    "en": {
        "revolutionary": ("revolutionary", "revolutionize", "revolutionise"),
        "best": ("the best", "world's best", "world’s best", "best-in-class", "best-of-breed"),
        "rank": ("number one", "number-one", "no. 1", "no.1"),
        "guaranteed": ("guaranteed",),
    },
    "uk": {
        "revolutionary": (
            "революційний",
            "революційна",
            "революційне",
            "революційні",
            "революційно",
            "революційного",
            "революційної",
            "революційних",
            "революційним",
            "революційному",
            "революційною",
        ),
        "best": (
            "найкращий",
            "найкраща",
            "найкраще",
            "найкращі",
            "найкращого",
            "найкращої",
            "найкращих",
            "найкращим",
            "найкращому",
            "найкращою",
            "найкращій",
        ),
        "rank": ("номер 1", "номер один"),
        "guaranteed": (
            "гарантовано",
            "гарантований",
            "гарантована",
            "гарантоване",
            "гарантовані",
            "гарантованого",
            "гарантованої",
            "гарантованих",
            "гарантованим",
            "гарантованому",
            "гарантованою",
        ),
    },
    "es": {
        "revolutionary": (
            "revolucionario",
            "revolucionaria",
            "revolucionarios",
            "revolucionarias",
        ),
        "best": ("el mejor", "la mejor", "los mejores", "las mejores"),
        "rank": ("número 1", "numero 1", "número uno", "numero uno", "núm. 1", "nº 1"),
        "guaranteed": ("garantizado", "garantizada", "garantizados", "garantizadas"),
    },
    "pl": {
        "revolutionary": ("rewolucyjny", "rewolucyjna", "rewolucyjne", "rewolucyjni"),
        "best": ("najlepszy", "najlepsza", "najlepsze", "najlepsi", "najlepszych", "najlepszym"),
        "rank": ("numer 1", "numer jeden", "nr 1", "nr. 1"),
        "guaranteed": ("gwarantowany", "gwarantowana", "gwarantowane", "gwarantowani"),
    },
    "de": {
        "revolutionary": ("revolutionär", "revolutionäre", "revolutionären", "revolutionaer"),
        "best": ("der beste", "die beste", "das beste", "die besten", "der besten", "das besten"),
        "rank": ("nummer 1", "nummer eins"),
        "guaranteed": ("garantiert",),
    },
    "fr": {
        "revolutionary": (
            "révolutionnaire",
            "revolutionnaire",
            "révolutionnaires",
            "revolutionnaires",
        ),
        "best": ("le meilleur", "la meilleure", "les meilleurs", "les meilleures"),
        "rank": ("numéro 1", "numero 1", "numéro un", "numero un"),
        # "garantie(s)" is also the noun used in the licence disclaimer; only
        # the unambiguous adjective forms are listed.
        "guaranteed": ("garanti", "garantis"),
    },
    "it": {
        "revolutionary": ("rivoluzionario", "rivoluzionaria", "rivoluzionari", "rivoluzionarie"),
        "best": ("il migliore", "la migliore", "i migliori", "le migliori"),
        "rank": ("numero 1", "numero uno"),
        "guaranteed": ("garantito", "garantita", "garantiti", "garantite"),
    },
    "ro": {
        "revolutionary": (
            "revoluționar",
            "revoluționară",
            "revoluționari",
            "revoluționare",
            "revolutionar",
            "revolutionara",
            "revolutionari",
            "revolutionare",
        ),
        "best": (
            "cel mai bun",
            "cea mai bună",
            "cea mai buna",
            "cei mai buni",
            "cele mai bune",
        ),
        "rank": ("numărul 1", "numarul 1", "numărul unu", "numarul unu"),
        "guaranteed": ("garantat", "garantată", "garantata", "garantate", "garantati", "garantați"),
    },
    "cs": {
        "revolutionary": ("revoluční", "revolucni"),
        "best": ("nejlepší", "nejlepsi"),
        "rank": ("číslo 1", "cislo 1", "číslo jedna", "cislo jedna"),
        "guaranteed": (
            "garantováno",
            "garantovano",
            "garantovaný",
            "garantovany",
            "garantovaná",
            "garantovana",
            "garantované",
            "garantovane",
        ),
    },
    "lt": {
        "revolutionary": (
            "revoliucinis",
            "revoliucinė",
            "revoliucine",
            "revoliuciniai",
            "revoliucinės",
            "revoliucines",
        ),
        "best": ("geriausias", "geriausia", "geriausi", "geriausios"),
        "rank": ("numeris 1", "numeris vienas"),
        "guaranteed": ("garantuotas", "garantuota", "garantuoti", "garantuotos"),
    },
    "ca": {
        "revolutionary": (
            "revolucionari",
            "revolucionària",
            "revolucionaria",
            "revolucionaris",
            "revolucionàries",
            "revolucionaries",
        ),
        "best": ("el millor", "la millor", "els millors", "les millors"),
        "rank": ("número 1", "numero 1", "número u", "numero u"),
        "guaranteed": ("garantit", "garantida", "garantits", "garantides"),
    },
    "ca@valencia": {
        "revolutionary": (
            "revolucionari",
            "revolucionària",
            "revolucionaria",
            "revolucionaris",
            "revolucionàries",
            "revolucionaries",
        ),
        "best": ("el millor", "la millor", "els millors", "les millors"),
        "rank": ("número 1", "numero 1", "número u", "numero u"),
        "guaranteed": ("garantit", "garantida", "garantits", "garantides"),
    },
    "gl": {
        "revolutionary": (
            "revolucionario",
            "revolucionaria",
            "revolucionarios",
            "revolucionarias",
        ),
        "best": ("o mellor", "a mellor", "os mellores", "as mellores"),
        "rank": ("número 1", "numero 1", "número un", "numero un"),
        "guaranteed": ("garantido", "garantida", "garantidos", "garantidas"),
    },
    "eu": {
        "revolutionary": ("iraultzaile", "iraultzailea", "iraultzaileak"),
        "best": ("onena", "onenak"),
        "rank": ("zenbakia 1", "1. zenbakia"),
        "guaranteed": ("bermatua", "bermatuta", "bermatutako", "bermatuak"),
    },
    "pt": {
        "revolutionary": (
            "revolucionário",
            "revolucionaria",
            "revolucionários",
            "revolucionárias",
            "revolucionario",
            "revolucionarios",
            "revolucionarias",
        ),
        "best": ("o melhor", "a melhor", "os melhores", "as melhores"),
        "rank": ("número 1", "numero 1", "número um", "numero um"),
        "guaranteed": ("garantido", "garantida", "garantidos", "garantidas"),
    },
}

# Rank marks that are not tied to one language. "#1" is handled separately
# so that a Markdown heading ``## 1.`` is not treated as a rank.
SHARED_RANK: tuple[str, ...] = ("№1", "№ 1", "n° 1", "n°1", "nº 1", "nº1")

# Usual people-facing forms of the cloud product name.
CLOUD_CANONICAL = frozenset(
    {
        "Vilna cloud",
        "Vilna clouds",
        "Vilna хмара",
        "Vilna хмари",
        "Vilna хмарі",
        "Vilna хмару",
        "Vilna хмарою",
        "Vilna хмаро",
        "Vilna хмарам",
        "Vilna хмарами",
        "Vilna хмарах",
        "Vilna хмар",
    }
)

MAX_BYTES = 2 * 1024 * 1024
I18N_DIR = "site/src/i18n"
REFERENCE = "en"

# People-facing suffixes under site/src and docs/ (scripts and pictures are out).
SITE_SUFFIXES = frozenset({".md", ".html", ".txt", ".json", ".css", ".svg"})
DOCS_SUFFIXES = frozenset({".md", ".html", ".txt", ".json", ".css"})

# Known old (path, rule) pairs become warnings, so the check can run in CI.
# Fix the file, then delete the pair from here.
LEGACY: frozenset[tuple[str, str]] = frozenset(
    {
        ("README.es.md", "herkos"),
        ("README.md", "herkos"),
        ("README.uk.md", "herkos"),
        ("backup/README.md", "herkos"),
        ("docs/README.md", "herkos"),
        ("docs/accessibility-orca.md", "herkos"),
        ("docs/alpha-freeze.md", "herkos"),
        ("docs/benchmarks.md", "herkos"),
        ("docs/benchmarks.md", "hype"),
        ("docs/design/brief.md", "herkos"),
        ("docs/design/icons/README.md", "herkos"),
        ("docs/design/icons/system/README.md", "herkos"),
        ("docs/design/sounds/README.md", "herkos"),
        ("docs/design/style/vilna.css", "herkos"),
        ("docs/getting-started.es.md", "herkos"),
        ("docs/getting-started.md", "herkos"),
        ("docs/getting-started.uk.md", "herkos"),
        ("docs/roadmap.md", "herkos"),
        ("gloxi/README.md", "herkos"),
        ("herkos/README.md", "herkos"),
        ("herkos/catalogue/README.md", "herkos"),
        ("image/README.md", "herkos"),
        ("installer/README.md", "herkos"),
        ("mcp/README.md", "herkos"),
        ("mcp/apps/README.md", "herkos"),
        ("mcp/backup/README.md", "herkos"),
        ("mcp/calendar/README.md", "herkos"),
        ("mcp/desktop/README.md", "herkos"),
        ("mcp/files/README.md", "herkos"),
        ("mcp/installer/README.md", "herkos"),
        ("mcp/mail/README.md", "herkos"),
        ("mcp/settings/README.md", "herkos"),
        ("obs/README.md", "herkos"),
        ("obs/packages/vilna-software-picks/README.md", "herkos"),
        ("privacy-gateway/README.md", "hype"),
        ("reports/README.md", "herkos"),
        ("sdk/README.md", "herkos"),
        ("shell-extension/README.md", "herkos"),
        ("thirdparty/claude-desktop/README.md", "herkos"),
        ("thirdparty/cursor/README.md", "herkos"),
    }
)

# Word characters for path tokens (no trailing sentence punctuation).
_PATH_BODY = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789")
_PATH_EXTRA = set("_./\\:~-")
_PATH_CHARS = _PATH_BODY | _PATH_EXTRA

# Internal name of the security layer, as a whole word (not herkosd).
INTERNAL_NAME = re.compile(r"(?<![0-9A-Za-z_])herkos(?:-lite)?(?![0-9A-Za-z_])", re.IGNORECASE)
SANDRO = re.compile(r"(?<![0-9A-Za-z_])sandro(?![0-9A-Za-z_])", re.IGNORECASE)

# "#1" / "# 1" in running text; a Markdown heading at the start of a line is not this.
HASH_RANK = re.compile(r"(?m)(?<!^)(?<![\n#])#\s*1(?![0-9A-Fa-f])")

# People-facing forms of the cloud product name (identifiers are filtered later).
CLOUD_NAME = re.compile(
    r"""
    Vilna
    (?:[\s\u00a0\u202f]+|[-–—])?
    (?:[Cc]louds?|[Хх]мар(?:ами|ах|ам|ою|а|и|і|у|о)?)
    |
    (?:[Cc]louds?|[Хх]мар(?:ами|ах|ам|ою|а|и|і|у|о)?)\s+Vilna
    |
    Вільн[аеиуояії]\s+[Хх]мар(?:ами|ах|ам|ою|а|и|і|у|о)?
    """,
    re.VERBOSE | re.IGNORECASE,
)

SPACE = re.compile(r"[\s\u00a0\u202f]+")
CODE_ID = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)+")


@dataclass(frozen=True)
class Problem:
    path: str
    message: str
    warning: bool = False
    rule: str = ""
    line: int = 0

    def __str__(self) -> str:
        kind = "warning: " if self.warning else ""
        if self.line:
            return f"{self.path}: line {self.line}: {kind}{self.message}"
        return f"{self.path}: {kind}{self.message}"


def error(path: str, message: str, rule: str, line: int = 0) -> Problem:
    return Problem(path, message, False, rule, line)


def warn(path: str, message: str, rule: str, line: int = 0) -> Problem:
    return Problem(path, message, True, rule, line)


def is_in_scope(rel: str) -> bool:
    """Whether a tracked path is a people-facing file this check reads."""
    rel = rel.replace("\\", "/")
    if rel.startswith("docs/adr/") or rel == "docs/adr":
        return False
    name = Path(rel).name
    suffix = Path(rel).suffix.lower()
    if rel.startswith("site/src/"):
        return suffix in SITE_SUFFIXES
    if name.startswith("README") and name.endswith(".md"):
        return True
    return bool(rel.startswith("docs/") and suffix in DOCS_SUFFIXES)


def line_at(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def expand_token(text: str, start: int, end: int) -> str:
    i, j = start, end
    while i > 0 and text[i - 1] in _PATH_CHARS:
        i -= 1
    while j < len(text) and text[j] in _PATH_CHARS:
        j += 1
    return text[i:j]


def in_link_target(text: str, start: int) -> bool:
    """True when ``start`` sits inside an href/src or a Markdown link target."""
    pre = text[max(0, start - 120) : start]
    if re.search(r"""(?:href|src|srcset)\s*=\s*['"][^'"]*$""", pre, re.IGNORECASE):
        return True
    if re.search(r"\]\([^)]*$", pre):
        return True
    return bool(re.search(r"\]:\s*\S*$", pre))


def is_code_path(text: str, start: int, end: int) -> bool:
    """True when the match is a path, file name, module or link target."""
    if in_link_target(text, start):
        return True
    token = expand_token(text, start, end)
    if any(c in token for c in "/\\"):
        return True
    # herkos.md, org.vilna.herkos — a letter or digit on both sides of a dot.
    return bool(re.search(r"[0-9A-Za-z]\.[0-9A-Za-z]", token))


def quoted(value: str) -> str:
    return f"“{value}”"


def check_internal_name(path: str, text: str) -> list[Problem]:
    problems: list[Problem] = []
    for match in INTERNAL_NAME.finditer(text):
        if is_code_path(text, match.start(), match.end()):
            continue
        problems.append(
            error(
                path,
                f"people-facing text uses {quoted(match.group())}; "
                "the public name of the security layer is Sandro",
                "herkos",
                line_at(text, match.start()),
            )
        )
    return problems


def hype_terms() -> list[str]:
    """Every marketing term, longest first so “no. 1” wins over a shorter mark."""
    terms: list[str] = list(SHARED_RANK)
    for groups in HYPE.values():
        for words in groups.values():
            terms.extend(words)
    # Unique, longest first.
    seen: set[str] = set()
    unique: list[str] = []
    for term in terms:
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            unique.append(term)
    unique.sort(key=lambda t: (-len(t), t.casefold()))
    return unique


def word_pattern(term: str) -> re.Pattern[str]:
    """A whole-word / whole-phrase pattern for one marketing term."""
    escaped = re.escape(term)
    # A term that starts or ends with a letter or digit needs a boundary;
    # marks such as «№1» only need a digit boundary after the number.
    if term[0].isalnum():
        escaped = r"(?<![0-9A-Za-z\u00c0-\u024f\u0400-\u04ff])" + escaped
    if term[-1].isalnum():
        escaped = escaped + r"(?![0-9A-Za-z\u00c0-\u024f\u0400-\u04ff])"
    elif term[-1].isdigit() or term.endswith("1"):
        escaped = escaped + r"(?!\d)"
    return re.compile(escaped, re.IGNORECASE)


def hype_patterns() -> tuple[tuple[str, re.Pattern[str]], ...]:
    return tuple((term, word_pattern(term)) for term in hype_terms())


def check_hype(path: str, text: str) -> list[Problem]:
    problems: list[Problem] = []
    covered = [False] * len(text)
    for _term, pattern in hype_patterns():
        for match in pattern.finditer(text):
            if any(covered[i] for i in range(match.start(), match.end())):
                continue
            if in_link_target(text, match.start()):
                continue
            for i in range(match.start(), match.end()):
                covered[i] = True
            problems.append(
                error(
                    path,
                    f"marketing wording {quoted(match.group())} is not allowed",
                    "hype",
                    line_at(text, match.start()),
                )
            )
    for match in HASH_RANK.finditer(text):
        if any(covered[i] for i in range(match.start(), match.end())):
            continue
        if in_link_target(text, match.start()):
            continue
        problems.append(
            error(
                path,
                f"marketing wording {quoted(match.group())} is not allowed",
                "hype",
                line_at(text, match.start()),
            )
        )
    problems.sort(key=lambda p: (p.line, p.message))
    return problems


def normalize_spaces(value: str) -> str:
    return SPACE.sub(" ", value).strip()


def is_cloud_identifier(value: str) -> bool:
    """``vilna-cloud`` and other lowercase kebab/snake identifiers are code."""
    return CODE_ID.fullmatch(value) is not None


def is_canonical_cloud(value: str) -> bool:
    return normalize_spaces(value) in CLOUD_CANONICAL


def check_cloud(path: str, text: str) -> list[Problem]:
    problems: list[Problem] = []
    for match in CLOUD_NAME.finditer(text):
        raw = match.group()
        if is_cloud_identifier(raw) or is_canonical_cloud(raw):
            continue
        if in_link_target(text, match.start()):
            continue
        problems.append(
            error(
                path,
                f"the product name {quoted(raw)} is not the usual form "
                "(“Vilna cloud” or “Vilna хмара”)",
                "cloud",
                line_at(text, match.start()),
            )
        )
    return problems


def walk_strings(obj: object, prefix: str = "") -> list[tuple[str, str]]:
    """``(key path, text)`` for every string in a JSON value."""
    if isinstance(obj, str):
        return [(prefix or "(root)", obj)]
    out: list[tuple[str, str]] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            child = f"{prefix}.{key}" if prefix else str(key)
            out.extend(walk_strings(value, child))
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            child = f"{prefix}[{index}]" if prefix else f"[{index}]"
            out.extend(walk_strings(value, child))
    return out


def language_of(path: str) -> str:
    name = Path(path).name
    return name[:-5] if name.endswith(".json") else name


def load_json(path: str, data: bytes) -> tuple[object | None, list[Problem]]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, [error(path, "the file is not valid UTF-8", "encoding")]
    if text.startswith("\ufeff"):
        text = text[1:]
    try:
        return json.loads(text), []
    except json.JSONDecodeError as err:
        return None, [error(path, f"the file is not valid JSON: {err.msg}", "json")]


def check_sandro_catalog(
    path: str,
    catalog: object,
    reference: dict[str, str],
) -> list[Problem]:
    problems: list[Problem] = []
    for key, text in walk_strings(catalog):
        source = reference.get(key)
        if source is None or not SANDRO.search(source):
            continue
        if SANDRO.search(text):
            continue
        problems.append(
            error(
                path,
                f"{key}: the English string has Sandro, the translation does not",
                "sandro",
            )
        )
    return problems


def downgrade(problem: Problem, legacy: frozenset[tuple[str, str]]) -> Problem:
    if (problem.path, problem.rule) in legacy:
        return Problem(problem.path, problem.message, True, problem.rule, problem.line)
    return problem


def decode_text(path: str, data: bytes) -> tuple[str | None, list[Problem]]:
    """UTF-8 text, with a warning when a byte order mark is present."""
    problems: list[Problem] = []
    if data.startswith(b"\xef\xbb\xbf"):
        problems.append(warn(path, "UTF-8 byte order mark", "bom"))
        data = data[3:]
    try:
        return data.decode("utf-8"), problems
    except UnicodeDecodeError:
        return None, [error(path, "the file is not valid UTF-8", "encoding")]


def check_paths(
    root: Path,
    paths: Sequence[str],
    *,
    legacy: frozenset[tuple[str, str]] | None = None,
    max_bytes: int = MAX_BYTES,
    report_unused_legacy: bool = False,
) -> list[Problem]:
    """Check people-facing files ``paths`` (relative to ``root``)."""
    legacy = LEGACY if legacy is None else legacy
    problems: list[Problem] = []
    used_legacy: set[tuple[str, str]] = set()
    i18n_bytes: dict[str, bytes] = {}

    for rel in paths:
        path = root / rel
        try:
            if path.is_symlink():
                problems.append(error(rel, "symbolic link is not read", "link"))
                continue
            if not path.is_file():
                problems.append(error(rel, "cannot read the file: not a regular file", "read"))
                continue
            size = path.stat().st_size
            if size > max_bytes:
                problems.append(
                    error(
                        rel,
                        f"text file of {size} bytes is over the limit of {max_bytes}",
                        "size",
                    )
                )
                continue
            data = path.read_bytes()
        except OSError as err:
            problems.append(error(rel, f"cannot read the file: {err.strerror or err}", "read"))
            continue
        text, decode_problems = decode_text(rel, data)
        problems.extend(decode_problems)
        if text is None:
            continue
        problems.extend(check_internal_name(rel, text))
        problems.extend(check_hype(rel, text))
        problems.extend(check_cloud(rel, text))
        if rel.replace("\\", "/").startswith(I18N_DIR + "/") and rel.endswith(".json"):
            i18n_bytes[rel.replace("\\", "/")] = data

    problems.extend(check_i18n_sandro(root, i18n_bytes))

    downgraded: list[Problem] = []
    for problem in problems:
        item = downgrade(problem, legacy)
        if item.warning and (item.path, item.rule) in legacy:
            used_legacy.add((item.path, item.rule))
        downgraded.append(item)

    if report_unused_legacy:
        for path, rule in sorted(legacy - used_legacy):
            downgraded.append(
                warn(
                    path,
                    f"{rule} is in LEGACY but not found: delete it",
                    "legacy",
                )
            )
    return downgraded


def check_i18n_sandro(root: Path, loaded: dict[str, bytes]) -> list[Problem]:
    """Sandro must stay in every translation of an English string that has it."""
    if not loaded and not (root / I18N_DIR / f"{REFERENCE}.json").is_file():
        return []
    problems: list[Problem] = []
    catalogs: dict[str, object | None] = {}
    for rel, data in loaded.items():
        catalog, load_problems = load_json(rel, data)
        problems.extend(load_problems)
        catalogs[rel] = catalog

    # Group by folder so a later extra catalogue still finds en.json.
    folders: dict[str, list[str]] = {}
    for rel in catalogs:
        parent = str(Path(rel).parent).replace("\\", "/")
        folders.setdefault(parent, []).append(rel)

    for folder, group in folders.items():
        ref_path = next((p for p in group if language_of(p) == REFERENCE), None)
        ref_strings: dict[str, str] | None = None
        if ref_path is not None:
            catalog = catalogs.get(ref_path)
            if catalog is not None:
                ref_strings = dict(walk_strings(catalog))
        else:
            candidate = (
                f"{folder}/{REFERENCE}.json" if folder not in (".", "") else f"{REFERENCE}.json"
            )
            candidate_file = root / candidate
            if candidate_file.is_file():
                catalog, load_problems = load_json(candidate, candidate_file.read_bytes())
                problems.extend(load_problems)
                if catalog is not None:
                    ref_strings = dict(walk_strings(catalog))
        if ref_strings is None:
            continue
        for rel in group:
            if language_of(rel) == REFERENCE:
                continue
            catalog = catalogs.get(rel)
            if catalog is None:
                continue
            problems.extend(check_sandro_catalog(rel, catalog, ref_strings))
    return problems


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout
    names = [p for p in out.decode("utf-8", errors="surrogateescape").split("\0") if p]
    return sorted(p for p in names if is_in_scope(p))


def main(argv: list[str] | None = None) -> int:
    try:
        usage = "usage: python3 tools/check_site_terms.py [--root DIR] [FILE ...]"
        args = sys.argv[1:] if argv is None else argv
        # Manual parse so an unknown option is exit 2, not a traceback,
        # and --help is exit 0 with the usage line on stderr (same as the
        # other tools/check_*.py checkers).
        root = ROOT
        files: list[str] = []
        i = 0
        while i < len(args):
            arg = args[i]
            if arg in ("-h", "--help"):
                print(usage, file=sys.stderr)
                return 0
            if arg == "--root":
                if i + 1 >= len(args):
                    print(usage, file=sys.stderr)
                    return 2
                root = Path(args[i + 1])
                i += 2
                continue
            if arg.startswith("-"):
                print(usage, file=sys.stderr)
                return 2
            files.append(arg.replace("\\", "/"))
            i += 1
        try:
            tracked = tracked_files(root)
        except (OSError, subprocess.CalledProcessError) as err:
            print(f"cannot list files with git ls-files: {err}", file=sys.stderr)
            return 2
        unknown = [a for a in files if a not in set(tracked)]
        if unknown:
            print(f"not a tracked people-facing file: {', '.join(unknown)}", file=sys.stderr)
            return 2
        if not tracked:
            print("no tracked people-facing files found", file=sys.stderr)
            return 2
        chosen = files or tracked
        problems = check_paths(
            root,
            chosen,
            report_unused_legacy=not files,
        )
        for problem in problems:
            print(problem, file=sys.stderr)
        errors = sum(not p.warning for p in problems)
        print(f"{len(chosen)} files checked: {errors} errors, {len(problems) - errors} warnings")
        return 1 if errors else 0
    except (OSError, ValueError) as err:
        print(f"{os.path.basename(__file__)}: cannot check: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    # A file name that is not UTF-8 is printed escaped, not as a traceback.
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
