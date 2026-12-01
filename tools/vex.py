#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build an OpenVEX document from the output of tools/vuln_match.py and a manual status file.

    python3 tools/vex.py --matches findings.json
    python3 tools/vex.py --matches findings.json --statements docs/security/vex-statements.toml
    python3 tools/vex.py --matches findings.json --out vilna.vex.json
    python3 tools/vex.py --matches findings.json --check
    python3 tools/vex.py --matches findings.json --created 2026-11-30T10:00:00Z

This is the groundwork for the vulnerability disclosure the Cyber Resilience Act asks for.
Nothing is read from the network. Somebody runs ``tools/vuln_match.py --json`` on a local
OSV file and hands the result to this tool, together with a hand-written list of statuses.

Inputs:

* ``--matches``: the JSON array printed by ``tools/vuln_match.py --json``. Each object
  needs ``id`` and ``package``; ``ecosystem`` (``pypi`` or ``cargo``), ``version``,
  ``aliases`` and ``summary`` are used when present;
* ``--statements``: a TOML file of statuses (default: ``docs/security/vex-statements.toml``
  under ``--root``). The example lives in the tests; a missing default file is a warning
  and is treated as empty. An explicit path that cannot be read is an error.

The status file looks like this::

    author = "Vilna OS project"
    role = "document creator"

    [[statement]]
    id = "CVE-2026-0001"
    status = "not_affected"
    justification = "vulnerable_code_not_present"
    impact_statement = "The function is not compiled into the image."

    [[statement]]
    id = "GHSA-xxxx-yyyy-zzzz"
    status = "affected"
    action_statement = "Upgrade foo to 1.2.4 or later."

    [[statement]]
    id = "CVE-2026-0002"
    status = "fixed"

    [[statement]]
    id = "CVE-2026-0003"
    status = "under_investigation"

``status`` is one of ``not_affected``, ``affected``, ``fixed``, ``under_investigation``.
``not_affected`` requires ``justification`` (one of the OpenVEX values:
``component_not_present``, ``vulnerable_code_not_present``,
``vulnerable_code_cannot_be_controlled_by_adversary``,
``vulnerable_code_not_in_execute_path``, ``inline_mitigations_already_exist``).
``affected`` requires ``action_statement``. A statement ``id`` matches a finding's ``id``
or any of its aliases (case is ignored). Optional ``package``, ``ecosystem`` and
``version`` restrict a statement to one finding; a more specific statement wins.

Output: OpenVEX 0.2 JSON on stdout (or ``--out``). One statement per vulnerability and
status, with a product purl for every matching package, sorted. The same inputs give
the same bytes. ``timestamp`` comes from SOURCE_DATE_EPOCH, else ``--created``, else
the clock; the document ``@id`` is ``https://vilnaos.com/vex/vilna-<sha256 of the
content without @id and timestamp>``. Only ASCII is written (non-ASCII characters are
``\\u`` escapes). Texts from the files are shown without control characters.

A found identifier with no status is a warning, and it is not written into the document
(the status is not invented). A statement that matches no finding is a warning. Two
statements that apply to the same finding at the same specificity are an error.

``--check`` builds the document and checks it is valid OpenVEX (required fields, a
justification on every ``not_affected``, an ``action_statement`` on every ``affected``)
and does not print it. Nothing is written when there is an error (a broken statement,
a finding that cannot be used, a document that would not be valid).

No subprocess is started. Nothing is read from the network.

Exit code: 0 all good (warnings allowed), 1 problems found (nothing is written), 2 wrong
call or an input that cannot be used (a file that cannot be read or parsed).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent

CONTEXT = "https://openvex.dev/ns/v0.2.0"
ID_PREFIX = "https://vilnaos.com/vex/vilna-"
TOOLING = "tools/vex.py"
DEFAULT_AUTHOR = "Vilna OS project"
DEFAULT_STATEMENTS = "docs/security/vex-statements.toml"
MAX_MATCHES_BYTES = 16 * 1024 * 1024
# vuln_match output is two levels deep; refuse far deeper input before json.loads,
# whose own recursion limit depends on the Python build and the stack size.
MAX_JSON_DEPTH = 64
MAX_STATEMENTS_BYTES = 1 * 1024 * 1024
ECOSYSTEMS = {"pypi": "pypi", "cargo": "cargo"}
STATUSES = ("not_affected", "affected", "fixed", "under_investigation")
JUSTIFICATIONS = (
    "component_not_present",
    "vulnerable_code_not_present",
    "vulnerable_code_cannot_be_controlled_by_adversary",
    "vulnerable_code_not_in_execute_path",
    "inline_mitigations_already_exist",
)
PURL_SAFE = "-._~"


