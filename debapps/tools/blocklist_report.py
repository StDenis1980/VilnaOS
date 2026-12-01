#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Report which packages in a Debian Packages index vilna-deb would refuse.

    python3 tools/blocklist_report.py Packages
    python3 tools/blocklist_report.py Packages --machine x86_64
    python3 tools/blocklist_report.py Packages --json --output report.json

The person supplies a local Packages (or Packages.gz) file; this tool never
downloads one. Rules are imported from ``vilna_deb.checks``, not copied: a
package is blocked when ``review()`` says so (Essential: yes, a name on the
system list, ``Priority: required``, or a foreign architecture).

Stdlib only. Exit codes: 0 on success, 1 when the file cannot be used, 2
for usage.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from vilna_deb import alternatives, checks  # noqa: E402
from vilna_deb.debfile import (  # noqa: E402
    DebError,
    Package,
    fits_machine,
    host_architecture,
    parse_control,
)

# A combined Debian Packages file is tens of MiB; anything above this is
# refused so a compressed bomb cannot fill memory.
MAX_PACKAGES_BYTES = 256 * 1024 * 1024

REASON_ESSENTIAL = "essential"
REASON_SYSTEM = "system"
REASON_REQUIRED = "required"
REASON_ARCHITECTURE = "architecture"
REASON_OTHER = "other"

REASON_TITLES = {
    REASON_ESSENTIAL: "Essential (Essential: yes)",
    REASON_SYSTEM: "System list (a part of Debian itself)",
    REASON_REQUIRED: "Priority: required (a part of the base system)",
    REASON_ARCHITECTURE: "Foreign architecture",
    REASON_OTHER: "Other block reasons",
}


class ReportError(Exception):
    """The Packages file cannot be used. The message is already ``path: problem``."""


@dataclass(frozen=True)
class BlockedRow:
    name: str
    version: str
    architecture: str
    priority: str
    reasons: tuple[str, ...]


@dataclass
class Report:
    machine: str
    host_arch: str
    source: str
    read: int
    blocked: list[BlockedRow] = field(default_factory=list)
    parse_errors: list[str] = field(default_factory=list)
    popular_known: int = 0
    popular_in_file: tuple[str, ...] = ()
    popular_blocked: tuple[str, ...] = ()
    priority_required: int = 0
    priority_required_not_blocked: int = 0


def popular_names() -> frozenset[str]:
    """Debian package names of well-known programs, from vilna_deb.alternatives."""
    return frozenset(alternatives.STORE) | frozenset(alternatives.IN_VILNA)


def package_from_fields(fields: dict[str, str]) -> Package:
    """A Package from one Packages stanza. Scripts are unknown in an index."""
    raw_description = fields.get("Description", "")
    summary, _, rest = raw_description.partition("\n")
    return Package(
        name=fields.get("Package", ""),
        version=fields.get("Version", ""),
        architecture=fields.get("Architecture", ""),
        summary=summary.strip(),
        description=rest.strip(),
        maintainer=fields.get("Maintainer", ""),
        homepage=fields.get("Homepage", ""),
        section=fields.get("Section", ""),
        installed_size_kib=None,
        depends=fields.get("Depends", ""),
        pre_depends=fields.get("Pre-Depends", ""),
        essential=fields.get("Essential", "").lower() == "yes",
        scripts=(),
        fields=fields,
    )


def classify(pkg: Package, machine: str | None, findings: list[checks.Finding]) -> tuple[str, ...]:
    """Why ``review()`` blocked this package; tags, not a copy of the rules."""
    tags: list[str] = []
    if not fits_machine(pkg, machine):
        tags.append(REASON_ARCHITECTURE)
    if pkg.essential:
        tags.append(REASON_ESSENTIAL)
    if pkg.name in checks.SYSTEM_PACKAGES:
        tags.append(REASON_SYSTEM)
    if pkg.fields.get("Priority", "").strip().lower() == "required":
        tags.append(REASON_REQUIRED)
    if checks.blocked(findings) and not tags:
        tags.append(REASON_OTHER)
    return tuple(tags)


