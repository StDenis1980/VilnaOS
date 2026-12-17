#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Register of the models Gloxi uses and their licences (D189).

The register is a TOML file (tools/model_licences.toml by default). Every
[[model]] table has:

* id: unique, lower-case letters, digits, '.', '_' and '-';
* family; name (optional);
* params_b: a positive number, or "unknown";
* licence_spdx_or_name: an SPDX identifier, an SPDX expression with AND/OR,
  or a known licence name (Gemma Terms of Use, OpenRAIL ...);
* licence_url: an https:// URL, or "unknown";
* redistribution and commercial_use: yes, no, conditional or unknown;
* conditions: required (a non-empty list of texts) when redistribution or
  commercial use is "conditional";
* attribution_text: the credit line, empty only when the licence needs none;
* languages: a list of ISO 639 codes (uk, pt-PT, ca@valencia);
* sha256_of_gguf (optional): 64 lower-case hex digits;
* source_url: an https:// URL;
* checked_on: the date the licence was checked (TOML date or YYYY-MM-DD);
* repo_pin (optional): where the model is pinned in the repository.

Commands:

    python3 tools/model_licences.py check [--register FILE] [--today DATE] [--json]
    python3 tools/model_licences.py notice [--register FILE] [--today DATE]

check validates the register and sorts the models:

* may be put in the image: redistribution and commercial use are "yes";
* may be offered with consent: one of them is "conditional" (the conditions
  are shown and go into the NOTICE);
* may not: one of them is "no", or the licence is known to be non-commercial
  or to restrict redistribution (CC-BY-NC, Gemma Terms ...);
* unknown: one of them is "unknown", or the licence is not known.

The licence decides too: a non-commercial licence makes the model "may not"
even if the entry says "yes", and commercial_use "yes" with such a licence
is an error. checked_on older than 120 days is an error.

notice prints a NOTICE fragment (Markdown) with the attribution of every
model that may be shipped, grouped by licence, and the conditions of the
conditional ones.

Exit codes: 0 the register is valid and every model may be shipped (in the
image or with consent); 1 the register has errors, or a model may not be
shipped or is unknown; 2 usage, the tool is switched off, or the register
cannot be read (missing, too large, not UTF-8, not TOML, too deeply nested).

Limits: the register is at most 1 MiB, 500 models, arrays and inline tables
nested at most 8 deep, a string at most 2000 characters, a list at most 200
items. Control, format and line-separator characters (NUL, bidi overrides,
zero-width characters) are refused, and look-alike letters in a licence name
are reported, so that a licence cannot be spoofed.

Stdlib only, no network. The tool is switched off unless
VILNA_MODEL_LICENCES=1.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gettext
import json
import math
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

DOMAIN = "model_licences"
ENV_FLAG = "VILNA_MODEL_LICENCES"
DEFAULT_REGISTER = Path(__file__).resolve().parent / "model_licences.toml"

MAX_BYTES = 1 << 20
MAX_MODELS = 500
MAX_DEPTH = 8
MAX_STRING = 2000
MAX_LIST = 200
MAX_AGE_DAYS = 120


def _(text: str) -> str:
    return gettext.dgettext(DOMAIN, text)


# --- licence knowledge ---------------------------------------------------------------

# SPDX identifiers that allow redistribution and commercial use. The permissive
# set of tools/check_licence_mix.py, plus the GPL/LGPL family and share-alike
# licences (redistribution allowed, under their conditions).
FREE_IDS = frozenset(
    word.lower()
    for word in [
        "0BSD",
        "Apache-2.0",
        "Apache-1.1",
        "BlueOak-1.0.0",
        "BSD-1-Clause",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "BSD-3-Clause-Clear",
        "BSL-1.0",
        "CC0-1.0",
        "CC-BY-3.0",
        "CC-BY-4.0",
        "HPND",
        "ISC",
        "MIT",
        "MIT-0",
        "NCSA",
        "Python-2.0",
        "PSF-2.0",
        "Unicode-3.0",
        "Unlicense",
        "WTFPL",
        "X11",
        "Zlib",
        "LGPL-2.1-only",
        "LGPL-2.1-or-later",
        "LGPL-3.0-only",
        "LGPL-3.0-or-later",
        "GPL-2.0-only",
        "GPL-2.0-or-later",
        "GPL-3.0-only",
        "GPL-3.0-or-later",
        "MPL-2.0",
        "CC-BY-SA-4.0",
        "CC-BY-SA-3.0",
    ]
)
# Licences that need attribution in a NOTICE.
ATTRIBUTION_IDS = frozenset(
    word.lower()
    for word in [
        "Apache-2.0",
        "Apache-1.1",
        "BSD-3-Clause",
        "BSD-2-Clause",
        "MIT",
        "MIT-0",
        "ISC",
        "CC-BY-3.0",
        "CC-BY-4.0",
        "CC-BY-SA-3.0",
        "CC-BY-SA-4.0",
    ]
)
# Licences that forbid commercial use.
NONCOMMERCIAL_IDS = frozenset(
    word.lower()
    for word in [
        "CC-BY-NC-3.0",
        "CC-BY-NC-4.0",
        "CC-BY-NC-SA-3.0",
        "CC-BY-NC-SA-4.0",
        "CC-BY-NC-ND-3.0",
        "CC-BY-NC-ND-4.0",
    ]
)
# Licences that forbid sharing modified versions.
NO_DERIVATIVES_IDS = frozenset({"cc-by-nd-4.0", "cc-by-nd-3.0"})