@dataclass(frozen=True)
class Problem:
    path: str
    text: str
    warning: bool = False

    def __str__(self) -> str:
        return f"{self.path}: {'warning: ' if self.warning else ''}{self.text}"


@dataclass(frozen=True)
class Match:
    ecosystem: str
    package: str
    version: str
    ident: str
    aliases: tuple[str, ...]
    summary: str
    source: str
    index: int


@dataclass(frozen=True)
class Status:
    ident: str
    status: str
    justification: str
    action_statement: str
    impact_statement: str
    status_notes: str
    package: str
    ecosystem: str
    version: str
    source: str
    index: int


@dataclass(frozen=True)
class Meta:
    author: str = DEFAULT_AUTHOR
    role: str = ""
    version: int = 1


def clean(text: str) -> str:
    """Text from a file, without control characters (they could drive the terminal)."""
    return "".join("?" if ch.isspace() and ch != " " or not ch.isprintable() else ch for ch in text)


def norm(text: str) -> str:
    return clean(text).strip().casefold()


def created_time(created_arg: str | None, environ: dict[str, str], now: datetime) -> str:
    """SOURCE_DATE_EPOCH, else ``--created``, else the clock. Raises ValueError."""
    epoch = environ.get("SOURCE_DATE_EPOCH", "").strip()
    if epoch:
        try:
            moment = datetime.fromtimestamp(int(epoch), tz=UTC)
        except (ValueError, OverflowError, OSError) as err:
            raise ValueError(f"SOURCE_DATE_EPOCH={epoch!r} is not a Unix time") from err
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    if created_arg is not None:
        try:
            datetime.strptime(created_arg, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError as err:
            raise ValueError(
                f"--created {created_arg!r} must look like 2026-11-30T10:00:00Z"
            ) from err
        return created_arg
    return now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def product_purl(ecosystem: str, name: str, version: str) -> str:
    typ = ECOSYSTEMS[ecosystem]
    return f"pkg:{typ}/{quote(name, safe=PURL_SAFE)}@{quote(version, safe=PURL_SAFE)}"


def vuln_name(ident: str, aliases: Sequence[str]) -> str:
    for candidate in (ident, *aliases):
        if candidate.upper().startswith("CVE-"):
            return candidate
    return ident


def string_list(value: object) -> list[str]:
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


# Sentinel: a TOML/JSON field was present but was not a string.
BAD_STR = object()


def field_text(value: object) -> object:
    """Cleaned string, empty when the field is absent; ``BAD_STR`` when the type is wrong."""
    if value is None:
        return ""
    if not isinstance(value, str):
        return BAD_STR
    return clean(value).strip()


def read_bytes(path: str, limit: int, problems: list[Problem]) -> bytes | None:
    try:
        size = os.path.getsize(path)
    except OSError as err:
        problems.append(Problem(path, f"cannot read: {err}"))
        return None
    if size > limit:
        problems.append(Problem(path, f"larger than {limit // 2**20} MiB"))
        return None
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError as err:
        problems.append(Problem(path, f"cannot read: {err}"))
        return None


def json_depth(text: str) -> int:
    """The deepest bracket nesting in JSON text, counted without recursion."""
    depth = deepest = 0
    in_string = escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif char in "]}":
            depth -= 1
    return deepest


def load_matches(path: str, problems: list[Problem]) -> list[Match] | None:
    """The findings of a vuln_match ``--json`` file; None when the file cannot be used."""
    raw = read_bytes(path, MAX_MATCHES_BYTES, problems)
    if raw is None:
        return None
    try:
        text = raw.decode("utf-8")
        if json_depth(text) > MAX_JSON_DEPTH:
            raise ValueError(f"nested deeper than {MAX_JSON_DEPTH} levels")
        data = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as err:
        problems.append(Problem(path, f"cannot read: {err}"))
        return None
    if not isinstance(data, list):
        problems.append(
            Problem(path, "must be a JSON array (the --json output of tools/vuln_match.py)")
        )
        return None
    matches: list[Match] = []
    for number, item in enumerate(data, 1):
        parsed = parse_match(item, path, number, problems)
        if parsed is not None:
            matches.append(parsed)
    return matches


def parse_match(item: object, source: str, number: int, problems: list[Problem]) -> Match | None:
    label = f"finding {number}"
    if not isinstance(item, dict):
        problems.append(Problem(source, f"{label}: not an object"))
        return None
    ident = field_text(item.get("id"))
    package = field_text(item.get("package"))
    if ident is BAD_STR:
        problems.append(Problem(source, f"{label}: id is not a string"))
        return None
    if package is BAD_STR:
        problems.append(Problem(source, f"{label}: package is not a string"))
        return None
    if not ident:
        problems.append(Problem(source, f"{label}: no id"))
        return None
    if not package:
        problems.append(Problem(source, f"{label}: no package"))
        return None
    ecosystem_raw = field_text(item.get("ecosystem"))
    version = field_text(item.get("version"))
    if ecosystem_raw is BAD_STR:
        problems.append(Problem(source, f"{label}: ecosystem is not a string"))
        return None
    if version is BAD_STR:
        problems.append(Problem(source, f"{label}: version is not a string"))
        return None
    if not ecosystem_raw:
        problems.append(Problem(source, f"{ident}: no ecosystem"))
        return None
    ecosystem = ECOSYSTEMS.get(ecosystem_raw.casefold())
    if ecosystem is None:
        problems.append(
            Problem(source, f"{ident}: ecosystem {ecosystem_raw!r} is not pypi or cargo")
        )
        return None
    if not version:
        problems.append(Problem(source, f"{ident}: no version"))
        return None
    aliases = tuple(clean(a).strip() for a in string_list(item.get("aliases")) if clean(a).strip())
    summary_raw = item.get("summary")
    summary = clean(summary_raw).strip() if isinstance(summary_raw, str) else ""
    return Match(
        ecosystem,
        str(package),
        str(version),
        str(ident),
        aliases,
        summary,
        source,
        number,
    )


def load_statements(
    path: str, problems: list[Problem], *, required: bool
) -> tuple[Meta, list[Status]] | None:
    """The statuses of a TOML file; None when a required file cannot be used."""
    if not os.path.isfile(path):
        if required:
            problems.append(Problem(path, "cannot read: file not found"))
            return None
        problems.append(Problem(path, "not found, no statuses applied", True))
        return Meta(), []
    raw = read_bytes(path, MAX_STATEMENTS_BYTES, problems)
    if raw is None:
        return None
    try:
        text = raw.decode("utf-8")
        data = tomllib.loads(text)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError, ValueError) as err:
        problems.append(Problem(path, f"cannot read: {err}"))
        return None
    if not isinstance(data, dict):
        problems.append(Problem(path, "must be a TOML table"))
        return None
    return parse_statements(data, path, problems)


