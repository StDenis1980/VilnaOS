#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tell from recorded zypper output whether every update package was downloaded (D371, #1098).

Reads the saved combined stdout and stderr of
"LC_ALL=C zypper --non-interactive dup --dry-run --download-only".
Zypper may exit with 0 even when one package was not downloaded, so the
verdict comes from the planned packages, the completed retrievals and the
errors in the output. An exit code, when given, can only make it worse.

Optionally, --after is a later recorded "zypper --xmlout dup --dry-run".
Its install-summary download-size must be 0. The existing
obs/packages/vilna-branding/vilna-update-size reads the same element to show
the size before an update.

Only English zypper output is understood; any other language is not confirmed.
Read-only and offline: never runs zypper or any other command.

Switched off by default unless VILNA_ZYPPER_DOWNLOAD_REPORT=1 or --enable.
Exit codes: 0 everything was downloaded or there was nothing to download;
1 not everything was downloaded or the output does not prove it;
2 switched off, wrong call, or unreadable, invalid or oversized input.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import oom_report as reader  # noqa: E402  (shared safe input reader)

ENABLE_ENV = "VILNA_ZYPPER_DOWNLOAD_REPORT"
MAX_LINES = reader.MAX_LINES
MAX_LINE_CHARS = reader.MAX_LINE_CHARS
MAX_SHOWN = 50

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
NAME = r"[A-Za-z0-9_][A-Za-z0-9_.+~-]*"
NAME_RE = re.compile(NAME)
SECTION = re.compile(
    r"The following (?:(?P<n>\d+) )?(?:NEW )?"
    r"(?P<kind>package|packages|pattern|patterns|product|products|patch|patches) "
    r"(?:is|are) going to be (?P<action>.+):"
)
SUMMARY_PART = re.compile(
    r"(?P<n>\d+)(?P<pre> new)?(?: (?P<kind>packages?|patterns?|products?|patch(?:es)?))?"
    r"(?P<new> new)?(?: to (?P<action>upgrade|install|remove|downgrade|reinstall))?"
)
ANNOUNCE = re.compile(rf"Retrieving package (?P<file>{NAME})\s+\((?P<i>\d+)/(?P<total>\d+)\),")
RETRIEVE = re.compile(
    r"(?P<kind>Retrieving|Applying delta|Preloading):\s+(?P<file>\S+)\s*(?P<rest>.*)"
)
END_STATUS = re.compile(r"\[(?P<status>[^\[\]]*)\]$")
REPO_LINE = re.compile(r"(?:Retrieving|Building|Reading|Checking) repository '.*' .*")
URL = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://\S+")
QUOTED_REPO = re.compile(r"(?P<prefix>\brepositor(?:y|ies) )'.*?'(?=\s|$)", re.I)
ARCH = re.compile(
    rf"(?P<name>{NAME})\.(?P<arch>x86_64(?:_v[0-9])?|i[3-6]86|aarch64|noarch|ppc64le|s390x|riscv64)"
)

INTEGRITY = re.compile(
    r"digest verification failed|signature verification failed"
    r"|checksum (?:mismatch|verification failed)|wrong checksums?|invalid signature"
    r"|signature is invalid|no valid signature|seems to be corrupted"
    r"|accepting packages? despite|ignoring failed (?:digest|signature)"
    r"|integrity check failed|file is unsigned|is not signed|unblock or discard\?"
    r"|failed to verify|verification of .* failed",
    re.I,
)
REPOSITORY = re.compile(
    r"^(?:Warning: |Error: )?(?:Repository '.*' (?:is invalid|is out of date|contains invalid)"
    r"|Skipping repository\b|Could not refresh\b|Some of the repositories\b"
    r"|Failed to retrieve new repository metadata|Problem (?:retrieving|downloading) files\b"
    r"|Error building the cache\b)"
    r"|^\[.*\] (?:Failed to|Download|Repository)\b"
    r"|^(?:Downloaded data exceeded|Please check if the URIs defined)",
    re.I,
)
DOWNLOAD = re.compile(
    r"^(?:Warning: |Error: )?(?:Problem (?:with )?retriev\w*"
    r"|Download (?:\(curl\) )?error|Error downloading\b|Error code:|Error message:"
    r"|File '.*' not found on medium|Cannot download\b|Failed to download\b"
    r"|Could not download\b|Can't provide\b|Cannot provide\b|Delta could not be applied"
    r"|Applying delta failed)",
    re.I,
)
SKIP = re.compile(
    r"^Abort, retry, ignore\?|^Skipping (?:package|download|retrieval)\b"
    r"|^Package \S+ (?:was|is) skipped\b|^Operation aborted|^Aborted\b",
    re.I,
)
GENERIC = re.compile(
    r"^(?:Error\b|Failed\b|Failure\b|Problem\b)"
    r"|^Installation has (?:completed with error|failed)"
    r"|^System management is locked|^Root privileges are required"
    r"|^File conflicts? (?:happen|detected)",
    re.I,
)
HARMLESS_WARNINGS = (
    re.compile(
        r"^Warning: You are about to do a distribution upgrade with all enabled repositories\b"
    ),
    re.compile(
        r"^Warning: Since the last invocation of zypper, the system has not been booted "
        r"using the newest kernel\b"
    ),
)

