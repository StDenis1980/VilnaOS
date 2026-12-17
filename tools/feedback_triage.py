#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Sort tester feedback and crash reports into draft issues (alpha, issues #495 and #506).

    python3 tools/feedback_triage.py FOLDER                 # Markdown summary and drafts
    python3 tools/feedback_triage.py FOLDER --json          # the same as JSON
    python3 tools/feedback_triage.py FOLDER --output DIR    # summary.md, triage.json, draft-*.md
    python3 tools/feedback_triage.py FOLDER --min-count 2   # drafts only for repeated groups

FOLDER holds reports in the formats of ADR 0018 and reports/docs/protocol.md:

* ``*.json``: one ``POST /v1/crash`` or ``POST /v1/feedback`` body, a list of them, or an
  export object with a ``reports``, ``crashes``, ``feedback`` or ``items`` list;
* ``*.jsonl``: one such body per line;
* ``*.txt``: a local Gloxi crash report (``gloxi/crash.py``: "Gloxi 0.2.1 crashed at ...",
  "Error: KeyError", frames ``gloxi/chat.py:12 in f``), or else plain feedback text.

Everything in the folder is untrusted data: it is read, never executed, imported or opened
as a link. A file over ``MAX_FILE_BYTES``, a symbolic link, a file that is not regular, JSON
nested too deep or not UTF-8 is skipped with the reason. Text loses ANSI escapes, control,
zero-width and bidi characters, then personal data is hidden again (the privacy gateway of
the repo, ``privacy-gateway/src``, with ``strict=True`` as ``/feedback`` uses it, plus home
folders; a small regex scrub of our own when the gateway cannot be imported). Fields
without free text (program, version, exception, module, file) are kept only when they look
like a name: anything else (``../``, spaces, an address, 9+ digits) becomes ``unknown``.

Reports are grouped by a signature: the type of crash (exception, signal, panic; for
feedback bug/idea/other), the module (top frame of our code, the panic file, else the
program), the version and whether the computer has 8 GB of memory or less. Feedback adds a
fingerprint of its (English, when there is one) text, so only near-identical texts merge.
Each group gets a frequency, versions, languages and a draft issue in Markdown: title,
steps, environment, counter. Tester words are quoted only from reports with
``may_publish: true`` and only inside a code fence, with links defanged; the e-mail
(``contact``) and the report numbers (``id``, ``crash_ids``) are never read into the output.

Nothing is published or sent: the drafts are for a person to read, rewrite and post by
hand (reports/docs/operations.md). This tool uses no network and starts no process.

Exit code: 0 done (skipped files are listed, not errors), 2 for a usage or file problem.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import stat
import sys
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from gettext import gettext as _
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GATEWAY_SRC = ROOT / "privacy-gateway" / "src"

MAX_FILE_BYTES = 256 * 1024  # four times the 64 KiB body limit of the report server
MAX_FILES = 10_000
MAX_DEPTH = 4  # folders below FOLDER
MAX_ITEMS_PER_FILE = 1000
MAX_TEXT = 1500  # as /feedback cuts each answer
MAX_QUOTES = 3  # tester texts quoted per draft
MAX_QUOTE_CHARS = 600
TITLE_WORDS = 10
TITLE_CHARS = 80
SIGNATURE_FRAMES = 8  # as the server signature
FINGERPRINT_WORDS = 12
# "8 GB" computers report 7.3-7.8 GiB (gloxi/check.py), the server rounds up to 8.
EIGHT_GB_LIMIT = 8.5
SUFFIXES = (".json", ".jsonl", ".txt")
UNKNOWN = "unknown"