def parse_statements(data: dict, source: str, problems: list[Problem]) -> tuple[Meta, list[Status]]:
    author = DEFAULT_AUTHOR
    role = ""
    version = 1
    raw_author = data.get("author", DEFAULT_AUTHOR)
    if isinstance(raw_author, str) and clean(raw_author).strip():
        author = clean(raw_author).strip()
    else:
        problems.append(Problem(source, "author must be a non-empty string"))
    if "role" in data:
        raw_role = data.get("role")
        if isinstance(raw_role, str):
            role = clean(raw_role).strip()
        else:
            problems.append(Problem(source, "role must be a string"))
    if "version" in data:
        raw_version = data.get("version")
        if isinstance(raw_version, int) and not isinstance(raw_version, bool) and raw_version >= 1:
            version = raw_version
        else:
            problems.append(Problem(source, "version must be a positive integer"))
    raw_items = data.get("statement", [])
    if raw_items is None:
        raw_items = []
    if isinstance(raw_items, dict):
        raw_items = [raw_items]
    if not isinstance(raw_items, list):
        problems.append(Problem(source, "statement must be an array of tables"))
        raw_items = []
    statuses: list[Status] = []
    for number, item in enumerate(raw_items, 1):
        parsed = parse_status(item, source, number, problems)
        if parsed is not None:
            statuses.append(parsed)
    return Meta(author, role, version), statuses


def take_string(
    item: dict, key: str, source: str, label: str, problems: list[Problem]
) -> str | None:
    """A string field of a statement; empty when absent; None when the type is wrong."""
    value = field_text(item.get(key))
    if value is BAD_STR:
        problems.append(Problem(source, f"{label}: {key} is not a string"))
        return None
    return str(value)