def iter_stanzas(text: str) -> Iterator[tuple[int, str]]:
    """``(first_line_number, stanza_text)`` for each RFC 822 paragraph."""
    buf: list[str] = []
    start_line = 1
    for i, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            if buf:
                yield start_line, "\n".join(buf) + "\n"
                buf = []
            start_line = i + 1
            continue
        if not buf:
            start_line = i
        buf.append(line)
    if buf:
        yield start_line, "\n".join(buf) + "\n"


def read_packages_text(path: Path, label: str) -> str:
    """Plain or gzip-compressed Packages, with a decompressed-size limit."""
    try:
        if not path.exists():
            raise ReportError(f"{label}: the file cannot be read.")
        if path.is_dir():
            raise ReportError(f"{label}: this is a directory, not a Packages file.")
        with path.open("rb") as fh:
            magic = fh.read(2)
            fh.seek(0)
            if magic == b"\x1f\x8b":
                with gzip.GzipFile(fileobj=fh) as gz:
                    data = gz.read(MAX_PACKAGES_BYTES + 1)
            else:
                data = fh.read(MAX_PACKAGES_BYTES + 1)
    except gzip.BadGzipFile:
        raise ReportError(f"{label}: the gzip file is damaged.") from None
    except (OSError, EOFError):
        raise ReportError(f"{label}: the file cannot be read.") from None
    if len(data) > MAX_PACKAGES_BYTES:
        raise ReportError(f"{label}: the file is too big (more than {MAX_PACKAGES_BYTES} bytes).")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ReportError(f"{label}: the file is not UTF-8 text.") from None


def build_report(text: str, source: str, machine: str | None) -> Report:
    host_arch = host_architecture(machine)
    machine_name = machine or os.uname().machine
    known = popular_names()
    report = Report(
        machine=machine_name,
        host_arch=host_arch,
        source=source,
        read=0,
        popular_known=len(known),
    )
    in_file: set[str] = set()
    blocked_popular: set[str] = set()
    for line_no, stanza in iter_stanzas(text):
        try:
            fields = parse_control(stanza)
        except DebError:
            report.parse_errors.append(f"{source}:{line_no}: the package description is damaged.")
            continue
        if not fields:
            continue
        name = fields.get("Package", "")
        version = fields.get("Version", "")
        arch = fields.get("Architecture", "")
        if not name or not version or not arch:
            report.parse_errors.append(
                f"{source}:{line_no}: missing Package, Version or Architecture."
            )
            continue
        pkg = package_from_fields(fields)
        report.read += 1
        if name in known:
            in_file.add(name)
        priority = fields.get("Priority", "").strip().lower()
        if priority == "required":
            report.priority_required += 1
        findings = checks.review(pkg, machine)
        if not checks.blocked(findings):
            if priority == "required":
                report.priority_required_not_blocked += 1
            continue
        row = BlockedRow(
            name=pkg.name,
            version=pkg.version,
            architecture=pkg.architecture,
            priority=fields.get("Priority", "").strip(),
            reasons=classify(pkg, machine, findings),
        )
        report.blocked.append(row)
        if name in known:
            blocked_popular.add(name)
    report.blocked.sort(key=lambda r: (r.name, r.version, r.architecture))
    report.popular_in_file = tuple(sorted(in_file))
    report.popular_blocked = tuple(sorted(blocked_popular))
    return report


def report_to_dict(report: Report) -> dict[str, object]:
    return {
        "machine": report.machine,
        "architecture": report.host_arch,
        "source": report.source,
        "packages_read": report.read,
        "blocked": len(report.blocked),
        "parse_errors": list(report.parse_errors),
        "blocked_packages": [
            {
                "name": row.name,
                "version": row.version,
                "architecture": row.architecture,
                "priority": row.priority,
                "reasons": list(row.reasons),
            }
            for row in report.blocked
        ],
        "popular": {
            "known": report.popular_known,
            "in_file": list(report.popular_in_file),
            "in_file_count": len(report.popular_in_file),
            "blocked": list(report.popular_blocked),
            "blocked_count": len(report.popular_blocked),
        },
        "priority_required": {
            "count": report.priority_required,
            "not_blocked": report.priority_required_not_blocked,
            "note": (
                "Priority: required is a block reason in vilna-deb, "
                "like Essential, the system list and a foreign architecture."
            ),
        },
    }