RAM_8GB, RAM_MORE, RAM_UNKNOWN = "8gb-or-less", "more-than-8gb", "unknown"
RAM_LABEL = {RAM_8GB: "8 GB or less", RAM_MORE: "more than 8 GB", RAM_UNKNOWN: "unknown"}

ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b\[[0-?]*[ -/]*[@-~]|\x1b.?", re.DOTALL)
TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+~-]{0,63}$")
PLACE = re.compile(r"^[A-Za-z0-9_+~-][A-Za-z0-9._+~-]*(?:/[A-Za-z0-9_+~-][A-Za-z0-9._+~-]*)*$")
EXCEPTION = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,63}$")
FUNCTION = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:<>]{0,127}$")
OFFSET = re.compile(r"^0x[0-9a-fA-F]{1,16}$")
IMAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._+-]{0,63}$")
MANY_DIGITS = re.compile(r"\d{9,}")
LINE_NUMBERS = re.compile(r"(?::\d+)+$")
GLOXI_CRASH = re.compile(r"^Gloxi (\S+) crashed at [^\n]*\nError: ([^\n]*)")
GLOXI_FRAME = re.compile(r"^\s+(\S+):(\d+) in (\S+)\s*$", re.MULTILINE)
RAM_TEXT = re.compile(r"(\d{1,4}(?:[.,]\d{1,2})?)\s*(?:GiB|GB|ГБ)(?!\w)")
PLACEHOLDER = re.compile(r"\[([A-Z_]+?)_\d+\]")
HOME = re.compile(r"(?:/var)?/home/[^/\s]+|/Users/[^/\s]+|[A-Za-z]:\\Users\\[^\\\s]+")
LINK = re.compile(r"(?i)\b(https?|ftp|file|javascript|data|mailto|ssh|smb)(:/*)")
WWW = re.compile(r"(?i)\bwww\.")
TITLE_DROP = re.compile(r"[^\w .,'?!-]+")
# The languages of the wave and of ADR 0009.
LANGS = frozenset(
    ("uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt", "ca", "ca@valencia", "gl", "eu",
     "pt")
)  # fmt: skip

# Fallback scrub, used only when the privacy gateway cannot be imported.
FALLBACK = (
    (re.compile(r"[\w.+-]+\s*[@＠]\s*[\w-]+(?:\.[\w-]+)+"), "<email>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<ip>"),
    (re.compile(r"\b[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]{4}){2,7}(?:[ -]?[A-Z0-9]{1,4})?\b"), "<n>"),
    (re.compile(r"\+?\d[\d ()./-]{6,}\d"), "<n>"),
)


# --- cleaning -------------------------------------------------------------------------


def clean(text: object, *, one_line: bool = False, limit: int = MAX_TEXT) -> str:
    """Untrusted text as plain characters: no escapes, controls, zero-width or bidi marks."""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    text = ANSI.sub("", text[: limit * 4])
    text = unicodedata.normalize("NFKC", text)
    out = []
    for ch in text:
        if ch in "\n\u2028\u2029\r":
            out.append(" " if one_line else "\n")
        elif ch == "\t":
            out.append(" ")
        elif unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn"):
            continue
        else:
            out.append(ch)
    text = "".join(out)
    if one_line:
        text = " ".join(text.split())
    else:
        text = "\n".join(" ".join(line.split()) for line in text.split("\n")).strip()
        text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:limit]


def token(value: object, pattern: re.Pattern[str] = TOKEN, limit: int = 128) -> str:
    """A field without free text: kept only when it looks like a name, else ``unknown``."""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return UNKNOWN
    text = clean(str(value), one_line=True, limit=limit + 1)
    if not text or len(text) > limit or not pattern.match(text):
        return UNKNOWN
    if MANY_DIGITS.search(text) or "@" in text or ".." in text.split("/"):
        return UNKNOWN
    return text


def place(value: object) -> str:
    """A relative file of our code (``gloxi/chat.py``), never ``../`` or an absolute path."""
    text = token(value, PLACE)
    if text == UNKNOWN or any(part in ("", ".", "..") for part in text.split("/")):
        return UNKNOWN
    return text


def load_gateway() -> object | None:
    """``privacy_gateway`` of this repo (stdlib only, no side effects on import), or None."""
    added = False
    if GATEWAY_SRC.is_dir() and str(GATEWAY_SRC) not in sys.path:
        sys.path.insert(0, str(GATEWAY_SRC))
        added = True
    try:
        return importlib.import_module("privacy_gateway")
    except Exception:  # noqa: BLE001 - any import problem means: use the fallback
        return None
    finally:
        if added:
            sys.path.remove(str(GATEWAY_SRC))