def parse_status(item: object, source: str, number: int, problems: list[Problem]) -> Status | None:
    label = f"statement {number}"
    if not isinstance(item, dict):
        problems.append(Problem(source, f"{label}: not a table"))
        return None
    ident = take_string(item, "id", source, label, problems)
    status = take_string(item, "status", source, label, problems)
    if ident is None or status is None:
        return None
    if not ident:
        problems.append(Problem(source, f"{label}: no id"))
        return None
    label = ident
    if not status:
        problems.append(Problem(source, f"{label}: no status"))
        return None
    if status not in STATUSES:
        problems.append(
            Problem(source, f"{label}: status {status!r} is not one of {', '.join(STATUSES)}")
        )
        return None
    justification = take_string(item, "justification", source, label, problems)
    action = take_string(item, "action_statement", source, label, problems)
    impact = take_string(item, "impact_statement", source, label, problems)
    notes = take_string(item, "status_notes", source, label, problems)
    package = take_string(item, "package", source, label, problems)
    ecosystem_raw = take_string(item, "ecosystem", source, label, problems)
    version = take_string(item, "version", source, label, problems)
    if None in (justification, action, impact, notes, package, ecosystem_raw, version):
        return None
    ecosystem = ""
    if ecosystem_raw:
        ecosystem = ECOSYSTEMS.get(ecosystem_raw.casefold(), "")
        if not ecosystem:
            problems.append(
                Problem(source, f"{label}: ecosystem {ecosystem_raw!r} is not pypi or cargo")
            )
            return None
    if status == "not_affected":
        if not justification:
            problems.append(Problem(source, f"{label}: not_affected requires a justification"))
            return None
        if justification not in JUSTIFICATIONS:
            problems.append(
                Problem(
                    source,
                    f"{label}: justification {justification!r} is not one of "
                    + ", ".join(JUSTIFICATIONS),
                )
            )
            return None
    elif justification:
        problems.append(
            Problem(source, f"{label}: justification is only valid when status is not_affected")
        )
        return None
    if status == "affected":
        if not action:
            problems.append(Problem(source, f"{label}: affected requires an action_statement"))
            return None
    elif action:
        problems.append(
            Problem(source, f"{label}: action_statement is only valid when status is affected")
        )
        return None
    return Status(
        ident,
        status,
        justification,
        action,
        impact,
        notes,
        package,
        ecosystem,
        version,
        source,
        number,
    )


def match_ids(item: Match) -> set[str]:
    return {norm(item.ident), *(norm(a) for a in item.aliases)} - {""}


def applies(status: Status, item: Match) -> bool:
    if norm(status.ident) not in match_ids(item):
        return False
    if status.package and norm(status.package) != norm(item.package):
        return False
    if status.ecosystem and status.ecosystem != item.ecosystem:
        return False
    return not status.version or status.version == item.version


def specificity(status: Status) -> int:
    return (
        (1 if status.package else 0) + (1 if status.ecosystem else 0) + (1 if status.version else 0)
    )


def status_key(status: Status) -> tuple[str, str, str, str, str]:
    return (
        status.status,
        status.justification,
        status.action_statement,
        status.impact_statement,
        status.status_notes,
    )


def resolve(item: Match, statuses: Sequence[Status], problems: list[Problem]) -> Status | None:
    found = [status for status in statuses if applies(status, item)]
    if not found:
        return None
    best = max(specificity(status) for status in found)
    top = [status for status in found if specificity(status) == best]
    keys = {status_key(status) for status in top}
    if len(keys) > 1:
        names = ", ".join(sorted({status.status for status in top}))
        problems.append(Problem(item.source, f"{item.ident}: has two statuses ({names})"))
        return None
    return top[0]


def finding_label(item: Match) -> str:
    extras = [alias for alias in item.aliases if norm(alias) != norm(item.ident)]
    if extras:
        return f"{item.ident} ({', '.join(extras)})"
    return item.ident


