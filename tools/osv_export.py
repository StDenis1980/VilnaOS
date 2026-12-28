#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn a vulnerability list and VEX data into OSV records, and check the OSV schema.

    python3 tools/osv_export.py --enable --vulns findings.json --vex vilna.vex.json
    python3 tools/osv_export.py --enable --vulns findings.json --vex vilna.vex.json --out-dir osv/
    python3 tools/osv_export.py --enable --vulns findings.json --statements statuses.toml
    VILNA_OSV_EXPORT=1 python3 tools/osv_export.py --validate osv/CVE-2026-0001.json

The tool is off unless ``VILNA_OSV_EXPORT=1`` is set or ``--enable`` is given.

Inputs (nothing is read from the network, no subprocess is started):

* ``--vulns``: the vulnerability list, the JSON array printed by
  ``tools/vuln_match.py --json``. Each object needs ``id``, ``package``,
  ``ecosystem`` (``pypi`` or ``cargo``) and ``version``; ``aliases``, ``summary``
  and ``fixed_in`` (a list of versions) are used when present. A single object is
  accepted as a list of one;
* ``--vex``: an OpenVEX 0.2 document as written by ``tools/vex.py``;
* ``--statements``: the TOML status file that ``tools/vex.py`` reads
  (``docs/security/vex-statements.toml``), matched to the findings with the same
  rules (a statement ``id`` matches a finding's ``id`` or an alias, case is
  ignored; ``package``, ``ecosystem`` and ``version`` narrow a statement; the
  most specific statement wins).

``--vex`` and ``--statements`` exclude each other. Without either, every finding
is exported without a VEX status.

Output: one OSV record (schema 1.6.0) per vulnerability, as a JSON array on
stdout, or one ``<id>.json`` file per record in ``--out-dir``. Records are sorted
by id, affected entries by ecosystem, name and version. ``modified`` comes from
``SOURCE_DATE_EPOCH``, else ``--modified``, else the ``timestamp`` of the OpenVEX
document, else the clock. The same inputs give the same bytes.

How the VEX statuses are written (OSV has no status field, so the status is kept
in ``database_specific`` under the key ``vilna_vex``):

* ``affected``: the package and version are listed in ``affected``; the
  ``action_statement`` is kept;
* ``fixed``: the package is listed with a range ``introduced: <version>``,
  ``fixed: <version>`` (an empty interval: this version is fixed), and the
  version is not listed in ``versions``;
* ``under_investigation``: the package and version are listed, the status is kept;
* ``not_affected``: left out by default (counted on stderr); with
  ``--include-not-affected`` the package is listed with the status and the
  justification. A vulnerability whose every package is ``not_affected`` gives no
  record by default;
* no status: listed, with a warning (the status is not invented).

``fixed_in`` versions of a finding are written as ``fixed`` events of an
``ECOSYSTEM`` range that starts at the installed version.

``--validate FILE`` checks an OSV file (one record or an array of records)
against the schema with the built-in validator and exports nothing.

Exit code: 0 all good (warnings allowed), 1 a record breaks the OSV schema or the
VEX data contradicts itself (nothing is written), 2 the tool is off, a wrong
call, or an input that cannot be used safely (a symbolic link, a FIFO, a socket,
a device, a directory, a file over the size limit, invalid UTF-8, a NUL byte,
duplicate JSON keys, ``NaN`` or ``Infinity``, JSON nested too deeply or with too
many values, broken JSON or TOML).
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import stat
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from gettext import gettext as _
from urllib.parse import quote, unquote, urlsplit

sys.dont_write_bytecode = True

ENV_FLAG = "VILNA_OSV_EXPORT"
TRUE_VALUES = ("1", "true", "yes", "on")
SCHEMA_VERSION = "1.6.0"
TOOLING = "tools/osv_export.py"
OPENVEX_CONTEXT = "https://openvex.dev/ns/v0.2.0"

MAX_VULNS_BYTES = 16 * 1024 * 1024
MAX_VEX_BYTES = 16 * 1024 * 1024
MAX_STATEMENTS_BYTES = 1 * 1024 * 1024
MAX_VALIDATE_BYTES = 64 * 1024 * 1024
MAX_JSON_DEPTH = 64
MAX_JSON_NODES = 2_000_000
MAX_TEXT_CHARS = 65_536
MAX_ID_CHARS = 128
MAX_FINDINGS = 100_000

STATUSES = ("not_affected", "affected", "fixed", "under_investigation")
JUSTIFICATIONS = (
    "component_not_present",
    "vulnerable_code_not_present",
    "vulnerable_code_cannot_be_controlled_by_adversary",
    "vulnerable_code_not_in_execute_path",
    "inline_mitigations_already_exist",
)
OSV_ECOSYSTEMS = {"pypi": "PyPI", "cargo": "crates.io"}
PURL_SAFE = "-._~"


class InputError(Exception):
    """An input that cannot be used safely (exit code 2)."""


class UsageError(Exception):
    """A wrong call (exit code 2)."""


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def error(self, text: str) -> None:
        self.errors.append(text)

    def warning(self, text: str) -> None:
        self.warnings.append(text)


# ------------------------------------------------------------------ text

BIDI_AND_INVISIBLE = frozenset(
    [chr(c) for c in range(0x202A, 0x202F)]
    + [chr(c) for c in range(0x2066, 0x206A)]
    + ["\u200b", "\u200c", "\u200d", "\u200e", "\u200f", "\u2060", "\ufeff"]
)


def clean(text: str) -> str:
    """Text from a file, without control, BiDi or invisible characters."""
    out = []
    for ch in text:
        if ch == " ":
            out.append(ch)
        elif ch.isspace() or not ch.isprintable() or ch in BIDI_AND_INVISIBLE:
            out.append("?")
        else:
            out.append(ch)
    return "".join(out)


def label(value: object, limit: int = 80) -> str:
    """A short printable form of an untrusted value for messages."""
    text = clean(str(value))
    if len(text) > limit:
        text = text[:limit] + " (cut)"
    return repr(text)


def norm(text: str) -> str:
    return clean(text).strip().casefold()


# ------------------------------------------------------------------ safe reading