class Scrubber:
    """Hides personal data again; one masker per report, so no value is shared."""

    def __init__(self, loader: Callable[[], object | None] | None = None) -> None:
        self.gateway = (loader or load_gateway)()
        self.name = "privacy_gateway" if self.gateway is not None else "fallback"

    def masker(self) -> Callable[[str], str]:
        if self.gateway is not None:
            masker = self.gateway.Masker(strict=True)  # type: ignore[attr-defined]
            return lambda text: masker.mask(HOME.sub("~", text))

        def fallback(text: str) -> str:
            text = HOME.sub("~", text)
            for pattern, mark in FALLBACK:
                text = pattern.sub(mark, text)
            return text

        return fallback


def defang(text: str) -> str:
    """Links stay readable but are not links: ``hxxps[://]host``."""

    def one(m: re.Match[str]) -> str:
        return m.group(1).lower().replace("http", "hxxp") + "[" + m.group(2) + "]"

    return WWW.sub("www[.]", LINK.sub(one, text))


def safe_title(text: str) -> str:
    """A title from tester words: letters, digits and plain punctuation only."""
    text = defang(PLACEHOLDER.sub(lambda m: m.group(1).lower(), text))
    text = re.sub(r"\S*\[:/*\]\S*|\bwww\[\.\]\S*", " link ", text)
    text = TITLE_DROP.sub(" ", text.replace("_", " "))
    words = text.split()
    short = " ".join(words[:TITLE_WORDS])
    if len(words) > TITLE_WORDS:
        short += " ..."
    short = short.lstrip(".,'?!- ")[:TITLE_CHARS].strip()
    return short or _("feedback without text")


def fence(text: str) -> str:
    """Text inside a code fence that it cannot close."""
    runs = [len(m.group(0)) for m in re.finditer(r"`+|~+", text)]
    mark = "~" * max(4, max(runs, default=0) + 1)
    return f"{mark}text\n{text}\n{mark}"


def md_cell(text: str) -> str:
    """Our own short values in Markdown: no formatting, mention, link or table break."""
    return re.sub(r"([\\|`*_\[\]<>#@!])", r"\\\1", text)


# --- reading ----------------------------------------------------------------------------


@dataclass
class Report:
    kind: str  # "crash" or "feedback"
    type: str  # KeyError, SIGSEGV, panic; bug, idea, other
    module: str
    program: str
    version: str
    ram: str
    locale: str = UNKNOWN
    arch: str = UNKNOWN
    image: str = UNKNOWN
    frames: tuple[str, ...] = ()
    text: str = ""
    may_publish: bool = False
    fingerprint: str = ""

    def key(self) -> tuple[str, ...]:
        base = (self.kind, self.type, self.module, self.version, self.ram)
        return base + ((self.fingerprint,) if self.kind == "feedback" else ())

    def family(self) -> tuple[str, ...]:
        """The key without the version: the same problem in other versions."""
        key = list(self.key())
        del key[3]
        return tuple(key)


@dataclass
class Skipped:
    name: str
    reason: str


def ram_class(value: object) -> str:
    if isinstance(value, bool):
        return RAM_UNKNOWN
    if isinstance(value, str):
        found = RAM_TEXT.search(clean(value, one_line=True, limit=4000))
        value = float(found.group(1).replace(",", ".")) if found else None
    if not isinstance(value, (int, float)) or not 0 < value <= 65536:
        return RAM_UNKNOWN
    return RAM_8GB if value <= EIGHT_GB_LIMIT else RAM_MORE


def locale_of(value: object) -> str:
    text = clean(value, one_line=True, limit=32)
    if not text:
        return UNKNOWN
    if text in LANGS:
        return text
    base = re.split(r"[_.-]", text, maxsplit=1)[0].lower()
    return base if base in LANGS else "other"


def where_of(frame: dict) -> str:
    if frame.get("file") is not None:
        return place(frame.get("file"))
    return token(frame.get("module"))


def frame_text(frame: object) -> str:
    if not isinstance(frame, dict):
        return UNKNOWN
    where = where_of(frame)
    function = token(frame.get("function"), FUNCTION) if frame.get("function") is not None else ""
    if function and function != UNKNOWN:
        return f"{where}!{function}"
    offset = token(frame.get("offset"), OFFSET)
    return f"{where}+{offset}" if offset != UNKNOWN else where