def build(
    matches: Sequence[Match],
    statuses: Sequence[Status],
    meta: Meta,
    created: str,
    problems: list[Problem],
) -> dict | None:
    """An OpenVEX document, or None when a statement cannot be applied unambiguously."""
    assigned: list[tuple[Match, Status]] = []
    used: set[int] = set()
    covered: set[str] = set()
    for item in matches:
        status = resolve(item, statuses, problems)
        key = norm(item.ident)
        if status is None:
            if not any(
                problem.path == item.source
                and problem.text.startswith(f"{item.ident}: has two statuses")
                for problem in problems
            ):
                problems.append(Problem(item.source, f"{finding_label(item)} has no status", True))
            continue
        assigned.append((item, status))
        used.add(id(status))
        covered.add(key)
        covered.update(norm(a) for a in item.aliases)
    for status in statuses:
        # Unused means no finding carried this id or alias at all. A statement
        # referenced only through an alias of a finding already covered is skipped.
        if (
            id(status) not in used
            and norm(status.ident) not in covered
            and not any(norm(status.ident) in match_ids(item) for item in matches)
        ):
            problems.append(
                Problem(status.source, f"{status.ident} has a status but was not found", True)
            )
    if any(not problem.warning for problem in problems):
        return None
    groups: dict[tuple, list[Match]] = {}
    group_status: dict[tuple, Status] = {}
    for item, status in assigned:
        aliases = tuple(
            sorted(
                {item.ident, *item.aliases},
                key=lambda text: (norm(text), text),
            )
        )
        name = vuln_name(item.ident, item.aliases)
        key = (norm(name), status_key(status))
        groups.setdefault(key, []).append(item)
        group_status[key] = status
    statements: list[dict] = []
    for key in sorted(groups, key=lambda k: (k[0], k[1])):
        items = groups[key]
        status = group_status[key]
        name = vuln_name(items[0].ident, items[0].aliases)
        alias_set: dict[str, str] = {}
        summaries: list[str] = []
        for item in items:
            for text in (item.ident, *item.aliases):
                if norm(text) != norm(name) and norm(text) not in {norm(v) for v in alias_set}:
                    alias_set[text] = text
            if item.summary:
                summaries.append(item.summary)
        aliases = sorted(alias_set, key=lambda text: (norm(text), text))
        vuln: dict = {"name": name}
        unique_summaries = list(dict.fromkeys(summaries))
        if len(unique_summaries) == 1:
            vuln["description"] = unique_summaries[0]
        if aliases:
            vuln["aliases"] = aliases
        products: list[dict] = []
        seen_purls: set[str] = set()
        for item in sorted(
            items, key=lambda m: (m.ecosystem, norm(m.package), m.version, m.package)
        ):
            purl = product_purl(item.ecosystem, item.package, item.version)
            if purl in seen_purls:
                continue
            seen_purls.add(purl)
            products.append({"@id": purl})
        entry: dict = {
            "vulnerability": vuln,
            "products": products,
            "status": status.status,
        }
        if status.status_notes:
            entry["status_notes"] = status.status_notes
        if status.status == "not_affected":
            entry["justification"] = status.justification
            if status.impact_statement:
                entry["impact_statement"] = status.impact_statement
        if status.status == "affected":
            entry["action_statement"] = status.action_statement
        statements.append(entry)
    problems.extend(validate_document(compose_document(meta, created, statements)))
    if any(not problem.warning for problem in problems):
        return None
    return compose_document(meta, created, statements)