REASONS = {
    "integrity": "A checksum or signature was not verified, or a verification error was ignored.",
    "repository_error": "A repository could not be read, so the list of updates may be incomplete.",
    "download_error": "A package or delta download failed.",
    "skipped": "Zypper reported a prompt to skip a package, or skipped or aborted an operation.",
    "zypper_error": "Zypper reported an error.",
    "unknown_warning": "Zypper reported a warning that this tool does not recognise as harmless.",
    "missing_packages": "Not every planned package has a completed download.",
    "cached_unconfirmed": (
        "The output says packages were already cached; confirm them with --after."
    ),
    "truncated_output": "The output ends in the middle of a line or an operation.",
    "incomplete_output": "The beginning or the plan of the update is missing or inconsistent.",
    "unsupported_output": "The output is not recognised English zypper output. Use LC_ALL=C.",
    "multiple_runs": "The input contains more than one run.",
    "nonzero_exit": "Zypper returned a non-zero exit code.",
    "remaining_download": "The later check still shows packages to download.",
    "after_mismatch": "The later check is incomplete or does not match the original update.",
}


class InputError(Exception):
    """Unreadable or invalid input."""


@dataclass
class Result:
    status: str = "unconfirmed"
    planned: list[str] = field(default_factory=list)
    downloaded: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    reasons: dict[str, list[int]] = field(default_factory=dict)
    after_checked: bool = False

    @property
    def ok(self) -> bool:
        return self.status in ("downloaded", "nothing_to_do")

    def add(self, reason: str, line: int = 0) -> None:
        lines = self.reasons.setdefault(reason, [])
        if line and line not in lines:
            lines.append(line)


def decode(data: bytes) -> str:
    if len(data) > reader.MAX_FILE_BYTES:
        raise InputError("the input exceeds the maximum size")
    if b"\x00" in data:
        raise InputError("binary NUL byte in the input")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError("the input is not UTF-8") from exc
    return ANSI.sub("", text)


def split_lines(text: str) -> list[str]:
    parts = re.split(r"\r\n|\n|\r", text)
    if parts and parts[-1] == "":
        parts.pop()
    if len(parts) > MAX_LINES or any(len(p) > MAX_LINE_CHARS for p in parts):
        raise InputError("the input has too many lines or a line is too long")
    return parts


def _count(value: str) -> int:
    if len(value) > 7:
        raise InputError("a count in the input is too large")
    return int(value)


def _summary(line: str) -> Counter[str] | None:
    if not line.endswith(".") or not line[:1].isdigit():
        return None
    counts: Counter[str] = Counter()
    for part in line[:-1].split(", "):
        m = SUMMARY_PART.fullmatch(part)
        if not m:
            return None
        action = "install" if m["new"] or m["pre"] else m["action"]
        if action is None:
            return None
        category = "remove" if action == "remove" else "download"
        if m["kind"] and not m["kind"].startswith("package"):
            category = "other"
        counts[category] += _count(m["n"])
    return counts


class _Matcher:
    """Find the planned package that an RPM or delta RPM file belongs to."""

    def __init__(self, planned: list[str]) -> None:
        self.by_name: dict[str, list[tuple[str, str | None]]] = {}
        for item in dict.fromkeys(planned):
            self.by_name.setdefault(item, []).append((item, None))
            m = ARCH.fullmatch(item)
            if m:
                self.by_name.setdefault(m["name"], []).append((item, m["arch"]))

    def match(self, filename: str) -> str | None:
        base = filename.rsplit("/", 1)[-1]
        for suffix in (".drpm", ".rpm"):
            if base.endswith(suffix):
                base = base[: -len(suffix)]
                break
        candidates = {base}
        candidates.update(base[:i] for i, ch in enumerate(base) if ch == "-")
        for c in sorted(candidates, key=len, reverse=True):
            options = [
                item
                for item, arch in self.by_name.get(c, [])
                if arch is None or base.endswith("." + arch)
            ]
            if options:
                specific = [o for o in options if o != c]
                return (specific or options)[0]
        return None