def fingerprint(text: str) -> str:
    words = re.sub(r"[\W\d_]+", " ", PLACEHOLDER.sub(" ", text).casefold()).split()
    return hashlib.sha256(" ".join(words[:FINGERPRINT_WORDS]).encode()).hexdigest()[:12]


def from_crash(data: dict) -> Report:
    program = data.get("program")
    name = token(program.get("name") if isinstance(program, dict) else program)
    version = token(program.get("version") if isinstance(program, dict) else data.get("version"))
    kind = token(data.get("kind"))
    if kind == "signal":
        what = token(data.get("signal"))
    elif kind == "panic":
        what = "panic"
    else:
        what = token(data.get("exception"), EXCEPTION)
    frames_in = data.get("frames") if isinstance(data.get("frames"), list) else []
    top = [f for f in frames_in[:SIGNATURE_FRAMES]]
    module = UNKNOWN
    if kind == "panic" and data.get("location") is not None:
        module = place(LINE_NUMBERS.sub("", clean(data.get("location"), one_line=True, limit=200)))
    for frame in top:
        if module != UNKNOWN:
            break
        if isinstance(frame, dict):
            module = where_of(frame)
    return Report(
        kind="crash",
        type=what,
        module=module if module != UNKNOWN else name,
        program=name,
        version=version,
        ram=ram_class(data.get("memory_gb")),
        locale=locale_of(data.get("locale")),
        arch=token(data.get("arch")),
        image=token(data.get("image"), IMAGE),
        frames=tuple(frame_text(f) for f in top),
    )


def from_feedback(data: dict, scrub: Callable[[str], str]) -> Report:
    text = scrub(clean(data.get("text"), limit=MAX_TEXT))
    english = scrub(clean(data.get("text_en"), limit=MAX_TEXT)) if data.get("text_en") else ""
    program = token(data.get("program"))
    kind = token(data.get("kind"))
    memory = data.get("system") if data.get("system") is not None else data.get("memory_gb")
    return Report(
        kind="feedback",
        type=kind if kind in ("bug", "idea", "other") else "other",
        module=program if program != UNKNOWN else token(data.get("channel")),
        program=program,
        version=token(data.get("version")),
        ram=ram_class(memory),
        locale=locale_of(data.get("locale")),
        text=english or text,
        may_publish=data.get("may_publish") is True,
        fingerprint=fingerprint(english or text),
    )


def from_object(data: object, scrub: Callable[[str], str]) -> Report | None:
    if not isinstance(data, dict):
        return None
    if "frames" in data or data.get("kind") in ("signal", "exception", "panic"):
        return from_crash(data)
    if "text" in data:
        return from_feedback(data, scrub)
    return None


def from_text(text: str, scrub: Callable[[str], str]) -> Report:
    text = text.replace("\r\n", "\n")
    crash = GLOXI_CRASH.match(text)
    if crash:
        found = [(place(m[1]), token(m[3], FUNCTION)) for m in GLOXI_FRAME.finditer(text)]
        frames = found[-SIGNATURE_FRAMES:][::-1]  # innermost first, as the protocol
        return Report(
            kind="crash",
            type=token(crash.group(2).strip(), EXCEPTION),
            module=frames[0][0] if frames else "gloxi",
            program="gloxi",
            version=token(crash.group(1)),
            ram=RAM_UNKNOWN,
            frames=tuple(f"{where}!{function}" for where, function in frames),
        )
    body = scrub(clean(text, limit=MAX_TEXT))
    return Report(
        kind="feedback",
        type="other",
        module=UNKNOWN,
        program=UNKNOWN,
        version=UNKNOWN,
        ram=ram_class(text[:4000]),
        text=body,
        fingerprint=fingerprint(body),
    )