# Known licence names that are not SPDX identifiers (lower case, single spaces).
KNOWN_NAMES: dict[str, str] = {
    "gemma terms of use": "restricted",
    "gemma": "restricted",
    "llama 2 community license": "conditional",
    "llama 3 community license": "conditional",
    "llama 3.1 community license": "conditional",
    "llama 3.2 community license": "conditional",
    "openrail": "conditional",
    "openrail++": "conditional",
    "open rail-d": "conditional",
    "openrail-d": "conditional",
    "creative ml openrail-m": "conditional",
    "qwen research": "noncommercial",
    "qwen research license": "noncommercial",
    "cc-by-nc": "noncommercial",
}

TRISTATE = ("yes", "no", "conditional", "unknown")
REQUIRED = (
    "id",
    "family",
    "params_b",
    "licence_spdx_or_name",
    "licence_url",
    "redistribution",
    "commercial_use",
    "attribution_text",
    "languages",
    "source_url",
    "checked_on",
)
OPTIONAL = ("name", "conditions", "sha256_of_gguf", "repo_pin")

ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")
LANG_RE = re.compile(r"[a-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})?(?:@[a-z]{2,12})?")
SHA_RE = re.compile(r"[0-9a-f]{64}")
URL_RE = re.compile(r"https://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{1,1900}")
SPDX_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+-]*")


class RegisterError(Exception):
    """The register cannot be read at all (exit 2)."""


@dataclass
class Finding:
    level: str  # "error" or "warning"
    model: str
    text: str


@dataclass
class Entry:
    index: int
    data: dict
    ident: str
    status: str = "unknown"  # image | consent | no | unknown
    licence_class: str = "unknown"  # free | conditional | restricted | noncommercial | unknown
    reasons: list[str] = field(default_factory=list)


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def _invisible(ch: str) -> bool:
    return ch != " " and (
        unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp")
        or (not ch.isascii() and ch.isspace())
    )


def clean(text: object, limit: int = 200, ascii_only: bool = False) -> str:
    """Text safe to print: control and format characters escaped, length capped.

    With ascii_only, every non-ASCII character is escaped too (for licence names,
    so that look-alike letters cannot pass for the real name on a terminal).
    """
    s = str(text)
    out = []
    for ch in s[:limit]:
        if ch == "\t":
            out.append(" ")
        elif _invisible(ch) or (ascii_only and not ch.isascii()):
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    if len(s) > limit:
        out.append("...")
    return "".join(out)


def bad_chars(text: str) -> bool:
    return any(_invisible(ch) and ch != "\t" for ch in text)


# --- reading -------------------------------------------------------------------------