def _diagnostics(res: Result, line: str, no: int) -> None:
    s = line.strip()
    masked = URL.sub("<url>", s)
    masked = QUOTED_REPO.sub(lambda m: m["prefix"] + "'<name>'", masked)
    integrity = bool(INTEGRITY.search(masked))
    repository = bool(REPOSITORY.search(s))
    download = bool(DOWNLOAD.search(s))
    skip = bool(SKIP.search(masked))
    if integrity:
        res.add("integrity", no)
    if repository:
        res.add("repository_error", no)
    if download:
        res.add("download_error", no)
    if skip:
        res.add("skipped", no)
    if GENERIC.search(masked) and not (integrity or repository or download or skip):
        res.add("zypper_error", no)
    if (
        s.startswith("Warning:")
        and not any(p.search(s) for p in HARMLESS_WARNINGS)
        and not (integrity or repository or download or skip)
    ):
        res.add("unknown_warning", no)


def _status_ok(status: str) -> bool:
    return bool(re.fullmatch(r"(?:done|success|[Ii]n cache)(?: \([^\[\]]*\))?", status.strip()))


def _read_after(data: bytes, res: Result, changes: int | None) -> bool:
    text = decode(data)
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.I):
        raise InputError("the later XML check contains a forbidden declaration")
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError):
        res.add("after_mismatch")
        return False
    if root.tag != "stream":
        raise InputError("the later check is not zypper XML output")
    res.after_checked = True
    later = Result()
    nothing = False
    for msg in root.iter("message"):
        body = "".join(msg.itertext())
        if msg.get("type") == "error":
            later.add("zypper_error")
        before = dict(later.reasons)
        for part in body.splitlines():
            _diagnostics(later, part, 0)
            if part.strip() == "Nothing to do.":
                nothing = True
        if (
            msg.get("type") == "warning"
            and later.reasons == before
            and not any(p.search(body.strip()) for p in HARMLESS_WARNINGS)
        ):
            later.add("unknown_warning")

    summaries = list(root.iter("install-summary"))
    if len(summaries) == 1:
        el = summaries[0]
        size = el.get("download-size", "")
        count = el.get("packages-to-change", "")
        if not re.fullmatch(r"[0-9]{1,18}", size) or not re.fullmatch(r"[0-9]{1,18}", count):
            later.add("after_mismatch")
        else:
            if int(size) != 0:
                later.add("remaining_download")
            if changes is not None and int(count) != changes:
                later.add("after_mismatch")
    elif not summaries and nothing:
        if changes not in (None, 0):
            later.add("after_mismatch")
    else:
        later.add("after_mismatch")
    for code in later.reasons:
        res.add(code)
    return not later.reasons