def read_bytes(path: Path) -> bytes | str:
    """The file's bytes, or the reason it is skipped. Never follows a link."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return "cannot open (a link or no access)"
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            return "not a regular file"
        data = fh.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        return f"bigger than {MAX_FILE_BYTES} bytes"
    return data


def display(folder: Path, path: Path) -> str:
    """A file name for the summary: one line, no controls, home folders hidden."""
    try:
        name = str(path.relative_to(folder))
    except ValueError:
        name = path.name
    return clean(HOME.sub("~", name), one_line=True, limit=120)


def walk(folder: Path) -> Iterator[Path | Skipped]:
    """Files with a known suffix, sorted, at most ``MAX_DEPTH`` folders deep, no links."""
    count = 0
    base = len(folder.parts)
    for current, dirs, files in os.walk(folder, followlinks=False):
        here = Path(current)
        if len(here.parts) - base >= MAX_DEPTH:
            dirs[:] = []
        dirs[:] = sorted(d for d in dirs if not (here / d).is_symlink())
        for name in sorted(files):
            if not name.endswith(SUFFIXES):
                continue
            count += 1
            if count > MAX_FILES:
                yield Skipped(display(folder, here / name), f"more than {MAX_FILES} files")
                return
            yield here / name


MAX_JSON_DEPTH = 64  # reports are shallow; the reader's own recursion limit differs per Python


def too_deep(text: str) -> bool:
    """True when brackets nest deeper than MAX_JSON_DEPTH (strings are skipped)."""
    depth = 0
    in_string = escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_JSON_DEPTH:
                return True
        elif ch in "]}":
            depth -= 1
    return False


def parse(suffix: str, text: str, scrubber: Scrubber) -> tuple[list[Report], str]:
    if suffix == ".txt":
        return [from_text(text, scrubber.masker())], ""
    if too_deep(text):
        return [], "not valid JSON (or nested too deep)"
    try:
        if suffix == ".jsonl":
            items = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            data = json.loads(text)
            items = data if isinstance(data, list) else [data]
            if isinstance(data, dict):
                for key in ("reports", "crashes", "feedback", "items"):
                    if isinstance(data.get(key), list):
                        items = data[key]
                        break
    except (ValueError, RecursionError):
        return [], "not valid JSON (or nested too deep)"
    reason = ""
    if len(items) > MAX_ITEMS_PER_FILE:
        items, reason = items[:MAX_ITEMS_PER_FILE], f"only the first {MAX_ITEMS_PER_FILE} reports"
    found = [r for r in (from_object(item, scrubber.masker()) for item in items) if r]
    if not found and not reason:
        reason = "no crash report or feedback in it"
    return found, reason


def load(folder: Path, scrubber: Scrubber) -> tuple[list[Report], list[Skipped], int]:
    reports: list[Report] = []
    skipped: list[Skipped] = []
    files = 0
    for item in walk(folder):
        if isinstance(item, Skipped):
            skipped.append(item)
            continue
        files += 1
        name = display(folder, item)
        raw = read_bytes(item)
        if isinstance(raw, str):
            skipped.append(Skipped(name, raw))
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            skipped.append(Skipped(name, "not UTF-8"))
            continue
        found, reason = parse(item.suffix, text, scrubber)
        reports += found
        if reason:
            skipped.append(Skipped(name, reason))
    return reports, skipped, files


# --- grouping and drafts ------------------------------------------------------------------


@dataclass
class Group:
    signature: str
    reports: list[Report] = field(default_factory=list)
    other_versions: Counter[str] = field(default_factory=Counter)

    @property
    def first(self) -> Report:
        return self.reports[0]

    def count(self, attr: str) -> Counter[str]:
        return Counter(getattr(r, attr) for r in self.reports)

    def quotes(self) -> list[str]:
        seen: list[str] = []
        for r in self.reports:
            if r.may_publish and r.text and r.text not in seen:
                seen.append(r.text)
        return seen[:MAX_QUOTES]

    def title(self) -> str:
        r = self.first
        ram = RAM_LABEL[r.ram]
        if r.kind == "crash":
            name = "Gloxi" if r.program == "gloxi" else r.program
            return f"[crash] {r.type} in {r.module} ({name} {r.version}, {ram})"
        quotes = self.quotes()
        what = safe_title(quotes[0]) if quotes else _("text not public")
        return f"[{r.type}] {what} ({r.module} {r.version}, {ram})"

    def as_dict(self) -> dict[str, object]:
        r = self.first
        return {
            "signature": self.signature,
            "kind": r.kind,
            "type": r.type,
            "module": r.module,
            "program": r.program,
            "version": r.version,
            "ram": r.ram,
            "count": len(self.reports),
            "versions": dict(sorted(self.count("version").items())),
            "other_versions": dict(sorted(self.other_versions.items())),
            "locales": dict(sorted(self.count("locale").items())),
            "arch": dict(sorted(self.count("arch").items())),
            "may_publish": sum(1 for x in self.reports if x.may_publish),
            "title": self.title(),
        }


def signature(key: tuple[str, ...]) -> str:
    # \x1f cannot be in a cleaned field, so two keys never join into the same text.
    return hashlib.sha256("\x1f".join(key).encode()).hexdigest()[:16]


def group(reports: list[Report]) -> list[Group]:
    groups: dict[tuple[str, ...], Group] = {}
    for r in reports:
        key = r.key()
        groups.setdefault(key, Group(signature(key))).reports.append(r)
    families: dict[tuple[str, ...], Counter[str]] = {}
    for r in reports:
        families.setdefault(r.family(), Counter())[r.version] += 1
    for g in groups.values():
        seen = families[g.first.family()]
        g.other_versions = Counter({v: n for v, n in seen.items() if v != g.first.version})
    return sorted(groups.values(), key=lambda g: (-len(g.reports), g.signature))


def counted(counter: Counter[str]) -> str:
    items = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    return ", ".join(f"{k} ({n})" for k, n in items)


def draft(g: Group) -> str:
    """One draft issue in Markdown. Tester words only inside a fence."""
    r = g.first
    n = len(g.reports)
    lines = [
        "<!-- " + _("Draft only: nothing was published. Read, rewrite and post by hand.") + " -->",
        f"## {md_cell(g.title())}",
        "",
        f"- {_('Signature')}: {g.signature}",
        f"- {_('Reports')}: {n}",
        f"- {_('Versions')}: {md_cell(counted(g.count('version')))}",
    ]
    if g.other_versions:
        lines.append(f"- {_('Also seen in other versions')}: {md_cell(counted(g.other_versions))}")
    lines += ["", f"### {_('Steps to reproduce')}", ""]
    if r.kind == "crash":
        lines.append(_("Unknown: crash reports carry no steps (ADR 0018). Top frames:"))
        lines += ["", fence("\n".join(r.frames) or UNKNOWN)]
    else:
        quotes = g.quotes()
        if quotes:
            lines.append(_("What testers wrote (personal data hidden, quoted as data):"))
            for quote in quotes:
                lines += ["", fence(defang(quote[:MAX_QUOTE_CHARS]))]
        hidden = n - sum(1 for x in g.reports if x.may_publish)
        if hidden:
            text = _("{n} report(s) without permission to publish: their text is not quoted.")
            lines += ["", text.format(n=hidden)]
        lines += ["", _("To be written by the reviewer from the reports.")]
    lines += [
        "",
        f"### {_('Environment')}",
        "",
        f"- {_('Program')}: {md_cell(r.program)}",
        f"- {_('Memory')}: {RAM_LABEL[r.ram]}",
        f"- {_('Architecture')}: {md_cell(counted(g.count('arch')))}",
        f"- {_('Image')}: {md_cell(counted(g.count('image')))}",
        f"- {_('Languages')}: {md_cell(counted(g.count('locale')))}",
        "",
        f"### {_('Counter')}",
        "",
        _("{n} report(s) with this signature.").format(n=n),
        "",
    ]
    return "\n".join(lines)


@dataclass
class Triage:
    files: int
    reports: list[Report]
    skipped: list[Skipped]
    groups: list[Group]
    scrub: str

    def drafts(self, min_count: int = 1) -> list[Group]:
        return [g for g in self.groups if len(g.reports) >= min_count]

    def as_dict(self, min_count: int = 1) -> dict[str, object]:
        return {
            "files": self.files,
            "reports": len(self.reports),
            "scrub": self.scrub,
            "skipped": [{"file": s.name, "reason": s.reason} for s in self.skipped],
            "groups": [g.as_dict() for g in self.drafts(min_count)],
        }

    def summary(self, min_count: int = 1) -> str:
        counts = _("{files} file(s), {reports} report(s), {groups} group(s), {skipped} skipped.")
        heads = [_("Signature"), _("Kind"), _("Type"), _("Module"), _("Version"), _("Memory")]
        lines = [
            "# " + _("Tester feedback triage"),
            "",
            counts.format(
                files=self.files,
                reports=len(self.reports),
                groups=len(self.groups),
                skipped=len(self.skipped),
            ),
            _("Personal data hidden again with: {scrub}.").format(scrub=self.scrub),
            _("Nothing was published: the drafts below are for a person to review."),
            "",
            "| # | " + " | ".join(heads) + " | " + _("Reports") + " |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for i, g in enumerate(self.groups, 1):
            r = g.first
            cells = [g.signature, r.kind, r.type, r.module, r.version, RAM_LABEL[r.ram]]
            lines.append(f"| {i} | {' | '.join(md_cell(c) for c in cells)} | {len(g.reports)} |")
        if self.skipped:
            lines += ["", "## " + _("Skipped files"), ""]
            lines += [f"- {md_cell(s.name)}: {s.reason}" for s in self.skipped]
        drafts = self.drafts(min_count)
        if drafts:
            lines += ["", "# " + _("Draft issues"), ""]
            for g in drafts:
                lines += [draft(g), "---", ""]
        return "\n".join(lines).rstrip() + "\n"


def triage(folder: Path, scrubber: Scrubber | None = None) -> Triage:
    scrubber = scrubber or Scrubber()
    reports, skipped, files = load(folder, scrubber)
    return Triage(files, reports, skipped, group(reports), scrubber.name)


# --- command line ---------------------------------------------------------------------------

USAGE = "usage: python3 tools/feedback_triage.py FOLDER [--json] [--output DIR] [--min-count N]"


def write_new(path: Path, text: str) -> None:
    """Write a file of ours; never through a link that is already there."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC
    with os.fdopen(os.open(path, flags, 0o600), "w", encoding="utf-8") as fh:
        fh.write(text)