def compose_document(meta: Meta, created: str, statements: list[dict]) -> dict:
    core: dict = {
        "@context": CONTEXT,
        "author": meta.author,
        "version": meta.version,
        "tooling": TOOLING,
        "statements": statements,
    }
    if meta.role:
        core["role"] = meta.role
    digest = hashlib.sha256(
        json.dumps(core, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    ).hexdigest()
    doc: dict = {
        "@context": CONTEXT,
        "@id": ID_PREFIX + digest,
        "author": meta.author,
    }
    if meta.role:
        doc["role"] = meta.role
    doc["timestamp"] = created
    doc["version"] = meta.version
    doc["tooling"] = TOOLING
    doc["statements"] = statements
    return doc


def validate_document(doc: object) -> list[Problem]:
    """Structural checks of an OpenVEX 0.2 document (used by ``--check`` too)."""
    problems: list[Problem] = []
    if not isinstance(doc, dict):
        return [Problem("openvex", "document is not an object")]
    if doc.get("@context") != CONTEXT:
        problems.append(Problem("openvex", f"@context must be {CONTEXT}"))
    ident = doc.get("@id")
    if not isinstance(ident, str) or not ident.strip():
        problems.append(Problem("openvex", "@id is missing"))
    author = doc.get("author")
    if not isinstance(author, str) or not author.strip():
        problems.append(Problem("openvex", "author is missing"))
    timestamp = doc.get("timestamp")
    if not isinstance(timestamp, str):
        problems.append(Problem("openvex", "timestamp is missing"))
    else:
        try:
            datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            problems.append(
                Problem("openvex", f"timestamp {timestamp!r} is not YYYY-MM-DDTHH:MM:SSZ")
            )
    if not isinstance(doc.get("version"), int) or isinstance(doc.get("version"), bool):
        problems.append(Problem("openvex", "version must be an integer"))
    raw = doc.get("statements")
    if not isinstance(raw, list):
        problems.append(Problem("openvex", "statements must be an array"))
        return problems
    for number, item in enumerate(raw, 1):
        label = f"statement {number}"
        if not isinstance(item, dict):
            problems.append(Problem("openvex", f"{label}: not an object"))
            continue
        vuln = item.get("vulnerability")
        if not isinstance(vuln, dict) or not isinstance(vuln.get("name"), str) or not vuln["name"]:
            problems.append(Problem("openvex", f"{label}: vulnerability.name is missing"))
        products = item.get("products")
        if not isinstance(products, list) or not products:
            problems.append(Problem("openvex", f"{label}: products is missing"))
        else:
            for product in products:
                if not isinstance(product, dict) or not isinstance(product.get("@id"), str):
                    problems.append(Problem("openvex", f"{label}: a product has no @id"))
                    break
        status = item.get("status")
        if status not in STATUSES:
            problems.append(Problem("openvex", f"{label}: status {status!r} is not valid"))
            continue
        if status == "not_affected":
            justification = item.get("justification")
            if justification not in JUSTIFICATIONS:
                problems.append(
                    Problem("openvex", f"{label}: not_affected requires a valid justification")
                )
        if status == "affected":
            action = item.get("action_statement")
            if not isinstance(action, str) or not action.strip():
                problems.append(
                    Problem("openvex", f"{label}: affected requires an action_statement")
                )
    return problems


def render(doc: dict) -> str:
    return json.dumps(doc, indent=2, ensure_ascii=True) + "\n"


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="vex.py",
        description="Build an OpenVEX document from vuln_match JSON and a manual status file.",
    )
    p.add_argument(
        "--matches",
        metavar="FILE",
        required=True,
        help="JSON array from tools/vuln_match.py --json (required)",
    )
    p.add_argument(
        "--statements",
        metavar="FILE",
        help=f"TOML statuses (default: {DEFAULT_STATEMENTS} under --root)",
    )
    p.add_argument(
        "--root",
        metavar="DIR",
        default=str(ROOT),
        help="repository used to find the default status file (default: this one)",
    )
    p.add_argument("--out", metavar="FILE", help="write the document here, not to stdout")
    p.add_argument(
        "--check",
        action="store_true",
        help="build and validate the document, do not print it",
    )
    p.add_argument(
        "--created",
        metavar="TIME",
        help="document timestamp, like 2026-11-30T10:00:00Z",
    )
    return p


def write_out(path: str, text: str, problems: list[Problem]) -> bool:
    try:
        Path(path).write_text(text, encoding="utf-8")
    except OSError as err:
        problems.append(Problem(path, f"cannot write: {err}"))
        return False
    return True


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as stop:
        return 0 if stop.code == 0 else 2
    try:
        created = created_time(args.created, dict(os.environ), datetime.now(UTC))
    except ValueError as err:
        print(f"vex.py: {err}", file=sys.stderr)
        return 2
    problems: list[Problem] = []
    matches = load_matches(args.matches, problems)
    if args.statements:
        statements_path = args.statements
        required = True
    else:
        statements_path = str(Path(args.root) / DEFAULT_STATEMENTS)
        required = False
    loaded = load_statements(statements_path, problems, required=required)
    unusable = matches is None or loaded is None
    if unusable:
        for problem in problems:
            print(problem, file=sys.stderr)
        return 2
    meta, statuses = loaded
    doc = build(matches, statuses, meta, created, problems)
    for problem in problems:
        print(problem, file=sys.stderr)
    errors = sum(not problem.warning for problem in problems)
    warnings = len(problems) - errors
    missing = sum(
        1 for problem in problems if problem.warning and problem.text.endswith("has no status")
    )
    print(
        f"{len(matches)} findings, {len(statuses)} statuses: "
        f"{missing} identifiers without status, {errors} errors, {warnings} warnings",
        file=sys.stderr,
    )
    if errors or doc is None:
        return 1
    text = render(doc)
    if args.out:
        if not write_out(args.out, text, problems):
            for problem in problems:
                if "cannot write" in problem.text:
                    print(problem, file=sys.stderr)
            return 2
    elif not args.check:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