def read_regular(path: str, limit: int) -> bytes:
    """Read a regular file without following a symlink or blocking on a FIFO."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InputError(_("{path} is a symbolic link").format(path=path)) from exc
        raise InputError(
            _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror or exc)
        ) from exc
    try:
        info = os.fstat(fd)
        if stat.S_ISDIR(info.st_mode):
            raise InputError(_("{path} is a directory").format(path=path))
        if not stat.S_ISREG(info.st_mode):
            raise InputError(_("{path} is not a regular file").format(path=path))
        if info.st_size > limit:
            raise InputError(
                _("{path} is larger than {limit} bytes").format(path=path, limit=limit)
            )
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise InputError(
                    _("{path} is larger than {limit} bytes").format(path=path, limit=limit)
                )
            chunks.append(chunk)
    except OSError as exc:
        raise InputError(
            _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror or exc)
        ) from exc
    finally:
        os.close(fd)
    return b"".join(chunks)


def decode(data: bytes, path: str) -> str:
    if b"\x00" in data:
        raise InputError(_("{path} contains a NUL byte").format(path=path))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(
            _("{path} is not UTF-8 (byte {pos})").format(path=path, pos=exc.start)
        ) from exc
    if text.startswith("\ufeff"):
        text = text[1:]
    return text


def json_depth(text: str) -> int:
    """The deepest bracket nesting in JSON text, counted without recursion."""
    depth = deepest = 0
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
            deepest = max(deepest, depth)
        elif ch in "]}":
            depth -= 1
    return deepest


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise InputError(_("duplicate JSON key {key}").format(key=label(key)))
        result[key] = value
    return result


def _no_constants(name: str) -> object:
    raise InputError(_("JSON contains {name}, which is not allowed").format(name=name))


def count_nodes(data: object) -> int:
    """Number of JSON values, counted without recursion."""
    count = 0
    stack = [data]
    while stack:
        item = stack.pop()
        count += 1
        if count > MAX_JSON_NODES:
            return count
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return count


def parse_json(text: str, path: str) -> object:
    if json_depth(text) > MAX_JSON_DEPTH:
        raise InputError(
            _("{path}: JSON is nested deeper than {n} levels").format(path=path, n=MAX_JSON_DEPTH)
        )
    try:
        data = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constants)
    except InputError:
        raise
    except json.JSONDecodeError as exc:
        raise InputError(
            _("{path}: not valid JSON (line {line}, column {col})").format(
                path=path, line=exc.lineno, col=exc.colno
            )
        ) from exc
    except RecursionError as exc:
        raise InputError(_("{path}: JSON is nested too deeply").format(path=path)) from exc
    except ValueError as exc:
        raise InputError(_("{path}: JSON number is too long").format(path=path)) from exc
    if count_nodes(data) > MAX_JSON_NODES:
        raise InputError(
            _("{path}: JSON has more than {n} values").format(path=path, n=MAX_JSON_NODES)
        )
    return data


def load_json(path: str, limit: int) -> object:
    return parse_json(decode(read_regular(path, limit), path), path)


def load_toml(path: str, limit: int) -> dict:
    text = decode(read_regular(path, limit), path)
    try:
        return tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError, ValueError) as exc:
        raise InputError(
            _("{path}: not valid TOML ({reason})").format(path=path, reason=clean(str(exc)))
        ) from exc


# ------------------------------------------------------------------ OSV schema validator

ID_RE = re.compile(r"^[A-Za-z0-9:_.-]+$")
PREFIX_RE = re.compile(
    r"^(x_|(ASB-A|PUB-A|ALPINE|ALSA|ALBA|ALEA|AZL|BELL|BIT|BREW|CGA|CLEANSTART|CLSA|CURL|CVE|"
    r"DEBIAN|DHI|DRUPAL|DSA|DLA|ELA|DTSA|ECHO|EEF|FreeBSD|GCVE|GHSA|GO|GRADLE|GSD|HSEC|JLSEC|"
    r"KUBE|LBSEC|LSN|MAL|MINI|MGASA|OESA|OSEC|OSV|openSUSE-SU|PHSA|PSF|PYSEC|RHBA|RHEA|RHLW|"
    r"RHSA|RLSA|RXSA|RPI|RSEC|ROOT|RUSTSEC|SUSE-[SRFO]U|UBUNTU|USN|V8|VCPKG)-)"
)
TIMESTAMP_RE = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(\.[0-9]+)?Z$"
)
SEMVER_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
ECOSYSTEMS = frozenset(
    {
        "AlmaLinux", "Alpaquita", "Alpine", "Android", "Azure Linux",
        "BellSoft Hardened Containers", "Bioconductor", "Bitnami", "Chainguard",
        "CleanStart", "ConanCenter", "CRAN", "crates.io", "Debian",
        "Docker Hardened Images", "Echo", "FreeBSD", "GHC", "GitHub Actions", "Go",
        "Hackage", "Hex", "Homebrew", "Julia", "Kubernetes", "Liberica JDK",
        "Liberica NIK", "Linux", "Mageia", "Maven", "MinimOS", "npm", "NuGet", "opam",
        "openEuler", "openSUSE", "OSS-Fuzz", "Packagist", "Photon OS", "Pub", "PyPI",
        "Raspberry Pi OS", "Red Hat", "Red Hat Lightwell", "Rocky Linux", "Root",
        "RubyGems", "SUSE", "SwiftURL", "TuxCare", "Ubuntu", "vcpkg", "VSCode", "Wolfi",
        "WordPress", "GIT",
    }
)  # fmt: skip
SEVERITY_TYPES = ("CVSS_V2", "CVSS_V3", "CVSS_V4", "Ubuntu")
SEVERITY_SOURCES = ("NVD", "CNA", "SELF")
CVSS_PATTERNS = {
    "CVSS_V2": re.compile(
        r"^((AV:[NAL]|AC:[LMH]|Au:[MSN]|[CIA]:[NPC]|E:(U|POC|F|H|ND)|RL:(OF|TF|W|U|ND)|"
        r"RC:(UC|UR|C|ND)|CDP:(N|L|LM|MH|H|ND)|TD:(N|L|M|H|ND)|[CIA]R:(L|M|H|ND))/)*"
        r"(AV:[NAL]|AC:[LMH]|Au:[MSN]|[CIA]:[NPC]|E:(U|POC|F|H|ND)|RL:(OF|TF|W|U|ND)|"
        r"RC:(UC|UR|C|ND)|CDP:(N|L|LM|MH|H|ND)|TD:(N|L|M|H|ND)|[CIA]R:(L|M|H|ND))$"
    ),
    "CVSS_V3": re.compile(
        r"^CVSS:3[.][01]/((AV:[NALP]|AC:[LH]|PR:[NLH]|UI:[NR]|S:[UC]|[CIA]:[NLH]|E:[XUPFH]|"
        r"RL:[XOTWU]|RC:[XURC]|[CIA]R:[XLMH]|MAV:[XNALP]|MAC:[XLH]|MPR:[XNLH]|MUI:[XNR]|"
        r"MS:[XUC]|M[CIA]:[XNLH])/)*(AV:[NALP]|AC:[LH]|PR:[NLH]|UI:[NR]|S:[UC]|[CIA]:[NLH]|"
        r"E:[XUPFH]|RL:[XOTWU]|RC:[XURC]|[CIA]R:[XLMH]|MAV:[XNALP]|MAC:[XLH]|MPR:[XNLH]|"
        r"MUI:[XNR]|MS:[XUC]|M[CIA]:[XNLH])$"
    ),
    "CVSS_V4": re.compile(
        r"^CVSS:4[.]0/AV:[NALP]/AC:[LH]/AT:[NP]/PR:[NLH]/UI:[NPA]/VC:[HLN]/VI:[HLN]/VA:[HLN]/"
        r"SC:[HLN]/SI:[HLN]/SA:[HLN](/E:[XAPU])?(/CR:[XHML])?(/IR:[XHML])?(/AR:[XHML])?"
        r"(/MAV:[XNALP])?(/MAC:[XLH])?(/MAT:[XNP])?(/MPR:[XNLH])?(/MUI:[XNPA])?(/MVC:[XNLH])?"
        r"(/MVI:[XNLH])?(/MVA:[XNLH])?(/MSC:[XNLH])?(/MSI:[XNLHS])?(/MSA:[XNLHS])?(/S:[XNP])?"
        r"(/AU:[XNY])?(/R:[XAUI])?(/V:[XDC])?(/RE:[XLMH])?(/U:(X|Clear|Green|Amber|Red))?$"
    ),
}
UBUNTU_SCORES = ("negligible", "low", "medium", "high", "critical")
RANGE_TYPES = ("GIT", "SEMVER", "ECOSYSTEM")
EVENT_KEYS = ("introduced", "fixed", "last_affected", "limit")
GIT_EVENT_RE = re.compile(r"^(0|[a-f0-9]{40}|[a-f0-9]{64})$")
REFERENCE_TYPES = (
    "ADVISORY", "ARTICLE", "DETECTION", "DISCUSSION", "REPORT", "FIX", "INTRODUCED",
    "GIT", "PACKAGE", "EVIDENCE", "WEB",
)  # fmt: skip
CREDIT_TYPES = (
    "FINDER", "REPORTER", "ANALYST", "COORDINATOR", "REMEDIATION_DEVELOPER",
    "REMEDIATION_REVIEWER", "REMEDIATION_VERIFIER", "TOOL", "SPONSOR", "OTHER",
)  # fmt: skip
SAFE_URL_SCHEMES = ("https", "http")
TOP_FIELDS = frozenset(
    {
        "schema_version", "id", "modified", "published", "withdrawn", "aliases", "related",
        "upstream", "summary", "details", "severity", "affected", "references", "credits",
        "database_specific",
    }
)  # fmt: skip
AFFECTED_FIELDS = frozenset(
    {"package", "severity", "ranges", "versions", "ecosystem_specific", "database_specific"}
)
RANGE_FIELDS = frozenset({"type", "repo", "events", "database_specific"})


def valid_timestamp(value: object) -> bool:
    """RFC 3339 date-time in UTC ending in Z, with a real calendar date."""
    if not isinstance(value, str):
        return False
    match = TIMESTAMP_RE.match(value)
    if not match:
        return False
    year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
    try:
        datetime(year, month, day, hour, minute, second, tzinfo=UTC)
    except ValueError:
        return False
    return True


def safe_url(value: object) -> bool:
    """An absolute http or https URL without spaces or control characters."""
    if not isinstance(value, str) or not value or len(value) > 4096:
        return False
    if any(ch.isspace() or not ch.isprintable() for ch in value):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme.lower() in SAFE_URL_SCHEMES and bool(parts.netloc)


def safe_contact(value: str) -> bool:
    if not value or len(value) > 4096 or any(ch.isspace() or not ch.isprintable() for ch in value):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    scheme = parts.scheme.lower()
    if scheme == "mailto":
        return bool(parts.path) and "@" in parts.path
    return scheme in SAFE_URL_SCHEMES and bool(parts.netloc)


def _is_str_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


class Validator:
    """Checks one OSV record; collects errors and warnings with a path."""

    def __init__(self, where: str) -> None:
        self.where = where
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def err(self, path: str, text: str) -> None:
        self.errors.append(f"{self.where}: {path}: {text}")

    def warn(self, path: str, text: str) -> None:
        self.warnings.append(f"{self.where}: {path}: {text}")

    def check(self, record: object) -> None:
        if not isinstance(record, dict):
            self.err("$", _("record is not an object"))
            return
        for key in sorted(set(record) - TOP_FIELDS):
            self.warn(label(key), _("unknown top-level field"))
        for key in ("id", "modified"):
            if key not in record:
                self.err(key, _("required field is missing"))
        if "id" in record:
            self.check_id(record["id"], "id", home=True)
        if "modified" in record and not valid_timestamp(record["modified"]):
            self.err("modified", _("not an RFC 3339 UTC timestamp ending in Z"))
        version = record.get("schema_version")
        if "schema_version" not in record:
            self.err("schema_version", _("required for schema versions above 1.0.0"))
        elif not isinstance(version, str) or not SEMVER_RE.match(version):
            self.err("schema_version", _("not a SemVer version without a leading v"))
        elif version.split(".")[0] != "1":
            self.warn(
                "schema_version", _("major version {v} is not known").format(v=label(version))
            )
        for key in ("published", "withdrawn"):
            if key in record and not valid_timestamp(record[key]):
                self.err(key, _("not an RFC 3339 UTC timestamp ending in Z"))
        for key in ("aliases", "related", "upstream"):
            if key in record and record[key] is not None:
                self.check_id_list(record[key], key)
        for key in ("summary", "details"):
            if key in record and not isinstance(record[key], str):
                self.err(key, _("must be a string"))
        if isinstance(record.get("summary"), str) and len(record["summary"]) > 16 * 1024:
            self.warn("summary", _("longer than 16 KiB"))
        if "severity" in record and record["severity"] is not None:
            self.check_severity(record["severity"], "severity")
        if "affected" in record and record["affected"] is not None:
            self.check_affected(record["affected"], "severity" in record)
        if "references" in record and record["references"] is not None:
            self.check_references(record["references"])
        if "credits" in record:
            self.check_credits(record["credits"])
        if "database_specific" in record and not isinstance(record["database_specific"], dict):
            self.err("database_specific", _("must be an object"))

    def check_id(self, value: object, path: str, *, home: bool) -> None:
        if not isinstance(value, str) or not value:
            self.err(path, _("must be a non-empty string"))
            return
        if len(value) > MAX_ID_CHARS or not ID_RE.match(value):
            self.err(
                path,
                _("{v} uses characters not allowed in an identifier").format(v=label(value)),
            )
            return
        if home and not PREFIX_RE.match(value):
            self.err(path, _("{v} has no known home database prefix").format(v=label(value)))

    def check_id_list(self, value: object, path: str) -> None:
        if not isinstance(value, list):
            self.err(path, _("must be an array"))
            return
        seen: set[str] = set()
        for index, item in enumerate(value):
            self.check_id(item, f"{path}[{index}]", home=False)
            if isinstance(item, str):
                if item in seen:
                    self.warn(f"{path}[{index}]", _("{v} is repeated").format(v=label(item)))
                seen.add(item)

    def check_severity(self, value: object, path: str) -> None:
        if not isinstance(value, list):
            self.err(path, _("must be an array"))
            return
        for index, item in enumerate(value):
            here = f"{path}[{index}]"
            if not isinstance(item, dict):
                self.err(here, _("must be an object"))
                continue
            kind = item.get("type")
            score = item.get("score")
            if kind not in SEVERITY_TYPES:
                self.err(here + ".type", _("{v} is not a severity type").format(v=label(kind)))
            if not isinstance(score, str) or not score:
                self.err(here + ".score", _("must be a non-empty string"))
            elif kind in CVSS_PATTERNS and not CVSS_PATTERNS[kind].match(score):
                self.err(here + ".score", _("not a valid {k} vector").format(k=kind))
            elif kind == "Ubuntu" and score not in UBUNTU_SCORES:
                self.err(here + ".score", _("not an Ubuntu priority"))
            if "source" in item and item["source"] not in SEVERITY_SOURCES:
                self.err(here + ".source", _("must be NVD, CNA or SELF"))

    def check_affected(self, value: object, top_severity: bool) -> None:
        if not isinstance(value, list):
            self.err("affected", _("must be an array"))
            return
        for index, item in enumerate(value):
            here = f"affected[{index}]"
            if not isinstance(item, dict):
                self.err(here, _("must be an object"))
                continue
            for key in sorted(set(item) - AFFECTED_FIELDS):
                self.warn(f"{here}.{label(key)}", _("unknown field"))
            package = item.get("package")
            ranges = item.get("ranges")
            if package is None and not ranges:
                self.err(here, _("needs a package or ranges"))
            if package is not None:
                self.check_package(package, here + ".package")
            if "severity" in item and item["severity"] is not None:
                if top_severity:
                    self.err(here + ".severity", _("not allowed when the record has severity"))
                else:
                    self.check_severity(item["severity"], here + ".severity")
            if ranges is not None:
                if not isinstance(ranges, list):
                    self.err(here + ".ranges", _("must be an array"))
                else:
                    for number, rng in enumerate(ranges):
                        self.check_range(rng, f"{here}.ranges[{number}]")
            if "versions" in item and not _is_str_list(item["versions"]):
                self.err(here + ".versions", _("must be an array of strings"))
            for key in ("ecosystem_specific", "database_specific"):
                if key in item and not isinstance(item[key], dict):
                    self.err(f"{here}.{key}", _("must be an object"))

    def check_package(self, package: object, path: str) -> None:
        if not isinstance(package, dict):
            self.err(path, _("must be an object"))
            return
        for key in ("ecosystem", "name"):
            if key not in package:
                self.err(f"{path}.{key}", _("required field is missing"))
            elif not isinstance(package[key], str) or not package[key]:
                self.err(f"{path}.{key}", _("must be a non-empty string"))
        ecosystem = package.get("ecosystem")
        if isinstance(ecosystem, str) and ecosystem:
            base, _sep, suffix = ecosystem.partition(":")
            if base not in ECOSYSTEMS or (_sep and not suffix):
                self.warn(
                    f"{path}.ecosystem",
                    _("{v} is not a known ecosystem").format(v=label(ecosystem)),
                )
        if "purl" in package:
            purl = package["purl"]
            if not isinstance(purl, str) or not purl.startswith("pkg:"):
                self.err(f"{path}.purl", _("must be a package URL starting with pkg:"))

    def check_range(self, rng: object, path: str) -> None:
        if not isinstance(rng, dict):
            self.err(path, _("must be an object"))
            return
        for key in sorted(set(rng) - RANGE_FIELDS):
            self.warn(f"{path}.{label(key)}", _("unknown field"))
        kind = rng.get("type")
        if "type" not in rng:
            self.err(path + ".type", _("required field is missing"))
        elif kind not in RANGE_TYPES:
            self.err(path + ".type", _("{v} is not GIT, SEMVER or ECOSYSTEM").format(v=label(kind)))
        if kind == "GIT":
            repo = rng.get("repo")
            if not isinstance(repo, str) or not repo:
                self.err(path + ".repo", _("a GIT range needs a repo"))
            elif not safe_url(repo) and not repo.startswith(("git@", "git://", "ssh://")):
                self.err(path + ".repo", _("repo is not a safe URL"))
        elif "repo" in rng and not isinstance(rng["repo"], str):
            self.err(path + ".repo", _("must be a string"))
        events = rng.get("events")
        if not isinstance(events, list) or not events:
            self.err(path + ".events", _("must be a non-empty array"))
            return
        kinds: list[str] = []
        for number, event in enumerate(events):
            here = f"{path}.events[{number}]"
            if not isinstance(event, dict) or len(event) != 1:
                self.err(
                    here,
                    _("an event has exactly one of introduced, fixed, last_affected, limit"),
                )
                continue
            key, value = next(iter(event.items()))
            if key not in EVENT_KEYS:
                self.err(here, _("{v} is not an event type").format(v=label(key)))
                continue
            kinds.append(key)
            if not isinstance(value, str) or not value:
                self.err(f"{here}.{key}", _("must be a non-empty string"))
            elif kind == "GIT" and not GIT_EVENT_RE.match(value):
                self.err(f"{here}.{key}", _("a GIT event is 0 or a full commit hash"))
        if "introduced" not in kinds:
            self.err(path + ".events", _("no introduced event"))
        if "fixed" in kinds and "last_affected" in kinds:
            self.err(path + ".events", _("fixed and last_affected cannot be used together"))
        if "database_specific" in rng and not isinstance(rng["database_specific"], dict):
            self.err(path + ".database_specific", _("must be an object"))

    def check_references(self, value: object) -> None:
        if not isinstance(value, list):
            self.err("references", _("must be an array"))
            return
        for index, item in enumerate(value):
            here = f"references[{index}]"
            if not isinstance(item, dict):
                self.err(here, _("must be an object"))
                continue
            if item.get("type") not in REFERENCE_TYPES:
                self.err(
                    here + ".type",
                    _("{v} is not a reference type").format(v=label(item.get("type"))),
                )
            if "url" not in item:
                self.err(here + ".url", _("required field is missing"))
            elif not safe_url(item["url"]):
                self.err(
                    here + ".url",
                    _("{v} is not an http or https URL").format(v=label(item["url"])),
                )

    def check_credits(self, value: object) -> None:
        if not isinstance(value, list):
            self.err("credits", _("must be an array"))
            return
        for index, item in enumerate(value):
            here = f"credits[{index}]"
            if not isinstance(item, dict):
                self.err(here, _("must be an object"))
                continue
            if not isinstance(item.get("name"), str) or not item.get("name"):
                self.err(here + ".name", _("must be a non-empty string"))
            if "type" in item and item["type"] not in CREDIT_TYPES:
                self.err(
                    here + ".type", _("{v} is not a credit type").format(v=label(item["type"]))
                )
            if "contact" in item:
                contact = item["contact"]
                if not _is_str_list(contact):
                    self.err(here + ".contact", _("must be an array of strings"))
                else:
                    for number, entry in enumerate(contact):
                        if not safe_contact(entry):
                            self.err(
                                f"{here}.contact[{number}]",
                                _("{v} is not an http, https or mailto URI").format(v=label(entry)),
                            )


def validate_osv(data: object, where: str) -> tuple[list[str], list[str], int]:
    """Validate one record or an array of records. Returns (errors, warnings, count)."""
    records = data if isinstance(data, list) else [data]
    errors: list[str] = []
    warnings: list[str] = []
    seen: dict[str, int] = {}
    for index, record in enumerate(records):
        name = f"{where}[{index}]" if isinstance(data, list) else where
        if isinstance(record, dict) and isinstance(record.get("id"), str):
            name = f"{name} ({label(record['id'])})"
            if record["id"] in seen:
                errors.append(f"{name}: id is repeated (first at record {seen[record['id']]})")
            else:
                seen[record["id"]] = index
        checker = Validator(name)
        checker.check(record)
        errors.extend(checker.errors)
        warnings.extend(checker.warnings)
    return errors, warnings, len(records)


# ------------------------------------------------------------------ the vulnerability list


@dataclass
class Finding:
    ecosystem: str
    package: str
    version: str
    ident: str
    aliases: tuple[str, ...]
    fixed_in: tuple[str, ...]
    summary: str
    index: int


BAD = object()


def text_field(value: object) -> object:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > MAX_TEXT_CHARS:
        return BAD
    return clean(value).strip()


def str_items(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [
        clean(x).strip()
        for x in value
        if isinstance(x, str) and len(x) <= MAX_TEXT_CHARS and clean(x).strip()
    ]


def parse_findings(data: object, path: str, report: Report) -> list[Finding]:
    items = data if isinstance(data, list) else [data]
    if len(items) > MAX_FINDINGS:
        raise InputError(_("{path}: more than {n} findings").format(path=path, n=MAX_FINDINGS))
    findings: list[Finding] = []
    for number, item in enumerate(items, 1):
        where = f"{path}: finding {number}"
        if not isinstance(item, dict):
            report.error(f"{where}: not an object")
            continue
        values = {
            key: text_field(item.get(key)) for key in ("id", "package", "ecosystem", "version")
        }
        bad = [key for key, value in values.items() if value is BAD]
        if bad:
            report.error(f"{where}: {', '.join(bad)} is not a string or is too long")
            continue
        missing = [key for key, value in values.items() if not value]
        if missing:
            report.error(f"{where}: no {', '.join(missing)}")
            continue
        ecosystem = OSV_ECOSYSTEMS.get(str(values["ecosystem"]).casefold())
        if ecosystem is None:
            report.error(f"{where}: ecosystem {label(values['ecosystem'])} is not pypi or cargo")
            continue
        summary = text_field(item.get("summary"))
        findings.append(
            Finding(
                ecosystem,
                str(values["package"]),
                str(values["version"]),
                str(values["id"]),
                tuple(str_items(item.get("aliases"))),
                tuple(str_items(item.get("fixed_in"))),
                str(summary) if summary is not BAD else "",
                number,
            )
        )
    return findings


# ------------------------------------------------------------------ VEX statuses


@dataclass(frozen=True)
class Status:
    status: str
    justification: str = ""
    action_statement: str = ""
    impact_statement: str = ""
    status_notes: str = ""

    def key(self) -> tuple[str, ...]:
        return (
            self.status,
            self.justification,
            self.action_statement,
            self.impact_statement,
            self.status_notes,
        )

    def as_dict(self) -> dict:
        out: dict = {"status": self.status}
        for key in ("justification", "action_statement", "impact_statement", "status_notes"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        return out


def status_from(obj: Mapping, where: str, report: Report) -> Status | None:
    """A VEX status with the OpenVEX rules that tools/vex.py applies."""
    values: dict[str, str] = {}
    for key in ("status", "justification", "action_statement", "impact_statement", "status_notes"):
        value = text_field(obj.get(key))
        if value is BAD:
            report.error(f"{where}: {key} is not a string or is too long")
            return None
        values[key] = str(value)
    status = values["status"]
    if status not in STATUSES:
        report.error(f"{where}: status {label(status)} is not one of {', '.join(STATUSES)}")
        return None
    if status == "not_affected":
        if values["justification"] not in JUSTIFICATIONS:
            report.error(f"{where}: not_affected requires a valid justification")
            return None
    elif values["justification"]:
        report.error(f"{where}: justification is only valid when status is not_affected")
        return None
    if status == "affected":
        if not values["action_statement"]:
            report.error(f"{where}: affected requires an action_statement")
            return None
    elif values["action_statement"]:
        report.error(f"{where}: action_statement is only valid when status is affected")
        return None
    return Status(**values)


def norm_package(ecosystem: str, name: str) -> str:
    text = name.strip().casefold()
    if ecosystem == "PyPI":
        text = re.sub(r"[-_.]+", "-", text)
    return text


def parse_purl(purl: str) -> tuple[str, str, str] | None:
    """(ecosystem, name, version) of a pkg:pypi or pkg:cargo purl, else None."""
    if not purl.startswith("pkg:") or len(purl) > 4096:
        return None
    body = purl[4:].split("#", 1)[0].split("?", 1)[0]
    if "/" not in body:
        return None
    typ, rest = body.split("/", 1)
    ecosystem = {"pypi": "PyPI", "cargo": "crates.io"}.get(typ.casefold())
    if ecosystem is None:
        return None
    version = ""
    if "@" in rest:
        rest, version = rest.rsplit("@", 1)
    return ecosystem, unquote(rest), unquote(version)


@dataclass
class VexStatement:
    ids: set[str]
    products: list[tuple[str, str, str] | None]
    status: Status
    number: int


def load_openvex(data: object, path: str, report: Report) -> tuple[list[VexStatement], str]:
    if not isinstance(data, dict):
        raise InputError(_("{path}: an OpenVEX document is a JSON object").format(path=path))
    if data.get("@context") != OPENVEX_CONTEXT:
        report.error(f"{path}: @context is not {OPENVEX_CONTEXT}")
    timestamp = data.get("timestamp")
    stamp = timestamp if isinstance(timestamp, str) and valid_timestamp(timestamp) else ""
    raw = data.get("statements")
    if not isinstance(raw, list):
        raise InputError(_("{path}: statements is not an array").format(path=path))
    statements: list[VexStatement] = []
    for number, item in enumerate(raw, 1):
        where = f"{path}: statement {number}"
        if not isinstance(item, dict):
            report.error(f"{where}: not an object")
            continue
        vuln = item.get("vulnerability")
        ids: set[str] = set()
        if isinstance(vuln, str):
            ids.add(norm(vuln))
        elif isinstance(vuln, dict):
            for key in ("name", "@id"):
                if isinstance(vuln.get(key), str) and len(vuln[key]) <= MAX_TEXT_CHARS:
                    ids.add(norm(vuln[key]))
            ids.update(norm(a) for a in str_items(vuln.get("aliases")))
        ids.discard("")
        if not ids:
            report.error(f"{where}: vulnerability has no name")
            continue
        products = item.get("products")
        if not isinstance(products, list) or not products:
            report.error(f"{where}: products is missing")
            continue
        raw_products: list[str] = []
        for product in products:
            if isinstance(product, str):
                raw_products.append(product)
            elif isinstance(product, dict):
                if isinstance(product.get("@id"), str):
                    raw_products.append(product["@id"])
                subs = product.get("subcomponents")
                if isinstance(subs, list):
                    for sub in subs:
                        if isinstance(sub, dict) and isinstance(sub.get("@id"), str):
                            raw_products.append(sub["@id"])
                        elif isinstance(sub, str):
                            raw_products.append(sub)
        status = status_from(item, where, report)
        if status is None:
            continue
        statements.append(VexStatement(ids, [parse_purl(p) for p in raw_products], status, number))
    return statements, stamp


def product_matches(parsed: tuple[str, str, str] | None, item: Finding) -> bool:
    if parsed is None:
        return False
    ecosystem, name, version = parsed
    if ecosystem != item.ecosystem:
        return False
    if norm_package(ecosystem, name) != norm_package(ecosystem, item.package):
        return False
    return not version or version == item.version


def resolve_openvex(
    findings: Sequence[Finding], statements: Sequence[VexStatement], path: str, report: Report
) -> dict[int, Status]:
    result: dict[int, Status] = {}
    used: set[int] = set()
    for item in findings:
        ids = {norm(item.ident), *(norm(a) for a in item.aliases)}
        hits = [
            statement
            for statement in statements
            if ids & statement.ids and any(product_matches(p, item) for p in statement.products)
        ]
        if not hits:
            report.warning(
                f"finding {item.index}: {item.ident} {item.package} "
                f"{item.version} has no VEX status"
            )
            continue
        if len({statement.status.key() for statement in hits}) > 1:
            names = ", ".join(sorted({statement.status.status for statement in hits}))
            report.error(
                f"{path}: {item.ident} {item.package} {item.version} has two statuses ({names})"
            )
            continue
        used.update(statement.number for statement in hits)
        result[item.index] = hits[0].status
    for statement in statements:
        if statement.number not in used:
            report.warning(f"{path}: statement {statement.number} matches no finding")
    return result


@dataclass
class TomlStatement:
    ident: str
    package: str
    ecosystem: str
    version: str
    status: Status
    number: int

    def specificity(self) -> int:
        return (
            (1 if self.package else 0) + (1 if self.ecosystem else 0) + (1 if self.version else 0)
        )


def load_statements_toml(data: dict, path: str, report: Report) -> list[TomlStatement]:
    raw = data.get("statement", [])
    if raw is None:
        raw = []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        raise InputError(_("{path}: statement must be an array of tables").format(path=path))
    result: list[TomlStatement] = []
    for number, item in enumerate(raw, 1):
        where = f"{path}: statement {number}"
        if not isinstance(item, dict):
            report.error(f"{where}: not a table")
            continue
        ident = text_field(item.get("id"))
        if ident is BAD or not ident:
            report.error(f"{where}: no id")
            continue
        where = f"{path}: {ident}"
        fields = {k: text_field(item.get(k)) for k in ("package", "ecosystem", "version")}
        if any(v is BAD for v in fields.values()):
            report.error(f"{where}: package, ecosystem or version is not a string")
            continue
        ecosystem = ""
        if fields["ecosystem"]:
            ecosystem = OSV_ECOSYSTEMS.get(str(fields["ecosystem"]).casefold(), "")
            if not ecosystem:
                report.error(
                    f"{where}: ecosystem {label(fields['ecosystem'])} is not pypi or cargo"
                )
                continue
        status = status_from(item, where, report)
        if status is None:
            continue
        result.append(
            TomlStatement(
                str(ident),
                str(fields["package"]),
                ecosystem,
                str(fields["version"]),
                status,
                number,
            )
        )
    return result


def resolve_toml(
    findings: Sequence[Finding], statements: Sequence[TomlStatement], path: str, report: Report
) -> dict[int, Status]:
    result: dict[int, Status] = {}
    used: set[int] = set()
    for item in findings:
        ids = {norm(item.ident), *(norm(a) for a in item.aliases)}
        found = []
        for statement in statements:
            if norm(statement.ident) not in ids:
                continue
            if statement.package and norm_package(
                item.ecosystem, statement.package
            ) != norm_package(item.ecosystem, item.package):
                continue
            if statement.ecosystem and statement.ecosystem != item.ecosystem:
                continue
            if statement.version and statement.version != item.version:
                continue
            found.append(statement)
        if not found:
            report.warning(
                f"finding {item.index}: {item.ident} {item.package} "
                f"{item.version} has no VEX status"
            )
            continue
        best = max(s.specificity() for s in found)
        top = [s for s in found if s.specificity() == best]
        if len({s.status.key() for s in top}) > 1:
            names = ", ".join(sorted({s.status.status for s in top}))
            report.error(f"{path}: {item.ident} has two statuses ({names})")
            continue
        used.update(s.number for s in found)
        result[item.index] = top[0].status
    for statement in statements:
        if statement.number not in used:
            report.warning(f"{path}: {statement.ident} has a status but was not found")
    return result


# ------------------------------------------------------------------ export


def vuln_name(ident: str, aliases: Sequence[str]) -> str:
    for candidate in (ident, *aliases):
        if candidate.upper().startswith("CVE-"):
            return candidate
    return ident


def modified_time(
    modified_arg: str | None, environ: Mapping[str, str], vex_stamp: str, now: datetime
) -> str:
    epoch = environ.get("SOURCE_DATE_EPOCH", "").strip()
    if epoch:
        try:
            moment = datetime.fromtimestamp(int(epoch), tz=UTC)
        except (ValueError, OverflowError, OSError) as err:
            raise UsageError(
                _("SOURCE_DATE_EPOCH={v} is not a Unix time").format(v=label(epoch))
            ) from err
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    if modified_arg is not None:
        if not valid_timestamp(modified_arg) or "." in modified_arg:
            raise UsageError(
                _("--modified {v} must look like 2026-12-25T10:00:00Z").format(
                    v=label(modified_arg)
                )
            )
        return modified_arg
    if vex_stamp and "." not in vex_stamp:
        return vex_stamp
    return now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def same_status(a: Status | None, b: Status | None) -> bool:
    if a is None or b is None:
        return a is b
    return a.key() == b.key()


def export(
    findings: Sequence[Finding],
    statuses: Mapping[int, Status],
    modified: str,
    include_not_affected: bool,
    report: Report,
) -> list[dict]:
    groups: dict[str, list[Finding]] = {}
    names: dict[str, str] = {}
    for item in findings:
        name = vuln_name(item.ident, item.aliases)
        key = norm(name)
        groups.setdefault(key, []).append(item)
        names.setdefault(key, name)
    records: list[dict] = []
    skipped_total = 0
    for key in sorted(groups):
        items = groups[key]
        name = names[key]
        if len(name) > MAX_ID_CHARS or not ID_RE.match(name) or not PREFIX_RE.match(name):
            report.error(f"{label(name)}: cannot be an OSV id (characters or home database prefix)")
            continue
        alias_map: dict[str, str] = {}
        summaries: list[str] = []
        for item in items:
            for text in (item.ident, *item.aliases):
                if norm(text) != norm(name):
                    alias_map.setdefault(norm(text), text)
            if item.summary:
                summaries.append(item.summary)
        entries: dict[tuple[str, str, str], dict] = {}
        omitted: list[dict] = []
        for item in sorted(items, key=lambda m: (m.ecosystem, norm(m.package), m.version)):
            status = statuses.get(item.index)
            purl_key = (item.ecosystem, norm_package(item.ecosystem, item.package), item.version)
            if status is not None and status.status == "not_affected" and not include_not_affected:
                skipped_total += 1
                omitted.append(
                    {
                        "ecosystem": item.ecosystem,
                        "name": item.package,
                        "version": item.version,
                        **status.as_dict(),
                    }
                )
                continue
            entry = entries.get(purl_key)
            if entry is None:
                typ = "pypi" if item.ecosystem == "PyPI" else "cargo"
                entry = {
                    "package": {
                        "ecosystem": item.ecosystem,
                        "name": item.package,
                        "purl": f"pkg:{typ}/{quote(item.package, safe=PURL_SAFE)}",
                    },
                    "versions": [],
                    "fixed": [],
                    "status": status,
                    "fixed_here": False,
                }
                entries[purl_key] = entry
            elif not same_status(entry["status"], status):
                report.error(f"{name}: {item.package} {item.version} has conflicting statuses")
            if status is not None and status.status == "fixed":
                entry["fixed_here"] = True
            else:
                if item.version not in entry["versions"]:
                    entry["versions"].append(item.version)
                for fix in item.fixed_in:
                    if fix not in entry["fixed"]:
                        entry["fixed"].append(fix)
        affected: list[dict] = []
        for purl_key in sorted(entries):
            entry = entries[purl_key]
            status = entry["status"]
            out: dict = {"package": entry["package"]}
            if entry["fixed_here"] and not entry["versions"]:
                version = purl_key[2]
                out["ranges"] = [
                    {"type": "ECOSYSTEM", "events": [{"introduced": version}, {"fixed": version}]}
                ]
            else:
                versions = sorted(entry["versions"])
                out["versions"] = versions
                if entry["fixed"]:
                    out["ranges"] = [
                        {
                            "type": "ECOSYSTEM",
                            "events": [
                                {"introduced": version},
                                *({"fixed": fix} for fix in sorted(entry["fixed"])),
                            ],
                        }
                        for version in versions
                    ]
            if status is not None:
                out["database_specific"] = {"vilna_vex": status.as_dict()}
            affected.append(out)
        if not affected:
            report.notes.append(f"{name}: every package is not_affected, no record written")
            continue
        record: dict = {"schema_version": SCHEMA_VERSION, "id": name, "modified": modified}
        aliases = []
        for alias in alias_map.values():
            if len(alias) <= MAX_ID_CHARS and ID_RE.match(alias):
                aliases.append(alias)
            else:
                report.warning(
                    f"{name}: alias {label(alias)} cannot be an OSV identifier, left out"
                )
        aliases.sort(key=lambda text: (norm(text), text))
        if aliases:
            record["aliases"] = aliases
        unique = list(dict.fromkeys(summaries))
        if len(unique) == 1:
            record["summary"] = unique[0]
        elif len(unique) > 1:
            report.warning(f"{name}: summaries disagree, summary left out")
        record["affected"] = affected
        database: dict = {"vilna_tooling": TOOLING}
        if omitted:
            database["vilna_not_affected"] = omitted
        record["database_specific"] = database
        records.append(record)
    if skipped_total:
        report.notes.append(
            f"{skipped_total} not_affected package entries left out (use --include-not-affected)"
        )
    records.sort(key=lambda r: (norm(r["id"]), r["id"]))
    return records


def render(records: Sequence[dict]) -> str:
    return json.dumps(list(records), indent=2, ensure_ascii=True) + "\n"


def render_one(record: dict) -> str:
    return json.dumps(record, indent=2, ensure_ascii=True) + "\n"


# ------------------------------------------------------------------ output


def check_out_dir(path: str) -> None:
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise InputError(
            _("cannot use {path}: {reason}").format(path=path, reason=exc.strerror)
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("{path} is a symbolic link").format(path=path))
    if not stat.S_ISDIR(info.st_mode):
        raise InputError(_("{path} is not a directory").format(path=path))


def write_file(path: str, text: str) -> None:
    """Write a regular file; refuse to write through a symlink or into a special file."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        info = None
    except OSError as exc:
        raise InputError(
            _("cannot write {path}: {reason}").format(path=path, reason=exc.strerror)
        ) from exc
    if info is not None:
        if stat.S_ISLNK(info.st_mode):
            raise InputError(_("{path} is a symbolic link").format(path=path))
        if not stat.S_ISREG(info.st_mode):
            raise InputError(_("{path} is not a regular file").format(path=path))
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_TRUNC
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as exc:
        raise InputError(
            _("cannot write {path}: {reason}").format(path=path, reason=exc.strerror)
        ) from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError(_("{path} is not a regular file").format(path=path))
        view = memoryview(text.encode("utf-8"))
        while view:
            written = os.write(fd, view)
            view = view[written:]
    except OSError as exc:
        raise InputError(
            _("cannot write {path}: {reason}").format(path=path, reason=exc.strerror)
        ) from exc
    finally:
        os.close(fd)