def parse_args(argv: list[str]) -> dict[str, object] | str:
    args: dict[str, object] = {"json": False, "output": None, "min_count": 1, "folder": None}
    it = iter(argv)
    for arg in it:
        if arg == "--json":
            args["json"] = True
        elif arg in ("--output", "--min-count"):
            value = next(it, None)
            if value is None:
                return f"{arg} needs a value"
            if arg == "--output":
                args["output"] = value
            elif value.isdigit() and int(value) >= 1:
                args["min_count"] = int(value)
            else:
                return "--min-count needs a whole number from 1"
        elif arg.startswith("-"):
            return f"unknown argument: {clean(arg, one_line=True, limit=60)}"
        elif args["folder"] is None:
            args["folder"] = arg
        else:
            return "only one FOLDER"
    if args["folder"] is None:
        return "FOLDER is missing"
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if isinstance(args, str):
        print(f"{args}\n{USAGE}", file=sys.stderr)
        return 2
    folder = Path(str(args["folder"]))
    if folder.is_symlink() or not folder.is_dir():
        print(f"not a folder: {clean(str(folder), one_line=True, limit=200)}", file=sys.stderr)
        return 2
    result = triage(folder)
    min_count = int(str(args["min_count"]))
    as_json = json.dumps(result.as_dict(min_count), ensure_ascii=False, indent=2) + "\n"
    summary = result.summary(min_count)
    if args["output"]:
        out = Path(str(args["output"]))
        try:
            if out.is_symlink():
                raise OSError(0, "the output folder is a link")
            out.mkdir(parents=True, exist_ok=True, mode=0o700)
            write_new(out / "summary.md", summary)
            write_new(out / "triage.json", as_json)
            for g in result.drafts(min_count):
                write_new(out / f"draft-{g.signature}.md", draft(g))
        except OSError as exc:
            print(f"cannot write the output: {exc.strerror or exc}", file=sys.stderr)
            return 2
    sys.stdout.write(as_json if args["json"] else summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