def analyse(data: bytes, after: bytes | None = None, zypper_exit: int | None = None) -> Result:
    """Analyse recorded output. Raises InputError only for unreadable input."""
    text = decode(data)
    lines = split_lines(text)
    res = Result()
    if zypper_exit not in (None, 0):
        res.add("nonzero_exit")
    if text and not text.endswith(("\n", "\r")):
        res.add("truncated_output", len(lines))

    planned: list[str] = []
    removals = 0
    other = 0
    plan_lines: set[int] = set()
    i = 0
    while i < len(lines):
        m = SECTION.fullmatch(lines[i].strip())
        i += 1
        if not m:
            continue
        head = i
        action, kind = m["action"].lower(), m["kind"]
        if not kind.startswith("package"):
            section = "other"
        elif action == "removed":
            section = "remove"
        elif action in (
            "upgraded",
            "installed",
            "downgraded",
            "reinstalled",
            "upgraded with vendor change",
        ):
            section = "download"
        else:
            section = "other"
            res.add("incomplete_output", head)
        expected = _count(m["n"]) if m["n"] else 1
        found = 0
        while i < len(lines) and (not lines[i].strip() or lines[i][:1] in (" ", "\t")):
            raw = lines[i]
            i += 1
            if not raw.strip():
                # A blank line ends the list once items have been read.
                if found:
                    break
                continue
            plan_lines.add(i)
            s = raw.strip()
            detailed = " -> " in s or re.search(r"\S {2,}\S", s)
            items = [s.split()[0]] if detailed else s.split()
            for item in items:
                found += 1
                if section == "other":
                    other += 1
                elif not NAME_RE.fullmatch(item):
                    res.add("incomplete_output", i)
                elif section == "download":
                    planned.append(item)
                else:
                    removals += 1
        if found != expected:
            res.add("incomplete_output", head)

    matcher = _Matcher(planned)
    summaries: list[Counter[str]] = []
    starts = 0
    nothing = False
    overall_zero = False
    cached = False
    done: dict[str, set[str]] = {}
    pending: dict[str, str] = {}
    preload_started = False
    preload_finished = False
    in_progress: dict[str, int] = {}

    for no, raw in enumerate(lines, 1):
        s = raw.strip()
        if not s or no in plan_lines:
            continue
        if s == "Loading repository data...":
            starts += 1
        if s == "Nothing to do.":
            nothing = True
        summary = _summary(s)
        if summary is not None:
            summaries.append(summary)
        if s.startswith("Overall download size:"):
            m0 = re.match(
                r"Overall download size: (?P<size>[0-9.,]+ [KMGTP]?i?B)\. "
                r"Already cached: (?P<cached>[0-9.,]+ [KMGTP]?i?B)\.",
                s,
            )
            if m0:
                overall_zero = m0["size"] == "0 B"
                cached = m0["cached"] != "0 B"
            else:
                res.add("incomplete_output", no)

        if REPO_LINE.match(s):
            st = END_STATUS.search(s)
            repo_match = re.search(r"'(.*)'\s+(?:metadata|cache)\b", s)
            tail = s[repo_match.end() :] if repo_match else ""
            if tail and not st and ("..." in tail or tail.strip().startswith("[")):
                res.add("truncated_output", no)
            if tail and st and not _status_ok(st["status"]):
                res.add("repository_error", no)
            if not repo_match:
                _diagnostics(res, s, no)
            continue

        ann = ANNOUNCE.match(s)
        if ann:
            name = matcher.match(ann["file"])
            if name is None:
                res.add("incomplete_output", no)
            else:
                pending[name] = ann["file"]
            if _count(ann["total"]) != len(planned):
                res.add("incomplete_output", no)
            continue

        if s in ("Preloading Packages", "Preloading Packages:"):
            preload_started = True
            continue
        if s.startswith("Preload finished."):
            preload_finished = True
            states = re.findall(r"\[([^\[\]]*)\]", s)
            if not states or not s.endswith("]"):
                res.add("truncated_output", no)
            elif not all(_status_ok(x) for x in states):
                res.add("download_error", no)
            continue

        ret = RETRIEVE.fullmatch(s)
        if ret:
            kind, filename = ret["kind"], ret["file"]
            st = END_STATUS.search(ret["rest"])
            name = matcher.match(filename)
            completed = kind == "Applying delta" or not filename.endswith(".drpm")
            if st and name is not None and kind != "Preloading" and completed:
                in_progress.pop(name, None)
            if name is None:
                res.add("incomplete_output", no)
            progress = re.fullmatch(r"[\s.]*\[(?:\s*\d{1,3}%\s*)\]|\s*\.*\s*", ret["rest"])
            if progress:
                # Terminal progress redraws a line with carriage returns. Only a later
                # final status completes the package; a missing final status stays pending.
                if kind == "Preloading":
                    preload_started = True
                elif name is not None:
                    pending[name] = filename
                    in_progress[name] = no
                continue
            if not st:
                res.add("truncated_output", no)
                continue
            if not _status_ok(st["status"]):
                res.add("download_error", no)
                if name is not None:
                    pending[name] = filename
                continue
            if kind == "Preloading":
                preload_started = True
                continue
            if name is None:
                continue
            if filename.endswith(".drpm") and kind == "Retrieving":
                pending[name] = filename
                continue
            if kind == "Applying delta" or filename.endswith(".rpm"):
                identity = filename.rsplit("/", 1)[-1]
                if kind == "Applying delta":
                    identity = "delta:" + name
                pending.pop(name, None)
                done.setdefault(name, set()).add(identity)
            else:
                res.add("incomplete_output", no)
            continue

        if s.startswith("Checking for file conflicts"):
            st = END_STATUS.search(s)
            if not st:
                res.add("truncated_output", no)
            elif not _status_ok(st["status"]):
                res.add("zypper_error", no)
            continue
        if re.match(r"Message from repository '.*':$", s):
            continue
        _diagnostics(res, s, no)

    if starts > 1:
        res.add("multiple_runs")
    if starts == 0:
        english = any(
            x.strip() in ("Reading installed packages...", "Nothing to do.")
            or x.startswith("Retrieving package ")
            for x in lines
        )
        res.add("incomplete_output" if english else "unsupported_output")
    if preload_started and not preload_finished:
        res.add("truncated_output")
    for no in in_progress.values():
        res.add("truncated_output", no)

    downloaded: list[str] = []
    missing: list[str] = []
    for item, n in Counter(planned).items():
        have = min(n, len(done.get(item, set())))
        if item in pending and have:
            have -= 1
        downloaded.extend([item] * have)
        missing.extend([item] * (n - have))
    res.planned, res.downloaded, res.missing = planned, downloaded, missing

    changes: int | None = None
    if nothing:
        if planned or removals or other or summaries or done:
            res.add("incomplete_output")
        changes = 0
    elif len(summaries) == 1:
        summary = summaries[0]
        if summary["download"] != len(planned) or summary["remove"] != removals:
            res.add("incomplete_output")
        if not other and not summary["other"]:
            changes = len(planned) + removals
    elif len(summaries) > 1:
        res.add("multiple_runs")
    elif starts:
        res.add("incomplete_output")

    if missing:
        has_failure = bool(
            set(res.reasons)
            & {"integrity", "download_error", "skipped", "repository_error", "zypper_error"}
        )
        if overall_zero and cached and not has_failure:
            res.add("cached_unconfirmed")
        else:
            res.add("missing_packages")

    if after is not None:
        confirmed = _read_after(after, res, changes)
        if confirmed and starts == 1 and not nothing and len(summaries) == 1:
            # A later check can account for packages that were already in the cache
            # and are therefore absent from the download lines. It never erases errors.
            for key in ("missing_packages", "cached_unconfirmed"):
                res.reasons.pop(key, None)

    if not res.reasons:
        res.status = "downloaded" if planned else "nothing_to_do"
    return res