def file_name(ident: str) -> str:
    return quote(ident, safe="-._") + ".json"


# ------------------------------------------------------------------ CLI


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in TRUE_VALUES


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {_('error')}: {message}", file=sys.stderr)
        raise UsageError(message)


def parser() -> Parser:
    p = Parser(
        prog="osv_export.py",
        description="Turn a vuln_match list and VEX data into OSV records (off by default).",
    )
    p.add_argument("--enable", action="store_true", help=f"turn the tool on (or {ENV_FLAG}=1)")
    p.add_argument("--vulns", metavar="FILE", help="JSON array from tools/vuln_match.py --json")
    p.add_argument("--vex", metavar="FILE", help="OpenVEX document written by tools/vex.py")
    p.add_argument("--statements", metavar="FILE", help="TOML status file read by tools/vex.py")
    p.add_argument("--out-dir", metavar="DIR", help="write one <id>.json per record into DIR")
    p.add_argument("--modified", metavar="TIME", help="modified time, like 2026-12-25T10:00:00Z")
    p.add_argument(
        "--include-not-affected",
        action="store_true",
        help="also list packages whose VEX status is not_affected",
    )
    p.add_argument("--check", action="store_true", help="build and validate, write nothing")
    p.add_argument("--validate", metavar="FILE", help="only validate an OSV file")
    return p


