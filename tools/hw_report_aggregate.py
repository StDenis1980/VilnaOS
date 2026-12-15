#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Coverage of hardware across the machines of the alpha testers.

Takes several JSON reports of vilna-hw-report (obs/packages/vilna-hw-report, run with
--json on the testers' machines and sent to us anonymously) and builds one table: Wi-Fi
chips, graphics (and the driver stack: Mesa, nouveau/NVK, closed NVIDIA), NPUs,
fingerprint sensors (open libfprint driver or a closed module), Secure Boot, TPM, memory
(8 GB or less), disks, cameras and sound. For every row: on how many machines it works,
does not work, or is unknown. Rows that work on no machine are listed as "hardware
without a check".

"Works" means what the report can see: a kernel driver is bound (for fingerprint
sensors: the main libfprint lists a driver). The report cannot tell whether the device
really works for the person; that is for the feedback form.

Privacy: only the fields this table needs are read (secure_boot, memory_gib, tpm,
devices, no_driver; for a device: kind, name, ids, driver, note). Everything else is
dropped unread, and a field that looks personal (serial, MAC, UUID, host or user name)
anywhere in a report is reported as dropped. MAC addresses and UUIDs inside the kept
text are cut out too. Machines are numbered, file names are never printed.

The reports are untrusted data: never executed; in the markdown output control and
invisible characters become \\uXXXX and the table and HTML marks are escaped.

Run: python3 tools/hw_report_aggregate.py [--format md|json] [--output FILE] REPORT.json|DIR ...
A folder gives its *.json files (not recursive). Exit code: 0 the table was built (broken
reports are skipped with a warning), 1 no report could be read, 2 wrong call.
"""

from __future__ import annotations

import argparse
import gettext
import hashlib
import json
import re
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

MAX_BYTES = 1024 * 1024  # a real report is a few KiB
MAX_FILES = 5000
MAX_DEVICES = 200  # per report; a real computer has a few dozen
MAX_TEXT = 200
EIGHT_GB_GIB = 8.0  # MemTotal of an 8 GB machine is below 8 GiB; of a 12 GB one well above

# Field names that must never be used; checked at any depth (lower case, without _ and -).
PERSONAL_KEYS = re.compile(r"serial|mac|uuid|host|user|login|email|owner|ip(v[46])?addr|^ip$")
MAC = re.compile(r"\b[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}\b", re.IGNORECASE)
UUID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE
)
IDS = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{4}$")
TPM2 = re.compile(r"^TPM 2\.")

KEPT_TOP = ("version", "secure_boot", "memory_gib", "tpm", "devices", "no_driver")
KEPT_DEVICE = ("kind", "name", "ids", "driver", "note")
DEVICE_KINDS = ("wifi", "graphics", "npu", "fingerprint", "camera", "sound", "bluetooth")
# Category -> the English label (a gettext key).
CATEGORIES = {
    "wifi": "Wi-Fi",
    "graphics": "Graphics",
    "npu": "NPU",
    "fingerprint": "Fingerprint sensor",
    "secure_boot": "Secure Boot",
    "tpm": "TPM",
    "memory": "Memory",
    "disk": "SSD / NVMe",
    "camera": "Camera",
    "sound": "Sound",
}
MESA = {"i915", "xe", "amdgpu", "radeon", "virtio-pci", "virtio_gpu", "qxl", "bochs-drm"}
FP_OPEN = "supported by libfprint"
FP_TOD = "listed as unsupported by the main libfprint; a TOD module may still run it"
FP_UNLISTED = "not in the libfprint list"

WORKS, BROKEN, UNKNOWN = "works", "does-not-work", "unknown"
NONE_FOUND = "(none in the report)"  # the row of machines without a device of a kind


def _(text: str) -> str:
    return gettext.dgettext("vilna-hw-tools", text)


class BadReport(Exception):
    """A file that is not a usable report."""


@dataclass
class Problem:
    where: str
    message: str
    warning: bool = True

    def __str__(self) -> str:
        mark = _("warning") + ": " if self.warning else ""
        return f"{self.where}: {mark}{self.message}"


@dataclass
class Row:
    category: str
    hardware: str
    detail: str
    machines: dict[str, set[int]] = field(
        default_factory=lambda: {WORKS: set(), BROKEN: set(), UNKNOWN: set()}
    )

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.category, self.hardware, self.detail)

    def count(self, state: str) -> int:
        return len(self.machines[state])

    @property
    def unchecked(self) -> bool:  # a row for a missing kind is no hardware
        return self.count(WORKS) == 0 and self.hardware != NONE_FOUND


@dataclass
class Table:
    machines: int = 0
    skipped: int = 0
    rows: dict[tuple[str, str, str], Row] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)

    def add(self, machine: int, category: str, hardware: str, detail: str, state: str) -> None:
        row = self.rows.setdefault((category, hardware, detail), Row(category, hardware, detail))
        for other in (WORKS, BROKEN, UNKNOWN):  # one state per machine and row: the best one
            if machine in row.machines[other]:
                if order(state) <= order(other):
                    return
                row.machines[other].discard(machine)
        row.machines[state].add(machine)

    def sorted_rows(self) -> list[Row]:
        cats = list(CATEGORIES)
        return sorted(
            self.rows.values(), key=lambda r: (cats.index(r.category), r.hardware, r.detail)
        )


def order(state: str) -> int:
    return {UNKNOWN: 0, BROKEN: 1, WORKS: 2}[state]


def clean(text: object, limit: int = MAX_TEXT, markdown: bool = True) -> str:
    """Untrusted text made safe for a terminal and (markdown=True) for a markdown table."""
    out = []
    for ch in str(text):
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp"):
            out.append(f"\\u{ord(ch):04x}")
        elif markdown and ch in "|<>\u0060\\[]*_#":
            out.append("\\" + ch)
        else:
            out.append(ch)
    text = "".join(out)
    if markdown:
        text = text.replace("://", ":\\//")  # no bare links in the table
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def plain(value: object) -> str:
    """A kept text field: a string, cut, without MAC addresses and UUIDs."""
    if not isinstance(value, str):
        return ""
    value = MAC.sub(_("[MAC removed]"), value[: MAX_TEXT * 2])
    value = UUID.sub(_("[UUID removed]"), value)
    return " ".join(value.split())[:MAX_TEXT]


def personal_fields(data: object, path: str = "", depth: int = 0) -> list[str]:
    """Paths of fields with a personal-looking name, at any depth."""
    found: list[str] = []
    if depth > 20:
        return found
    if isinstance(data, dict):
        for key, value in data.items():
            name = str(key).lower().replace("_", "").replace("-", "")
            where = f"{path}.{key}" if path else str(key)
            if PERSONAL_KEYS.search(name):
                found.append(where)
            found += personal_fields(value, where, depth + 1)
    elif isinstance(data, list):
        for i, value in enumerate(data[:MAX_DEVICES]):
            found += personal_fields(value, f"{path}[{i}]", depth + 1)
    return found


# --- reading -------------------------------------------------------------------------------------


def report_paths(args: Sequence[str]) -> tuple[list[Path], list[Problem]]:
    paths: list[Path] = []
    problems: list[Problem] = []
    for arg in args:
        path = Path(arg)
        if path.is_symlink():
            problems.append(Problem(_("an argument"), _("a symbolic link is not read")))
        elif path.is_dir():
            try:
                found = sorted(p for p in path.iterdir() if p.suffix == ".json")
            except OSError:
                problems.append(Problem(_("an argument"), _("cannot list a folder")))
                continue
            paths += found[:MAX_FILES]
        else:
            paths.append(path)
    return sorted(dict.fromkeys(paths))[:MAX_FILES], problems


def load(path: Path) -> object:
    """The JSON of one report; raises ValueError with a short reason."""
    if path.is_symlink() or not path.is_file():
        raise ValueError(_("not a regular file"))
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(_("larger than 1 MiB"))
    with path.open("rb") as handle:
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(_("larger than 1 MiB"))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(_("not UTF-8")) from None
    try:
        return json.loads(text, parse_constant=_refuse)
    except (ValueError, RecursionError):
        raise ValueError(_("not valid JSON (a text report? send the --json one)")) from None


def _refuse(name: str) -> object:
    raise ValueError(name)


# --- one report ------------------------------------------------------------------------------


def gpu_stack(driver: str) -> str:
    if not driver:
        return _("no driver")
    if driver == "nvidia":
        return _("NVIDIA (closed driver)")
    if driver == "nouveau":
        return _("Mesa nouveau (Vulkan: NVK)")
    if driver in MESA:
        return _("Mesa") + f" ({driver})"
    return driver


def device_row(dev: Mapping[str, object]) -> tuple[str, str, str, str] | None:
    """(category, hardware, detail, state) of one device of a report."""
    kind = dev.get("kind")
    if kind not in DEVICE_KINDS or kind == "bluetooth":
        return None
    name = plain(dev.get("name")) or _("unknown device")
    ids = plain(dev.get("ids"))
    ids = ids if IDS.match(ids) else ""
    driver = plain(dev.get("driver"))
    hardware = f"{name} [{ids}]" if ids else name
    if kind == "graphics":
        return "graphics", hardware, gpu_stack(driver), WORKS if driver else BROKEN
    if kind == "fingerprint":
        note = plain(dev.get("note"))
        if driver or note == FP_OPEN:
            return (
                "fingerprint",
                hardware,
                _("open: libfprint") + (f" {driver}" if driver else ""),
                WORKS,
            )
        if note == FP_TOD:
            return "fingerprint", hardware, _("closed module (TOD) may be needed"), UNKNOWN
        return "fingerprint", hardware, _("not in the libfprint list"), UNKNOWN
    if kind == "sound" and driver == "ALSA":  # a sound card ALSA made: it has a driver
        return "sound", hardware, "ALSA", WORKS
    detail = _("driver") + f" {driver}" if driver else _("no driver")
    return str(kind), hardware, detail, WORKS if driver else BROKEN


def add_report(table: Table, machine: int, data: object) -> None:
    where = _("report") + f" {machine}"
    if not isinstance(data, dict):
        raise BadReport(_("not a JSON object"))
    if not any(k in data for k in ("devices", "secure_boot", "tpm", "memory_gib")):
        raise BadReport(_("not a vilna-hw-report report"))
    dropped = personal_fields(data)
    if dropped:
        table.problems.append(
            Problem(
                where,
                _("personal fields dropped unread")
                + ": "
                + clean(", ".join(dropped[:20]), markdown=False),
            )
        )
    devices = data.get("devices")
    devices = devices if isinstance(devices, list) else []
    if len(devices) > MAX_DEVICES:
        table.problems.append(Problem(where, _("too many devices; the rest is ignored")))
    seen_kinds: set[str] = set()
    for dev in devices[:MAX_DEVICES]:
        if not isinstance(dev, dict):
            continue
        row = device_row({k: dev.get(k) for k in KEPT_DEVICE})
        if row:
            seen_kinds.add(row[0])
            table.add(machine, *row)
    for kind in ("wifi", "graphics", "npu", "fingerprint", "camera", "sound"):
        if kind not in seen_kinds:
            table.add(machine, kind, NONE_FOUND, "", UNKNOWN)
    secure = plain(data.get("secure_boot"))
    state = {"on": WORKS, "off": BROKEN, "not available": BROKEN}.get(secure, UNKNOWN)
    table.add(machine, "secure_boot", _("Secure Boot on"), "", state)
    tpm = plain(data.get("tpm"))
    if TPM2.match(tpm):
        table.add(machine, "tpm", "TPM 2.0", "", WORKS)
    elif tpm == "none found" or tpm.startswith("TPM 1."):
        table.add(machine, "tpm", "TPM 2.0", "", BROKEN)
    else:
        table.add(machine, "tpm", "TPM 2.0", "", UNKNOWN)
    mem = data.get("memory_gib")
    if isinstance(mem, (int, float)) and not isinstance(mem, bool) and 0 < mem < 1e6:
        hardware = _("8 GB or less") if mem <= EIGHT_GB_GIB else _("more than 8 GB")
        table.add(machine, "memory", hardware, "", WORKS)
    else:
        table.add(machine, "memory", _("size unknown"), "", UNKNOWN)
    table.add(machine, "disk", _("SSD / NVMe"), _("vilna-hw-report does not list disks"), UNKNOWN)


def aggregate(paths: Sequence[Path]) -> Table:
    table = Table()
    seen: set[str] = set()
    for path in paths:
        position = table.machines + table.skipped + 1
        try:
            data = load(path)
            digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
            if digest in seen:
                table.skipped += 1
                table.problems.append(
                    Problem(_("file") + f" {position}", _("the same report twice; counted once"))
                )
                continue
            machine = table.machines + 1
            add_report(table, machine, data)
        except (BadReport, ValueError, OSError, RecursionError) as err:
            table.skipped += 1
            reason = (
                clean(err, markdown=False)
                if isinstance(err, (ValueError, BadReport))
                else _("cannot be read")
            )
            table.problems.append(Problem(_("file") + f" {position}", _("skipped") + ": " + reason))
            continue
        seen.add(digest)
        table.machines += 1
    return table


# --- output -------------------------------------------------------------------------------------


def render_markdown(table: Table) -> str:
    lines = [
        "# " + _("Hardware of the alpha testers"),
        "",
        _("{machines} machines, {skipped} reports skipped.").format(
            machines=table.machines, skipped=table.skipped
        ),
        _("Works: a driver is bound. The report cannot tell whether the device really works."),
        "",
    ]
    head = [
        _("Kind"),
        _("Hardware"),
        _("Driver / detail"),
        _("Works"),
        _("Does not work"),
        _("Unknown"),
    ]
    lines.append("| " + " | ".join(head) + " |")
    lines.append("|" + " --- |" * len(head))
    for r in table.sorted_rows():
        cells = [_(CATEGORIES[r.category]), r.hardware, r.detail or "-"]
        lines.append(
            "| "
            + " | ".join(clean(c) for c in cells)
            + f" | {r.count(WORKS)} | {r.count(BROKEN)} | {r.count(UNKNOWN)} |"
        )
    unchecked = [r for r in table.sorted_rows() if r.unchecked]
    lines += ["", "## " + _("Hardware without a check") + f" ({len(unchecked)})", ""]
    lines.append(_("Rows that work on no machine yet: nobody has seen them working."))
    lines.append("")
    for r in unchecked:
        detail = f" ({clean(r.detail)})" if r.detail else ""
        lines.append(f"- {clean(_(CATEGORIES[r.category]))}: {clean(r.hardware)}{detail}")
    return "\n".join(lines) + "\n"


def render_json(table: Table) -> str:
    rows = [
        {
            "category": r.category,
            "hardware": r.hardware,
            "detail": r.detail,
            "works": r.count(WORKS),
            "does_not_work": r.count(BROKEN),
            "unknown": r.count(UNKNOWN),
            "unchecked": r.unchecked,
        }
        for r in table.sorted_rows()
    ]
    data = {
        "version": 1,
        "machines": table.machines,
        "skipped": table.skipped,
        "rows": rows,
        "unchecked": [f"{r['category']}: {r['hardware']}" for r in rows if r["unchecked"]],
        "problems": [str(p) for p in table.problems],
    }
    return json.dumps(data, ensure_ascii=True, indent=1, sort_keys=True) + "\n"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {message}", file=sys.stderr)
        raise SystemExit(2)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _Parser(prog="hw_report_aggregate.py", description=_("Hardware coverage table"))
    parser.add_argument("reports", nargs="+", help=_("JSON reports or folders of them"))
    parser.add_argument("--format", choices=("md", "json"), default="md")
    parser.add_argument("--output", default=None)
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else list(argv))
    except SystemExit as stop:
        return int(stop.code or 0)
    paths, problems = report_paths(args.reports)
    table = aggregate(paths)
    table.problems = problems + table.problems
    for p in table.problems:
        print(p, file=sys.stderr)
    if table.machines == 0:
        print(_("no report could be read"), file=sys.stderr)
        return 1
    text = render_json(table) if args.format == "json" else render_markdown(table)
    if args.output:
        try:
            Path(args.output).write_text(text, encoding="utf-8")
        except OSError as err:
            print(f"{clean(args.output)}: {clean(err)}", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