def read_register(path: Path) -> dict:
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise RegisterError(_("the register is not a regular file"))
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with open(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                raise RegisterError(_("the register is not a regular file"))
            raw = fh.read(MAX_BYTES + 1)
    except OSError as exc:
        raise RegisterError(
            _("cannot read the register: {why}").format(why=clean(exc.strerror or exc))
        ) from None
    if len(raw) > MAX_BYTES:
        raise RegisterError(_("the register is larger than {n} bytes").format(n=MAX_BYTES))
    if b"\x00" in raw:
        raise RegisterError(_("the register contains a NUL byte"))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise RegisterError(_("the register is not UTF-8")) from None
    if text.startswith("\ufeff"):
        text = text[1:]
    if nesting(text) > MAX_DEPTH:
        raise RegisterError(_("arrays or inline tables nested deeper than {n}").format(n=MAX_DEPTH))
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise RegisterError(
            _("the register is not valid TOML: {why}").format(why=clean(exc))
        ) from None
    except RecursionError:
        raise RegisterError(_("the register is nested too deeply")) from None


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
                while j >= 0 and ch == '"' and text[j - 1] == "\\":
                    j = text.find(ch * 3, j + 1)
                i = n if j < 0 else j + 3
                # a closing delimiter may be followed by more quotes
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


# --- licence classification ------------------------------------------------------------


def classify_licence(name: str) -> tuple[str, bool]:
    """(class, known). Class: free | conditional | restricted | noncommercial | unknown."""
    key = " ".join(name.split()).lower()
    if key in KNOWN_NAMES:
        return KNOWN_NAMES[key], True
    tokens = key.split()
    if not tokens:
        return "unknown", False
    parts: list[str] = []
    ops: list[str] = []
    expect_part = True
    for tok in tokens:
        if expect_part:
            if not SPDX_TOKEN_RE.fullmatch(tok) or tok in ("and", "or"):
                return "unknown", False
            parts.append(tok[:-1] + "-or-later" if tok.endswith("+") else tok)
            expect_part = False
        else:
            if tok not in ("and", "or"):
                return "unknown", False
            ops.append(tok)
            expect_part = True
    if expect_part:
        return "unknown", False
    classes = []
    for p in parts:
        if p in FREE_IDS:
            classes.append("free")
        elif p in NONCOMMERCIAL_IDS:
            classes.append("noncommercial")
        elif p in NO_DERIVATIVES_IDS:
            classes.append("restricted")
        else:
            return "unknown", False
    if not ops:
        return classes[0], True
    if "and" in ops and "or" in ops:
        return "unknown", False
    # AND: every licence applies, the worst wins. OR: one may be chosen, the best wins.
    order = {"free": 0, "conditional": 1, "restricted": 2, "noncommercial": 3}
    if "and" in ops:
        return max(classes, key=order.__getitem__), True
    return min(classes, key=order.__getitem__), True


def needs_attribution(name: str) -> bool:
    key = " ".join(name.split()).lower()
    return any(tok in ATTRIBUTION_IDS for tok in key.split())


def lookalike(name: str) -> bool:
    """Non-ASCII characters or compatibility forms in a licence name."""
    return any(not ch.isascii() for ch in name) or unicodedata.normalize("NFKC", name) != name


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


def check_strings(
    value: object, where: str, ident: str, out: list[Finding], depth: int = 0
) -> None:
    if depth > MAX_DEPTH:
        out.append(Finding("error", ident, _("{where}: nested too deeply").format(where=where)))
        return
    if isinstance(value, str):
        if len(value) > MAX_STRING:
            out.append(
                Finding(
                    "error",
                    ident,
                    _("{where}: longer than {n} characters").format(where=where, n=MAX_STRING),
                )
            )
        if bad_chars(value):
            out.append(
                Finding(
                    "error",
                    ident,
                    _("{where}: contains control or invisible characters").format(where=where),
                )
            )
    elif isinstance(value, list):
        if len(value) > MAX_LIST:
            out.append(
                Finding(
                    "error",
                    ident,
                    _("{where}: more than {n} items").format(where=where, n=MAX_LIST),
                )
            )
        for item in value[:MAX_LIST]:
            check_strings(item, where, ident, out, depth + 1)
    elif isinstance(value, dict):
        for k, item in value.items():
            check_strings(k, where, ident, out, depth + 1)
            check_strings(item, where, ident, out, depth + 1)


def validate(doc: dict, today: dt.date) -> tuple[list[Entry], list[Finding]]:
    findings: list[Finding] = []
    for key in doc:
        if key not in ("schema", "model"):
            findings.append(
                Finding("warning", "-", _("unknown top-level key {key}").format(key=clean(key, 60)))
            )
    if "schema" in doc and (doc["schema"] != 1 or isinstance(doc["schema"], bool)):
        findings.append(Finding("error", "-", _("schema must be 1")))
    models = doc.get("model", [])
    if not isinstance(models, list) or not all(isinstance(m, dict) for m in models):
        findings.append(Finding("error", "-", _("[[model]] must be a list of tables")))
        return [], findings
    if len(models) > MAX_MODELS:
        findings.append(Finding("error", "-", _("more than {n} models").format(n=MAX_MODELS)))
        return [], findings
    if not models:
        findings.append(Finding("warning", "-", _("the register has no models")))
    entries: list[Entry] = []
    seen: dict[str, int] = {}
    for i, m in enumerate(models):
        raw_id = m.get("id")
        ident = clean(raw_id, 60) if isinstance(raw_id, str) and raw_id else f"#{i + 1}"
        e = Entry(i, m, ident)
        entries.append(e)
        for key, value in m.items():
            check_strings(value, clean(key, 40), ident, findings)
            if key not in REQUIRED and key not in OPTIONAL:
                findings.append(
                    Finding("warning", ident, _("unknown field {key}").format(key=clean(key, 40)))
                )
        for key in REQUIRED:
            if key not in m:
                findings.append(Finding("error", ident, _("missing field {key}").format(key=key)))
        if not isinstance(raw_id, str) or not ID_RE.fullmatch(raw_id):
            if "id" in m:
                findings.append(
                    Finding(
                        "error", ident, _("id must be lower-case letters, digits, '.', '_' or '-'")
                    )
                )
        elif raw_id in seen:
            findings.append(
                Finding(
                    "error", ident, _("duplicate id (also model #{n})").format(n=seen[raw_id] + 1)
                )
            )
        else:
            seen[raw_id] = i
        validate_entry(e, today, findings)
    return entries, findings


def _text_field(
    m: dict, key: str, ident: str, findings: list[Finding], allow_empty: bool = False
) -> str | None:
    if key not in m:
        return None
    v = m[key]
    if not isinstance(v, str):
        findings.append(Finding("error", ident, _("{key} must be text").format(key=key)))
        return None
    if not allow_empty and not v.strip():
        findings.append(Finding("error", ident, _("{key} is empty").format(key=key)))
        return None
    return v


def validate_entry(e: Entry, today: dt.date, findings: list[Finding]) -> None:
    m, ident = e.data, e.ident
    for key in ("family", "name", "repo_pin"):
        _text_field(m, key, ident, findings)
    p = m.get("params_b")
    if "params_b" in m:
        if isinstance(p, str):
            if p != "unknown":
                findings.append(
                    Finding("error", ident, _("params_b must be a number or 'unknown'"))
                )
        elif (
            isinstance(p, bool)
            or not isinstance(p, (int, float))
            or not math.isfinite(p)
            or not (0 < p < 100000)
        ):
            findings.append(
                Finding("error", ident, _("params_b must be a positive number or 'unknown'"))
            )

    licence = _text_field(m, "licence_spdx_or_name", ident, findings)
    if licence is not None:
        if lookalike(licence):
            findings.append(
                Finding(
                    "error", ident, _("licence name contains look-alike or non-ASCII characters")
                )
            )
        else:
            e.licence_class, known = classify_licence(licence)
            if not known:
                findings.append(
                    Finding(
                        "error",
                        ident,
                        _("licence '{lic}' is neither an SPDX identifier nor a known name").format(
                            lic=clean(licence, 80)
                        ),
                    )
                )
            if licence != " ".join(licence.split()):
                findings.append(Finding("warning", ident, _("licence name has extra spaces")))

    url = _text_field(m, "licence_url", ident, findings)
    if url is not None and url != "unknown" and not URL_RE.fullmatch(url):
        findings.append(
            Finding("error", ident, _("licence_url must be an https:// URL or 'unknown'"))
        )
    src = _text_field(m, "source_url", ident, findings)
    if src is not None and not URL_RE.fullmatch(src):
        findings.append(Finding("error", ident, _("source_url must be an https:// URL")))

    tri: dict[str, str] = {}
    for key in ("redistribution", "commercial_use"):
        v = _text_field(m, key, ident, findings)
        if v is not None:
            if v not in TRISTATE:
                findings.append(
                    Finding(
                        "error",
                        ident,
                        _("{key} must be yes, no, conditional or unknown").format(key=key),
                    )
                )
            else:
                tri[key] = v
    conds = m.get("conditions")
    if conds is not None and (
        not isinstance(conds, list) or not all(isinstance(c, str) and c.strip() for c in conds)
    ):
        findings.append(Finding("error", ident, _("conditions must be a list of non-empty texts")))
        conds = None
    if "conditional" in tri.values() and not conds:
        findings.append(
            Finding("error", ident, _("'conditional' needs a non-empty conditions list"))
        )

    attr = _text_field(m, "attribution_text", ident, findings, allow_empty=True)
    if (
        attr is not None
        and not attr.strip()
        and licence is not None
        and not lookalike(licence)
        and needs_attribution(licence)
    ):
        findings.append(
            Finding(
                "error",
                ident,
                _("licence {lic} needs attribution_text").format(lic=clean(licence, 40)),
            )
        )

    langs = m.get("languages")
    if "languages" in m:
        if not isinstance(langs, list) or not all(isinstance(x, str) for x in langs):
            findings.append(Finding("error", ident, _("languages must be a list of ISO codes")))
        else:
            for code in langs[:MAX_LIST]:
                if not LANG_RE.fullmatch(code):
                    findings.append(
                        Finding(
                            "error",
                            ident,
                            _("'{code}' is not an ISO language code").format(code=clean(code, 30)),
                        )
                    )
            if len(set(langs)) != len(langs):
                findings.append(Finding("warning", ident, _("languages repeats a code")))

    sha = m.get("sha256_of_gguf")
    if sha is not None and (not isinstance(sha, str) or not SHA_RE.fullmatch(sha)):
        findings.append(
            Finding("error", ident, _("sha256_of_gguf must be 64 lower-case hex digits"))
        )

    if "checked_on" in m:
        d = parse_date(m["checked_on"])
        if d is None:
            findings.append(Finding("error", ident, _("checked_on must be a date (YYYY-MM-DD)")))
        elif d > today:
            findings.append(
                Finding("error", ident, _("checked_on {d} is in the future").format(d=d))
            )
        elif (today - d).days > MAX_AGE_DAYS:
            findings.append(
                Finding(
                    "error",
                    ident,
                    _("licence check of {d} is older than {n} days").format(d=d, n=MAX_AGE_DAYS),
                )
            )

    decide(e, tri, findings)


def decide(e: Entry, tri: dict[str, str], findings: list[Finding]) -> None:
    red = tri.get("redistribution", "unknown")
    com = tri.get("commercial_use", "unknown")
    lc = e.licence_class
    if lc == "noncommercial" and com == "yes":
        findings.append(
            Finding(
                "error", e.ident, _("commercial_use is 'yes' but the licence is non-commercial")
            )
        )
    if lc == "noncommercial" or lc == "restricted" or red == "no" or com == "no":
        e.status = "no"
        if red == "no":
            e.reasons.append(_("redistribution: no"))
        if com == "no":
            e.reasons.append(_("commercial use: no"))
        if lc == "noncommercial":
            e.reasons.append(_("non-commercial licence"))
        if lc == "restricted":
            e.reasons.append(_("the licence restricts redistribution"))
        return
    if lc == "unknown" or red == "unknown" or com == "unknown":
        e.status = "unknown"
        if lc == "unknown":
            e.reasons.append(_("licence not known"))
        if red == "unknown":
            e.reasons.append(_("redistribution: unknown"))
        if com == "unknown":
            e.reasons.append(_("commercial use: unknown"))
        return
    if red == "conditional" or com == "conditional" or lc == "conditional":
        e.status = "consent"
        if lc == "conditional" and red == "yes" and com == "yes":
            e.reasons.append(_("the licence has conditions"))
            if not e.data.get("conditions"):
                findings.append(
                    Finding(
                        "error",
                        e.ident,
                        _("a licence with conditions needs a non-empty conditions list"),
                    )
                )
        return
    e.status = "image"


# --- output ----------------------------------------------------------------------------

GROUPS = (
    ("image", "May be put in the image"),
    ("consent", "May be offered with consent"),
    ("no", "May not be redistributed"),
    ("unknown", "Unknown: decide before shipping"),
)


def licence_of(e: Entry) -> str:
    v = e.data.get("licence_spdx_or_name")
    return clean(v, 80, ascii_only=True) if isinstance(v, str) else "?"


def render_check(entries: list[Entry], findings: list[Finding]) -> str:
    lines = []
    for f in findings:
        lines.append(f"{f.level:7} {clean(f.model, 60):40} {f.text}")
    for status, title in GROUPS:
        group = [e for e in entries if e.status == status]
        lines.append(f"{_(title)} ({len(group)}):")
        for e in group:
            extra = "; ".join(e.reasons)
            conds = e.data.get("conditions")
            if status == "consent" and isinstance(conds, list):
                shown = "; ".join(clean(c, 200) for c in conds if isinstance(c, str))
                if shown:
                    extra = (extra + "; " if extra else "") + _("conditions: ") + shown
            lines.append(
                f"  {clean(e.ident, 60)}  [{licence_of(e)}]" + (f"  {extra}" if extra else "")
            )
    errors = sum(f.level == "error" for f in findings)
    lines.append(_("{n} models, {e} errors").format(n=len(entries), e=errors))
    return "\n".join(lines)


def render_notice(entries: list[Entry]) -> str:
    lines = ["NOTICE", "", _("Models used by Vilna OS and their licences."), ""]
    shipped = [e for e in entries if e.status in ("image", "consent")]
    by_lic: dict[str, list[Entry]] = {}
    for e in shipped:
        by_lic.setdefault(licence_of(e), []).append(e)
    for lic in sorted(by_lic):
        lines.append(f"## {lic}")
        lines.append("")
        for e in by_lic[lic]:
            name = e.data.get("name")
            title = clean(name, 120) if isinstance(name, str) and name else clean(e.ident, 60)
            attr = e.data.get("attribution_text")
            attr_s = (
                clean(attr, 400)
                if isinstance(attr, str) and attr.strip()
                else _("(no attribution given)")
            )
            line = f"* {title}: {attr_s}"
            src = e.data.get("source_url")
            if isinstance(src, str):
                line += f" <{clean(src, 400)}>"
            if e.status == "consent":
                line += " " + _("(offered with consent)")
            lines.append(line)
            conds = e.data.get("conditions")
            if e.status == "consent" and isinstance(conds, list):
                for c in conds:
                    if isinstance(c, str):
                        lines.append(f"  * {_('Condition:')} {clean(c, 400)}")
        lines.append("")
    left = [e for e in entries if e.status not in ("image", "consent")]
    if left:
        lines.append("## " + _("Not included (may not be redistributed or unknown)"))
        lines.append("")
        for e in left:
            lines.append(f"* {clean(e.ident, 60)} [{licence_of(e)}]")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def as_json(entries: list[Entry], findings: list[Finding]) -> str:
    return json.dumps(
        {
            "models": [
                {
                    "id": clean(e.ident, 60),
                    "licence": licence_of(e),
                    "licence_class": e.licence_class,
                    "status": e.status,
                    "reasons": e.reasons,
                }
                for e in entries
            ],
            "findings": [
                {"level": f.level, "model": clean(f.model, 60), "text": f.text} for f in findings
            ],
        },
        indent=2,
        ensure_ascii=True,
    )


def exit_code(entries: list[Entry], findings: list[Finding]) -> int:
    if any(f.level == "error" for f in findings):
        return 1
    if any(e.status in ("no", "unknown") for e in entries):
        return 1
    return 0


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # usage errors exit 2
        self.print_usage(sys.stderr)
        print(f"{DOMAIN}: {clean(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = Parser(
        prog="model_licences.py", description=_("Register of models and their licences.")
    )
    parser.add_argument("command", choices=("check", "notice"))
    parser.add_argument("register_pos", nargs="?", metavar="REGISTER")
    parser.add_argument("--register", metavar="FILE")
    parser.add_argument("--today", metavar="YYYY-MM-DD", help=_("date used for the 120-day rule"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not enabled(env):
        print(
            _("{d}: switched off. Set {flag}=1 to use it.").format(d=DOMAIN, flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    if args.register and args.register_pos:
        print(_("{d}: give the register once").format(d=DOMAIN), file=sys.stderr)
        return 2
    if args.json and args.command != "check":
        print(_("{d}: --json works with check only").format(d=DOMAIN), file=sys.stderr)
        return 2
    today = dt.date.today()
    if args.today is not None:
        parsed = parse_date(args.today)
        if parsed is None:
            print(_("{d}: --today must be YYYY-MM-DD").format(d=DOMAIN), file=sys.stderr)
            return 2
        today = parsed
    path = Path(args.register or args.register_pos or DEFAULT_REGISTER)
    try:
        doc = read_register(path)
    except RegisterError as exc:
        print(f"{DOMAIN}: {exc}", file=sys.stderr)
        return 2
    entries, findings = validate(doc, today)
    code = exit_code(entries, findings)
    if args.command == "notice":
        if any(f.level == "error" for f in findings):
            print(render_check(entries, findings), file=sys.stderr)
            return code
        sys.stdout.write(render_notice(entries))
        return code
    print(as_json(entries, findings) if args.json else render_check(entries, findings))
    return code


if __name__ == "__main__":
    sys.exit(main())