def run_validate(path: str) -> int:
    data = load_json(path, MAX_VALIDATE_BYTES)
    errors, warnings, count = validate_osv(data, path)
    for text in errors:
        print(_("error: {text}").format(text=text), file=sys.stderr)
    for text in warnings:
        print(_("warning: {text}").format(text=text), file=sys.stderr)
    print(
        _("{n} records: {e} errors, {w} warnings").format(n=count, e=len(errors), w=len(warnings)),
        file=sys.stderr,
    )
    return 1 if errors else 0


def run_export(args: argparse.Namespace) -> int:
    if not args.vulns:
        raise UsageError(_("--vulns FILE is required (or use --validate FILE)"))
    if args.vex and args.statements:
        raise UsageError(_("--vex and --statements cannot be used together"))
    report = Report()
    findings = parse_findings(load_json(args.vulns, MAX_VULNS_BYTES), args.vulns, report)
    statuses: dict[int, Status] = {}
    vex_stamp = ""
    if args.vex:
        statements, vex_stamp = load_openvex(load_json(args.vex, MAX_VEX_BYTES), args.vex, report)
        statuses = resolve_openvex(findings, statements, args.vex, report)
    elif args.statements:
        toml_statements = load_statements_toml(
            load_toml(args.statements, MAX_STATEMENTS_BYTES), args.statements, report
        )
        statuses = resolve_toml(findings, toml_statements, args.statements, report)
    modified = modified_time(args.modified, os.environ, vex_stamp, datetime.now(UTC))
    records = export(findings, statuses, modified, args.include_not_affected, report)
    errors, warnings, _count = validate_osv(records, "osv")
    report.errors.extend(errors)
    report.warnings.extend(warnings)
    if args.out_dir and not report.errors and not args.check:
        check_out_dir(args.out_dir)
    for text in report.errors:
        print(_("error: {text}").format(text=text), file=sys.stderr)
    for text in report.warnings:
        print(_("warning: {text}").format(text=text), file=sys.stderr)
    for text in report.notes:
        print(_("note: {text}").format(text=text), file=sys.stderr)
    print(
        _("{f} findings, {r} records: {e} errors, {w} warnings").format(
            f=len(findings), r=len(records), e=len(report.errors), w=len(report.warnings)
        ),
        file=sys.stderr,
    )
    if report.errors:
        return 1
    if args.check:
        return 0
    if args.out_dir:
        for record in records:
            write_file(os.path.join(args.out_dir, file_name(record["id"])), render_one(record))
    else:
        sys.stdout.write(render(records))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except UsageError:
        return 2
    except SystemExit as stop:
        return 0 if stop.code == 0 else 2
    if not (args.enable or enabled()):
        print(
            _("osv_export is off; set {flag}=1 or pass --enable").format(flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    try:
        if args.validate:
            if args.vulns or args.vex or args.statements or args.out_dir:
                raise UsageError(_("--validate cannot be combined with export options"))
            return run_validate(args.validate)
        return run_export(args)
    except UsageError as exc:
        print(f"osv_export.py: {_('error')}: {exc}", file=sys.stderr)
        return 2
    except InputError as exc:
        print(f"osv_export.py: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 2


if __name__ == "__main__":
    sys.exit(main())