def as_dict(res: Result) -> dict:
    return {
        "status": res.status,
        "complete": res.ok,
        "planned": len(res.planned),
        "downloaded": len(res.downloaded),
        "missing": res.missing[:MAX_SHOWN],
        "missing_count": len(res.missing),
        "after_checked": res.after_checked,
        "reasons": [
            {"code": code, "message": REASONS[code], "lines": nums[:MAX_SHOWN]}
            for code, nums in res.reasons.items()
        ],
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # type: ignore[override]
        # Do not echo arguments: they may contain private paths.
        self.exit(2, "error: invalid arguments; see --help\n")


def _load(name: str) -> bytes:
    try:
        return reader.read_input_bytes(None if name == "-" else Path(name))
    except (reader.InputError, OSError, ValueError) as exc:
        raise InputError("cannot read the input, or the input exceeds the size limit") from exc


def main(argv: Sequence[str] | None = None) -> int:
    p = _Parser(description="Check recorded output of zypper dup --dry-run --download-only.")
    p.add_argument("file", help="recorded combined output, or - for standard input")
    p.add_argument("--after", metavar="XML", help="later recorded zypper --xmlout dup --dry-run")
    p.add_argument("--zypper-exit", type=int, metavar="CODE", help="exit code of the zypper run")
    p.add_argument("--enable", action="store_true", help="switch this tool on for this call")
    p.add_argument("--json", action="store_true", help="print JSON")
    args = p.parse_args(argv)
    if not args.enable and os.environ.get(ENABLE_ENV) != "1":
        print(f"error: switched off; set {ENABLE_ENV}=1 or use --enable", file=sys.stderr)
        return 2
    try:
        if args.after == "-":
            raise InputError("--after needs a file")
        data = _load(args.file)
        after = _load(args.after) if args.after else None
        res = analyse(data, after=after, zypper_exit=args.zypper_exit)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(as_dict(res), ensure_ascii=True, indent=2))
    elif res.status == "downloaded":
        print(f"Downloaded: all {len(res.planned)} planned packages are available.")
    elif res.status == "nothing_to_do":
        print("Nothing to download.")
    else:
        print("Not confirmed: do not rely on this download for offline installation.")
        for code, nums in res.reasons.items():
            where = f" (line {', '.join(map(str, nums[:10]))})" if nums else ""
            print(f"- {REASONS[code]}{where}")
        if res.missing:
            print("- Without a completed download: " + ", ".join(res.missing[:MAX_SHOWN]))
    return 0 if res.ok else 1


if __name__ == "__main__":
    sys.exit(main())
