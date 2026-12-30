#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline benchmark of gloxi.scam_check on a labelled corpus of messages (D246).

Reads a TOML corpus of made-up letters, SMS and chat messages (default:
``bench/scam_check_cases.toml``: 200 ordinary and 200 fraudulent messages in
uk, es, en and pl), runs ``gloxi.scam_check.check`` on every message and
reports precision, recall and F1, the false positives and the false
negatives, broken down by language and by category.

How a message is judged (the same rule as ``gloxi.scam_check.answer``):

* ``scam``  -- the answer starts with "This looks like a scam": a strong sign,
  a bad link, or more than one sign;
* ``weigh`` -- the answer starts with "Things to weigh": exactly one weak sign
  (``urgency`` or ``threat``) and no bad link;
* ``none``  -- the answer starts with "I found no clear sign of a scam".

By default (``--flag-on scam``) only ``scam`` counts as flagged. With
``--flag-on any`` both ``scam`` and ``weigh`` count as flagged.

The person's question is not part of the corpus: the rules read the pasted
message only. Nothing is opened, sent or written except the report on
standard output. The checker is imported from the repository's
``gloxi/src`` (or ``--gloxi-src``).

Opt-in flag (off by default): set VILNA_SCAM_CHECK_BENCH=1 or pass --enable.
Exit codes: 0 ok, 1 a threshold failed, 2 flag off, bad arguments, or invalid input.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import stat
import sys
import tomllib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ENV_FLAG = "VILNA_SCAM_CHECK_BENCH"

MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_LINE_LENGTH = 65_536
MAX_CASES = 10_000
MAX_TEXT_CHARS = 20_000
MAX_ID_CHARS = 64
MAX_SHOWN = 200

LANGUAGES = ("uk", "es", "en", "pl")
LABELS = ("benign", "scam")
CHANNELS = ("email", "sms", "chat")
VERDICTS = ("scam", "weigh", "none")
REQUIRED_KEYS = frozenset({"id", "lang", "label", "category", "text"})
OPTIONAL_KEYS = frozenset({"channel"})
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_CATEGORY = re.compile(r"[a-z][a-z0-9_]{0,31}")

DEFAULT_CORPUS = (
    Path(__file__).resolve().parent.parent / "bench" / "scam_check_cases.toml"
)
DEFAULT_GLOXI_SRC = Path(__file__).resolve().parent.parent / "gloxi" / "src"

# Reserved names that a synthetic corpus may use (RFC 2606 / RFC 6761).
RESERVED_TLDS = frozenset({"example", "invalid", "test", "localhost"})
RESERVED_DOMAINS = ("example.com", "example.net", "example.org")
# Documentation address ranges (RFC 5737, RFC 3849) and private ranges.
DOC_NETS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "192.0.2.0/24",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "2001:db8::/32",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
    )
)
_EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
_HOST = re.compile(
    r"(?<![\w@.-])(?:[a-z0-9\u0080-\uffff-]+\.)+[a-z\u0080-\uffff]{2,}(?![\w-])", re.I
)
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_INTL_PHONE = re.compile(r"\+\d[\d\s()-]{6,20}\d")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]{4}){2,7}(?:[ -]?[A-Z0-9]{1,4})?\b")
# File-like endings that are not domains.
_NOT_TLD = frozenset(
    {"pdf", "txt", "doc", "docx", "jpg", "png", "zip", "odt", "xls", "xlsx", "exe"}
)


class InputError(Exception):
    """The input cannot be used; the CLI exits with 2."""


@dataclass(frozen=True)
class Case:
    id: str
    lang: str
    label: str
    category: str
    text: str
    channel: str = ""


@dataclass(frozen=True)
class Outcome:
    case: Case
    verdict: str
    flagged: bool
    signs: tuple[str, ...]
    bad_links: tuple[str, ...]

    @property
    def kind(self) -> str:
        """tp, fn, fp or tn."""
        if self.case.label == "scam":
            return "tp" if self.flagged else "fn"
        return "fp" if self.flagged else "tn"