def report_to_markdown(report: Report) -> str:
    lines: list[str] = [
        "# Blocked packages",
        "",
        f"Host architecture: {report.host_arch} ({report.machine})",
        f"Source: {report.source}",
        (
            f"Packages: {report.read} read, {len(report.blocked)} blocked, "
            f"{len(report.parse_errors)} not reviewed"
        ),
        "",
    ]
    if not report.blocked:
        lines.append("vilna-deb would not refuse any package in this file.")
        lines.append("")
    else:
        for reason, title in REASON_TITLES.items():
            rows = [row for row in report.blocked if reason in row.reasons]
            if not rows:
                continue
            lines.append(f"## {title}")
            lines.append("")
            for row in rows:
                extra = [t for t in row.reasons if t != reason]
                suffix = f" (also: {', '.join(extra)})" if extra else ""
                lines.append(f"- `{row.name}` {row.version} {row.architecture}{suffix}")
            lines.append("")
    lines.append("## Popular programs")
    lines.append("")
    lines.append(
        "Known popular program names come from vilna-deb's store alternatives "
        "and from programs already in Vilna "
        f"({report.popular_known} names)."
    )
    lines.append(f"Present in this file: {len(report.popular_in_file)}")
    lines.append(f"Blocked: {len(report.popular_blocked)}")
    if report.popular_blocked:
        lines.append("")
        blocked_lookup = {row.name: row for row in report.blocked}
        for name in report.popular_blocked:
            row = blocked_lookup.get(name)
            why = ", ".join(row.reasons) if row else "unknown"
            lines.append(f"- `{name}` ({why})")
    present_ok = [n for n in report.popular_in_file if n not in report.popular_blocked]
    if present_ok:
        lines.append("")
        lines.append(
            "Popular programs in this file that are not blocked: "
            + ", ".join(f"`{n}`" for n in present_ok)
        )
    lines.append("")
    lines.append("## Priority: required")
    lines.append("")
    lines.append(
        "Priority: required is a block reason in vilna-deb. "
        f"{report.priority_required} packages in this file have it; "
        f"{report.priority_required_not_blocked} of them are not blocked."
    )
    lines.append("")
    if report.parse_errors:
        lines.append("## Not reviewed")
        lines.append("")
        lines.extend(f"- {err}" for err in report.parse_errors)
        lines.append("")
    return "\n".join(lines)


def render(report: Report, as_json: bool) -> str:
    if as_json:
        return json.dumps(report_to_dict(report), ensure_ascii=False, indent=2) + "\n"
    return report_to_markdown(report)


def build_from_path(path_arg: str, machine: str | None) -> Report:
    path = Path(path_arg)
    text = read_packages_text(path, path_arg)
    report = build_report(text, path_arg, machine)
    if report.read == 0 and report.parse_errors:
        raise ReportError(f"{path_arg}: no usable package stanzas were found.")
    if report.read == 0:
        raise ReportError(f"{path_arg}: the file has no package stanzas.")
    return report


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="blocklist_report.py",
        description=(
            "List packages in a local Debian Packages file that vilna-deb "
            "would refuse to install, and why."
        ),
    )
    p.add_argument("packages", help="path to a local Packages or Packages.gz file")
    p.add_argument(
        "--machine",
        default=None,
        help="uname machine (x86_64, aarch64, ...); default: this computer",
    )
    p.add_argument("--json", action="store_true", help="write JSON instead of Markdown")
    p.add_argument("--output", "-o", default=None, help="write the report to this file")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        report = build_from_path(args.packages, args.machine)
    except ReportError as err:
        print(str(err), file=sys.stderr)
        return 1
    text = render(report, args.json)
    if args.output:
        out = Path(args.output)
        try:
            out.write_text(text, encoding="utf-8")
        except OSError:
            print(f"{args.output}: the report cannot be written.", file=sys.stderr)
            return 1
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