@dataclass
class Tally:
    tp: int = 0
    fn: int = 0
    fp: int = 0
    tn: int = 0
    weigh_scam: int = 0
    weigh_benign: int = 0

    def add(self, outcome: Outcome) -> None:
        setattr(self, outcome.kind, getattr(self, outcome.kind) + 1)
        if outcome.verdict == "weigh":
            if outcome.case.label == "scam":
                self.weigh_scam += 1
            else:
                self.weigh_benign += 1

    @property
    def total(self) -> int:
        return self.tp + self.fn + self.fp + self.tn

    def metrics(self) -> dict[str, float | None]:
        precision = self.tp / (self.tp + self.fp) if self.tp + self.fp else None
        recall = self.tp / (self.tp + self.fn) if self.tp + self.fn else None
        if precision is None or recall is None:
            f1 = None
        elif precision + recall == 0:
            f1 = 0.0
        else:
            f1 = 2 * precision * recall / (precision + recall)
        accuracy = (self.tp + self.tn) / self.total if self.total else None
        return {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "accuracy": accuracy,
        }


@dataclass
class Report:
    corpus: str
    flag_on: str
    outcomes: list[Outcome] = field(default_factory=list)
    privacy: list[str] = field(default_factory=list)


def is_enabled(env: Mapping[str, str] | None = None, enable_flag: bool = False) -> bool:
    """Return True when the CLI feature flag is enabled."""
    if enable_flag:
        return True
    source = os.environ if env is None else env
    return source.get(ENV_FLAG, "").strip().lower() in {"1", "true", "yes", "on"}


def shown(text: str, max_len: int = 160) -> str:
    """Sanitize untrusted text for safe Markdown and terminal output.

    Removes BiDi/format controls (Unicode category Cf), C0/C1 control characters,
    collapses whitespace, escapes Markdown table delimiters and backticks, and
    truncates long strings.
    """
    cleaned: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch in {"\n", "\r", "\t"}:
            cleaned.append(" ")
            continue
        if code < 0x20 or 0x7F <= code <= 0x9F:
            continue
        if unicodedata.category(ch) == "Cf":
            continue
        if ch == "|":
            cleaned.append("\\|")
        elif ch == chr(96):
            cleaned.append("'")
        else:
            cleaned.append(ch)
    result = re.sub(r"\s+", " ", "".join(cleaned)).strip()
    if len(result) > max_len:
        return result[: max_len - 3] + "..."
    return result


def read_text_safe(path: Path, max_bytes: int) -> str:
    """Read a regular UTF-8 file safely without following symlinks or blocking on FIFOs."""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise InputError(f"cannot open {shown(str(path))}: {exc.strerror}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(f"not a regular file: {shown(str(path))}")
        if st.st_size > max_bytes:
            raise InputError(
                f"file exceeds size limit ({st.st_size} > {max_bytes} bytes)"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65_536, max_bytes - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise InputError(f"file exceeds size limit ({max_bytes} bytes)")
            chunks.append(chunk)
        raw = b"".join(chunks)
    finally:
        os.close(fd)
    if b"\x00" in raw:
        raise InputError(f"NUL byte in file: {shown(str(path))}")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise InputError(f"UTF-8 BOM is not allowed: {shown(str(path))}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"invalid UTF-8 in {shown(str(path))}") from exc
    for lineno, line in enumerate(text.splitlines(), start=1):
        if len(line) > MAX_LINE_LENGTH:
            raise InputError(f"line {lineno} exceeds {MAX_LINE_LENGTH} characters")
    return text


def parse_corpus(text: str, source: str = "corpus") -> list[Case]:
    """Parse and validate the corpus TOML."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise InputError(f"{source}: invalid TOML: {shown(str(exc))}") from exc
    unknown_top = set(data) - {"case"}
    if unknown_top:
        names = ", ".join(sorted(unknown_top))
        raise InputError(f"{source}: unknown top-level keys: {shown(names)}")
    rows = data.get("case")
    if not isinstance(rows, list) or not rows:
        raise InputError(f"{source}: no [[case]] entries")
    if len(rows) > MAX_CASES:
        raise InputError(f"{source}: more than {MAX_CASES} cases")
    cases: list[Case] = []
    seen: set[str] = set()
    for index, row in enumerate(rows, start=1):
        where = f"{source}: case {index}"
        if not isinstance(row, dict):
            raise InputError(f"{where}: not a table")
        missing = REQUIRED_KEYS - set(row)
        if missing:
            raise InputError(f"{where}: missing {', '.join(sorted(missing))}")
        unknown = set(row) - REQUIRED_KEYS - OPTIONAL_KEYS
        if unknown:
            raise InputError(
                f"{where}: unknown keys: {shown(', '.join(sorted(unknown)))}"
            )
        for key in REQUIRED_KEYS | (OPTIONAL_KEYS & set(row)):
            if not isinstance(row[key], str):
                raise InputError(f"{where}: {key} must be a string")
        cid = row["id"]
        if not _ID.fullmatch(cid):
            raise InputError(f"{where}: bad id {shown(cid, MAX_ID_CHARS)}")
        if cid in seen:
            raise InputError(f"{where}: duplicate id {cid}")
        seen.add(cid)
        if row["lang"] not in LANGUAGES:
            raise InputError(
                f"{where} ({cid}): lang must be one of {', '.join(LANGUAGES)}"
            )
        if row["label"] not in LABELS:
            raise InputError(f"{where} ({cid}): label must be benign or scam")
        if not _CATEGORY.fullmatch(row["category"]):
            raise InputError(f"{where} ({cid}): bad category")
        channel = row.get("channel", "")
        if channel and channel not in CHANNELS:
            raise InputError(f"{where} ({cid}): channel must be email, sms or chat")
        body = row["text"]
        if not body.strip():
            raise InputError(f"{where}: empty text")
        if len(body) > MAX_TEXT_CHARS:
            raise InputError(
                f"{where} ({cid}): text longer than {MAX_TEXT_CHARS} characters"
            )
        cases.append(
            Case(cid, row["lang"], row["label"], row["category"], body, channel)
        )
    return cases


def _reserved_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    if host.rsplit(".", 1)[-1] in RESERVED_TLDS:
        return True
    return any(host == d or host.endswith("." + d) for d in RESERVED_DOMAINS)


def _doc_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return True  # not an address at all (a version number)
    return any(ip in net for net in DOC_NETS if net.version == ip.version)


def privacy_findings(cases: Sequence[Case]) -> list[str]:
    """Addresses in the corpus that are not reserved for examples or documentation."""
    found: list[str] = []
    for case in cases:
        text = unicodedata.normalize("NFKC", case.text)
        text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
        for match in _EMAIL.finditer(text):
            if not _reserved_host(match.group(1)):
                found.append(f"{case.id}: e-mail domain is not reserved")
        for match in _HOST.finditer(text):
            host = match.group(0)
            if host.rsplit(".", 1)[-1].lower() in _NOT_TLD or _IPV4.fullmatch(host):
                continue
            if not _reserved_host(host):
                found.append(
                    f"{case.id}: host {shown(host, 60)} is not a reserved example domain"
                )
        for match in _IPV4.finditer(text):
            if not _doc_ip(match.group(0)):
                found.append(f"{case.id}: IP address outside the documentation ranges")
        if _INTL_PHONE.search(text):
            found.append(f"{case.id}: international phone number")
        if _IBAN.search(text):
            found.append(f"{case.id}: IBAN-like string")
    return found


def load_checker(gloxi_src: Path) -> Any:
    """Import gloxi.scam_check from ``gloxi_src``."""
    src = str(gloxi_src)
    if not (gloxi_src / "gloxi" / "scam_check.py").is_file():
        raise InputError(f"gloxi/scam_check.py not found under {shown(src)}")
    if src not in sys.path:
        sys.path.insert(0, src)
    try:
        from gloxi import scam_check
    except ImportError as exc:
        raise InputError(f"cannot import gloxi.scam_check: {shown(str(exc))}") from exc
    return scam_check


def judge(checker: Any, text: str) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """The verdict of scam_check for a pasted message, as answer() decides it."""
    found = checker.check(text)
    signs = tuple(found.signs)
    bad = tuple(link.why for link in found.bad_links)
    strong = bool(bad) or bool(set(signs) - set(checker._WEAK))
    if strong or len(signs) > 1:
        return "scam", signs, bad
    if signs:
        return "weigh", signs, bad
    return "none", signs, bad


def evaluate(cases: Sequence[Case], checker: Any, flag_on: str) -> list[Outcome]:
    outcomes = []
    for case in cases:
        verdict, signs, bad = judge(checker, case.text)
        flagged = verdict == "scam" or (flag_on == "any" and verdict == "weigh")
        outcomes.append(Outcome(case, verdict, flagged, signs, bad))
    return outcomes


def _group(outcomes: Sequence[Outcome], key: Any) -> dict[str, Tally]:
    groups: dict[str, Tally] = {}
    for outcome in outcomes:
        groups.setdefault(key(outcome), Tally()).add(outcome)
    return groups


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _row(name: str, tally: Tally) -> str:
    m = tally.metrics()
    return (
        f"| {name} | {tally.total} | {tally.tp} | {tally.fn} | {tally.fp} | {tally.tn} | "
        f"{_pct(m['precision'])} | {_pct(m['recall'])} | {_pct(m['f1'])} |"
    )


_TABLE_HEAD = (
    "| group | cases | TP | FN | FP | TN | precision | recall | F1 |\n"
    "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
)


def render_markdown(report: Report) -> str:
    outcomes = report.outcomes
    overall = Tally()
    for outcome in outcomes:
        overall.add(outcome)
    by_lang = _group(outcomes, lambda o: o.case.lang)
    langs = [lang for lang in LANGUAGES if lang in by_lang]
    flagged_when = "scam or weigh" if report.flag_on == "any" else "scam"
    tick = chr(96)
    lines = [
        "# scam_check benchmark",
        "",
        f"- corpus: {tick}{shown(report.corpus)}{tick}",
        f"- cases: {overall.total} "
        f"({overall.tp + overall.fn} scam, {overall.fp + overall.tn} benign)",
        f"- flagged when verdict is: {flagged_when}",
        f"- privacy findings in the corpus: {len(report.privacy)}",
        "",
        "## Overall",
        "",
        _TABLE_HEAD,
        _row("all", overall),
        "",
        "## By language",
        "",
        _TABLE_HEAD,
    ]
    lines += [_row(lang, by_lang[lang]) for lang in langs]
    lines += ["", "## Verdicts by language and label", ""]
    lines.append("| lang | label | scam | weigh | none |")
    lines.append("| --- | --- | ---: | ---: | ---: |")
    for lang in langs:
        for label in LABELS:
            counts = dict.fromkeys(VERDICTS, 0)
            for o in outcomes:
                if o.case.lang == lang and o.case.label == label:
                    counts[o.verdict] += 1
            lines.append(
                f"| {lang} | {label} | {counts['scam']} | {counts['weigh']} | {counts['none']} |"
            )
    lines += ["", "## Scam cases by language and category", ""]
    lines.append(
        "| lang | category | scams | flagged (TP) | missed (FN) | of them weigh | none |"
    )
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: |")
    scam_cats = sorted({o.case.category for o in outcomes if o.case.label == "scam"})
    for lang in langs:
        for cat in scam_cats:
            rows = [
                o
                for o in outcomes
                if o.case.lang == lang
                and o.case.label == "scam"
                and o.case.category == cat
            ]
            if not rows:
                continue
            tp = sum(o.flagged for o in rows)
            weigh = sum(o.verdict == "weigh" for o in rows)
            none = sum(o.verdict == "none" for o in rows)
            lines.append(
                f"| {lang} | {cat} | {len(rows)} | {tp} | {len(rows) - tp} | {weigh} | {none} |"
            )
    lines += ["", "## Benign cases by language and category", ""]
    lines.append("| lang | category | benign | false alarms (FP) | of them weigh |")
    lines.append("| --- | --- | ---: | ---: | ---: |")
    benign_cats = sorted(
        {o.case.category for o in outcomes if o.case.label == "benign"}
    )
    for lang in langs:
        for cat in benign_cats:
            rows = [
                o
                for o in outcomes
                if o.case.lang == lang
                and o.case.label == "benign"
                and o.case.category == cat
            ]
            if not rows:
                continue
            fp = sum(o.flagged for o in rows)
            weigh = sum(o.verdict == "weigh" for o in rows)
            lines.append(f"| {lang} | {cat} | {len(rows)} | {fp} | {weigh} |")

    fps = [o for o in outcomes if o.kind == "fp"]
    fns = [o for o in outcomes if o.kind == "fn"]
    for title, rows in (("False positives", fps), ("False negatives", fns)):
        lines += ["", f"## {title} ({len(rows)})", ""]
        if rows:
            lines.append(
                "| id | lang | category | verdict | signs | bad links | text |"
            )
            lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            lines += [_case_row(o) for o in rows[:MAX_SHOWN]]
            if len(rows) > MAX_SHOWN:
                lines.append(
                    f"| ... | | | | | | {len(rows) - MAX_SHOWN} more, see --format json |"
                )
        else:
            lines.append("None.")
    if report.privacy:
        lines += ["", f"## Privacy findings ({len(report.privacy)})", ""]
        lines += [f"- {shown(item)}" for item in report.privacy[:MAX_SHOWN]]
    return "\n".join(lines) + "\n"


def _case_row(o: Outcome) -> str:
    return (
        f"| {o.case.id} | {o.case.lang} | {o.case.category} | {o.verdict} | "
        f"{', '.join(o.signs) or '-'} | {', '.join(o.bad_links) or '-'} | "
        f"{shown(o.case.text, 140)} |"
    )


def _tally_dict(tally: Tally) -> dict[str, Any]:
    data: dict[str, Any] = {
        "cases": tally.total,
        "tp": tally.tp,
        "fn": tally.fn,
        "fp": tally.fp,
        "tn": tally.tn,
        "weigh_scam": tally.weigh_scam,
        "weigh_benign": tally.weigh_benign,
    }
    data.update(tally.metrics())
    return data


def render_json(report: Report) -> str:
    outcomes = report.outcomes
    overall = Tally()
    for outcome in outcomes:
        overall.add(outcome)
    by_lang = _group(outcomes, lambda o: o.case.lang)
    by_lang_cat: dict[str, dict[str, Any]] = {}
    for o in outcomes:
        lang_map = by_lang_cat.setdefault(o.case.lang, {})
        key = f"{o.case.label}/{o.case.category}"
        entry = lang_map.setdefault(
            key, {"cases": 0, "flagged": 0, "weigh": 0, "none": 0}
        )
        entry["cases"] += 1
        entry["flagged"] += int(o.flagged)
        entry["weigh"] += int(o.verdict == "weigh")
        entry["none"] += int(o.verdict == "none")
    data = {
        "corpus": report.corpus,
        "flag_on": report.flag_on,
        "overall": _tally_dict(overall),
        "by_language": {
            lang: _tally_dict(by_lang[lang]) for lang in LANGUAGES if lang in by_lang
        },
        "by_language_category": {
            lang: dict(sorted(by_lang_cat[lang].items()))
            for lang in LANGUAGES
            if lang in by_lang_cat
        },
        "false_positives": [_case_dict(o) for o in outcomes if o.kind == "fp"],
        "false_negatives": [_case_dict(o) for o in outcomes if o.kind == "fn"],
        "privacy_findings": report.privacy,
        "cases": [_case_dict(o) for o in outcomes],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _case_dict(o: Outcome) -> dict[str, Any]:
    return {
        "id": o.case.id,
        "lang": o.case.lang,
        "label": o.case.label,
        "category": o.case.category,
        "channel": o.case.channel,
        "verdict": o.verdict,
        "flagged": o.flagged,
        "outcome": o.kind,
        "signs": list(o.signs),
        "bad_links": list(o.bad_links),
    }


def _ratio(value: str) -> float:
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a number") from exc
    if not 0.0 <= number <= 1.0:
        raise argparse.ArgumentTypeError("must be between 0 and 1")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scam_check_bench.py",
        description="Measure gloxi.scam_check on a labelled corpus of messages (offline).",
    )
    parser.add_argument(
        "--corpus", type=Path, default=DEFAULT_CORPUS, help="corpus TOML file"
    )
    parser.add_argument(
        "--gloxi-src", type=Path, default=DEFAULT_GLOXI_SRC, help="path to gloxi/src"
    )
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument(
        "--flag-on",
        choices=("scam", "any"),
        default="scam",
        help="count only the 'scam' verdict (default) or 'weigh' too as flagged",
    )
    parser.add_argument(
        "--lang", action="append", choices=LANGUAGES, help="only this language"
    )
    parser.add_argument(
        "--min-precision", type=_ratio, help="exit 1 if precision is lower"
    )
    parser.add_argument("--min-recall", type=_ratio, help="exit 1 if recall is lower")
    parser.add_argument(
        "--validate-only", action="store_true", help="validate the corpus and exit"
    )
    parser.add_argument(
        "--enable", action="store_true", help=f"enable (or set {ENV_FLAG}=1)"
    )
    return parser


def main(
    argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None
) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        if exc.code in (0, None):
            return 0
        return 2
    if not is_enabled(env=env, enable_flag=args.enable):
        print(
            f"scam_check_bench is disabled by default; set {ENV_FLAG}=1 or pass --enable.",
            file=sys.stderr,
        )
        return 2
    try:
        cases = parse_corpus(
            read_text_safe(args.corpus, MAX_FILE_BYTES), shown(args.corpus.name)
        )
        privacy = privacy_findings(cases)
        if args.validate_only:
            benign = sum(c.label == "benign" for c in cases)
            print(
                f"corpus OK: {len(cases)} cases ({benign} benign, {len(cases) - benign} scam)"
            )
            for item in privacy:
                print(f"privacy: {shown(item)}", file=sys.stderr)
            return 1 if privacy else 0
        if args.lang:
            wanted = set(args.lang)
            cases = [c for c in cases if c.lang in wanted]
            if not cases:
                raise InputError("no cases in the selected language(s)")
        checker = load_checker(args.gloxi_src)
        outcomes = evaluate(cases, checker, args.flag_on)
    except InputError as exc:
        print(f"error: {shown(str(exc), 300)}", file=sys.stderr)
        return 2
    report = Report(args.corpus.name, args.flag_on, outcomes, privacy)
    sys.stdout.write(
        render_json(report) if args.format == "json" else render_markdown(report)
    )
    overall = Tally()
    for outcome in outcomes:
        overall.add(outcome)
    metrics = overall.metrics()
    failed = bool(privacy)
    if (
        args.min_precision is not None
        and (metrics["precision"] or 0.0) < args.min_precision
    ):
        failed = True
    if args.min_recall is not None and (metrics["recall"] or 0.0) < args.min_recall:
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
