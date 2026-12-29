#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""List the external hosts the Vilna OS runtime code names, against a TOML registry.

The tool reads the runtime code and configuration of the repository (never
tests, fixtures, benchmarks, documentation, the website, developer tools in
tools/, lock files or translations) and collects the external hosts written
there:

- hosts of URLs with a scheme (``https://``, ``http://``, ``wss://``, ``ws://``,
  ``ftp://``, ``ftps://``);
- bare host names assigned to a constant whose name contains ``HOST``
  (``ALLOWED_HOST = "api.open-meteo.com"``);
- DNS-over-TLS server names in systemd-resolved ``DNS=`` lines
  (``<address>#dns.quad9.net``);
- container registries in image references (``docker.io/library/debian``).

Public IP addresses are not listed as hosts: the repository's check for
personal data treats a public address as personal data, and the one public
address in the runtime units is the address of reports.vilnaos.com, which is
registered by name.

It leaves out comments, ``Documentation=`` lines of systemd units, ``repository``
and ``homepage`` metadata of Cargo.toml, XML namespaces, loopback, private,
link-local and other non-public addresses, ``localhost``, names under
``.local``, ``.localhost``, ``.internal``, ``.lan`` and ``.home.arpa``, and the
reserved example names (``.example``, ``.invalid``, ``.test``, ``example.com``,
``example.net``, ``example.org`` and their subdomains). In Flatpak manifests
under ``thirdparty/`` only ``extra-data`` sources count: Flatpak downloads
those on the person's computer at install time, while the other sources are
fetched by the build. ``gloxi/src/gloxi/data/help_index.json`` (offline help
texts) and ``gloxi/src/gloxi/data/crisis_lines.toml`` (web pages of helplines
shown to the person) are texts for people, not addresses the system calls,
and are left out.

Every host found is looked up in the registry (default
``tools/network_endpoints.toml``), a list of ``[[endpoint]]`` tables with
``host``, ``purpose``, ``flag`` and ``consent``. A host may also be covered by
an entry with ``match = "subdomains"``.

Findings (exit code 1):

- unknown-host: a host in the runtime code has no registry entry;
- missing-field: an entry lacks ``purpose``, ``flag`` or ``consent``;
- invalid-entry: an entry has an unknown key, a bad host, an empty value or an
  unknown ``consent`` value;
- duplicate-entry: two entries name the same host;
- stale-entry: an entry names a host that the runtime code no longer names.

Only regular files inside the repository are read. A symbolic link, a folder,
a FIFO, a file that is not UTF-8, a file with NUL bytes, a file above the size
limit, or TOML nested deeper than the depth limit cannot be checked (exit
code 2). Nothing is written and nothing is read from the network.

The tool is off unless VILNA_NETWORK_ENDPOINTS=1 is set or --enable is given;
without it the exit code is 2.

Run: VILNA_NETWORK_ENDPOINTS=1 python3 tools/network_endpoints.py [--json]
Exit code: 0 every host is registered, 1 findings, 2 wrong call, switched off,
or an input that cannot be checked.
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
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
ENABLE_ENV = "VILNA_NETWORK_ENDPOINTS"
DEFAULT_REGISTRY = "tools/network_endpoints.toml"

MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_REGISTRY_BYTES = 1024 * 1024
MAX_FILES = 20000
MAX_ENTRIES = 5000
MAX_DEPTH = 32
MAX_FINDINGS = 5000
MAX_TEXT = 200
MAX_HOST = 253

# Runtime code and configuration of the installed system and its packages.
SCAN_ROOTS = (
    "backup/src",
    "cloudfolders/src",
    "debapps/src",
    "gloxi/data",
    "gloxi/src",
    "gloxi/systemd",
    "installer/src",
    "mcp",
    "obs/packages",
    "privacy-gateway/src",
    "reports/client",
    "reports/feedback/src",
    "sandro/catalogue",
    "sandro/rs/crates",
    "sandro/src",
    "sandro/systemd",
    "shell-extension",
    "thirdparty",
    "windisk/src",
)
EXCLUDED_DIRS = frozenset(
    {
        "tests",
        "test",
        "fixtures",
        "bench",
        "compat",
        "locale",
        "target",
        "node_modules",
        "__pycache__",
    }
)
EXCLUDED_FILES = frozenset(
    {
        "gloxi/src/gloxi/data/help_index.json",
        "gloxi/src/gloxi/data/crisis_lines.toml",
    }
)
SCANNED_SUFFIXES = frozenset(
    {
        ".py",
        ".rs",
        ".js",
        ".c",
        ".h",
        ".toml",
        ".sh",
        ".service",
        ".timer",
        ".socket",
        ".conf",
        ".repo",
        ".flatpakrepo",
        ".preset",
        ".json",
        ".yml",
        ".yaml",
    }
)
HASH_COMMENT_SUFFIXES = frozenset(
    {
        ".py",
        ".sh",
        ".toml",
        ".yml",
        ".yaml",
        ".conf",
        ".service",
        ".timer",
        ".socket",
        ".preset",
        ".repo",
        ".flatpakrepo",
    }
)

CONSENT_VALUES = (
    "always_on",
    "default_on_setting",
    "explicit_user_action",
    "opt_in_setting",
    "required_for_updates",
    "user_configured",
)
REQUIRED_FIELDS = ("host", "purpose", "flag", "consent")
OPTIONAL_FIELDS = ("match", "where")
MATCH_VALUES = ("exact", "subdomains")

NAMESPACE_HOSTS = frozenset(
    {
        "www.w3.org",
        "w3.org",
        "schemas.openxmlformats.org",
        "schemas.microsoft.com",
        "purl.org",
        "cv.iptc.org",
        "ns.adobe.com",
        "sodipodi.sourceforge.net",
        "www.inkscape.org",
        "json-schema.org",
        "schema.org",
        "spdx.org",
        "openvex.dev",
        "cyclonedx.org",
        "www.sitemaps.org",
        "relaxng.org",
        "xml.apache.org",
    }
)
LOCAL_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home.arpa")
RESERVED_SUFFIXES = (".example", ".invalid", ".test", ".localhost")
RESERVED_DOMAINS = ("example.com", "example.net", "example.org")

URL_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9+.-])(?:https?|wss?|ftps?)://"
    r"(?:[^\s/@'\"<>\x60)\]|,;\\]*@)?"
    r"(\[[0-9A-Fa-f:.]+\]|[^\s/:?'\"<>\x60)\]|,;#\\\\]+)"
)
HOST_CONST_RE = re.compile(
    r"\b[A-Z_]*HOST[A-Z_]*\s*[:=]\s*(?:&\s*)?[\"']([A-Za-z0-9.-]+\.[A-Za-z]{2,63})\.?[\"']"
)
DNS_LINE_RE = re.compile(r"^\s*(?:Fallback)?DNS\s*=\s*(.*)$")
DNS_NAME_RE = re.compile(r"#([A-Za-z0-9.-]+\.[A-Za-z]{2,63})")
IMAGE_RE = re.compile(
    r"[\"'\s=]((?:docker\.io|ghcr\.io|quay\.io|registry\.[a-z0-9.-]+))/[a-z0-9._/-]+"
)
HOST_NAME_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)
EXTRA_DATA_RE = re.compile(r"^\s*-\s*type:\s*extra-data\s*$")
SOURCE_ITEM_RE = re.compile(r"^(\s*)-\s")


class InputError(Exception):
    """The input cannot be checked (exit code 2)."""


class UsageError(Exception):
    """Wrong call (exit code 2)."""


@dataclass
class Finding:
    path: str
    line: int
    rule: str
    message: str

    def render(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: {self.rule}: {self.message}"


@dataclass
class Occurrence:
    path: str
    line: int


@dataclass
class Entry:
    host: str
    purpose: str = ""
    flag: str = ""
    consent: str = ""
    match: str = "exact"
    where: list[str] = field(default_factory=list)
    line: int = 0
    valid: bool = True


def clip(text: str) -> str:
    text = "".join(ch if ch.isprintable() else "?" for ch in text)
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 3] + "..."


# ------------------------------------------------------------------------------ reading


def split_relative(rel: str) -> tuple[str, ...]:
    if not rel or "\\" in rel or "\x00" in rel:
        raise InputError(f"{clip(rel)}: path must be relative and inside the repository")
    parts = Path(rel).parts
    if Path(rel).is_absolute() or ".." in parts or not parts:
        raise InputError(f"{clip(rel)}: path must be relative and inside the repository")
    return parts


def read_regular(root: Path, rel: str, limit: int = MAX_FILE_BYTES) -> str:
    parts = split_relative(rel)
    current = root
    info = None
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            raise InputError(f"{rel}: missing") from None
        except OSError as err:
            raise InputError(f"{rel}: cannot read ({err.strerror or err})") from None
        if stat.S_ISLNK(info.st_mode):
            raise InputError(f"{rel}: symbolic link, not followed")
        if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise InputError(f"{rel}: a parent is not a folder")
    assert info is not None
    if not stat.S_ISREG(info.st_mode):
        raise InputError(f"{rel}: not a regular file")
    if info.st_size > limit:
        raise InputError(f"{rel}: larger than {limit} bytes")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(current, flags)
    except OSError as err:
        raise InputError(f"{rel}: cannot open ({err.strerror or err})") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError(f"{rel}: not a regular file")
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise InputError(f"{rel}: larger than {limit} bytes")
            chunks.append(chunk)
    except OSError as err:
        raise InputError(f"{rel}: cannot read ({err.strerror or err})") from None
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if b"\x00" in data:
        raise InputError(f"{rel}: NUL byte in the file")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        line = data[: err.start].count(b"\n") + 1
        raise InputError(f"{rel}:{line}: not valid UTF-8") from None


def walk_root(root: Path, rel_root: str) -> list[str]:
    """Runtime files under one scan root, as paths relative to root."""
    base = root
    for part in Path(rel_root).parts:
        base = base / part
        try:
            info = os.lstat(base)
        except FileNotFoundError:
            return []
        except OSError as err:
            raise InputError(f"{rel_root}: cannot read ({err.strerror or err})") from None
        if stat.S_ISLNK(info.st_mode):
            raise InputError(f"{rel_root}: symbolic link, not followed")
        if not stat.S_ISDIR(info.st_mode):
            raise InputError(f"{rel_root}: not a folder")
    found: list[str] = []
    stack = [base]
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                items = sorted(entries, key=lambda e: e.name)
        except OSError as err:
            rel = folder.relative_to(root).as_posix()
            raise InputError(f"{rel}: cannot list ({err.strerror or err})") from None
        for entry in items:
            path = Path(entry.path)
            rel = path.relative_to(root).as_posix()
            try:
                if entry.is_symlink():
                    if entry.name in EXCLUDED_DIRS or Path(entry.name).suffix in SCANNED_SUFFIXES:
                        raise InputError(f"{rel}: symbolic link, not followed")
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in EXCLUDED_DIRS and not entry.name.startswith("."):
                        stack.append(path)
                    continue
            except OSError as err:
                raise InputError(f"{rel}: cannot read ({err.strerror or err})") from None
            if path.suffix not in SCANNED_SUFFIXES or rel in EXCLUDED_FILES:
                continue
            if path.name.startswith("test_") or path.name.endswith("_test.py"):
                continue
            found.append(rel)
            if len(found) > MAX_FILES:
                raise InputError(f"more than {MAX_FILES} runtime files")
    return found


# ------------------------------------------------------------------------------ hosts


def normalise_host(raw: str) -> str | None:
    """The lower-case host, or None when it is not an external host name or address."""
    host = raw.strip().lower()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    host = host.rstrip(".")
    if not host or len(host) > MAX_HOST:
        return None
    if "%" in host or "{" in host or "}" in host or "$" in host:
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        return host if address.is_global else None
    if re.fullmatch(r"[0-9.]+", host) or host.startswith("0x"):
        # A malformed or unusual numeric address (127.1, 0x7f000001): not a name.
        return None
    if "." not in host:
        return None
    if not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            return None
    if not HOST_NAME_RE.match(host):
        return None
    if host == "localhost" or host.endswith(LOCAL_SUFFIXES):
        return None
    if host.endswith(RESERVED_SUFFIXES):
        return None
    for domain in RESERVED_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return None
    if host in NAMESPACE_HOSTS:
        return None
    return host


def is_comment(line: str, suffix: str) -> bool:
    stripped = line.lstrip()
    if suffix in HASH_COMMENT_SUFFIXES and stripped.startswith("#"):
        return True
    if suffix in {".rs", ".js", ".c", ".h"} and (
        stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*")
    ):
        return True
    return stripped.startswith("Documentation=")


def extra_data_lines(lines: list[str]) -> set[int]:
    """Line numbers (1-based) inside ``- type: extra-data`` sources of a Flatpak manifest."""
    keep: set[int] = set()
    index = 0
    while index < len(lines):
        if EXTRA_DATA_RE.match(lines[index]):
            indent = len(lines[index]) - len(lines[index].lstrip())
            keep.add(index + 1)
            following = index + 1
            while following < len(lines):
                text = lines[following]
                if text.strip():
                    current = len(text) - len(text.lstrip())
                    item = SOURCE_ITEM_RE.match(text)
                    if current < indent or (item and current == indent):
                        break
                keep.add(following + 1)
                following += 1
            index = following
            continue
        index += 1
    return keep


def hosts_in_file(rel: str, text: str) -> list[tuple[str, int]]:
    suffix = Path(rel).suffix
    lines = text.splitlines()
    only_extra = rel.startswith("thirdparty/") and suffix in {".yml", ".yaml"}
    extra = extra_data_lines(lines) if only_extra else set()
    found: list[tuple[str, int]] = []
    for number, line in enumerate(lines, 1):
        if is_comment(line, suffix):
            continue
        if only_extra and number not in extra:
            continue
        if (
            suffix == ".toml"
            and Path(rel).name == "Cargo.toml"
            and re.match(r"^\s*(repository|homepage|documentation)\s*=", line)
        ):
            continue
        candidates: list[str] = [m.group(1) for m in URL_RE.finditer(line)]
        candidates += [m.group(1) for m in HOST_CONST_RE.finditer(line)]
        dns = DNS_LINE_RE.match(line)
        if dns:
            candidates += DNS_NAME_RE.findall(dns.group(1))
        candidates += [m.group(1) for m in IMAGE_RE.finditer(line)]
        for raw in candidates:
            host = normalise_host(raw)
            if host is not None:
                found.append((host, number))
    return found


def scan(root: Path) -> tuple[dict[str, list[Occurrence]], int]:
    files: list[str] = []
    for rel_root in SCAN_ROOTS:
        files.extend(walk_root(root, rel_root))
    if len(files) > MAX_FILES:
        raise InputError(f"more than {MAX_FILES} runtime files")
    hosts: dict[str, list[Occurrence]] = {}
    for rel in sorted(set(files)):
        text = read_regular(root, rel)
        for host, line in hosts_in_file(rel, text):
            hosts.setdefault(host, []).append(Occurrence(rel, line))
    return hosts, len(set(files))


# ------------------------------------------------------------------------------ registry


def toml_depth(text: str) -> int:
    """Rough nesting depth of arrays and inline tables outside strings."""
    depth = 0
    deepest = 0
    quote = ""
    index = 0
    while index < len(text):
        ch = text[index]
        if quote:
            if quote[0] == '"' and ch == "\\":
                index += 2
                continue
            if text.startswith(quote, index):
                index += len(quote)
                quote = ""
                continue
        elif ch in "\"'":
            quote = ch * 3 if text.startswith(ch * 3, index) else ch
            index += len(quote)
            continue
        elif ch == "#":
            end = text.find("\n", index)
            index = len(text) if end < 0 else end
            continue
        elif ch in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif ch in "]}":
            depth = max(0, depth - 1)
        index += 1
    return deepest


def line_of_host(text: str, host: str, start: int) -> int:
    pattern = re.compile(r"^\s*host\s*=\s*[\"']" + re.escape(host) + r"[\"']", re.IGNORECASE)
    lines = text.splitlines()
    for number in range(start, len(lines) + 1):
        if pattern.match(lines[number - 1]):
            return number
    return 0


def load_registry(rel: str, text: str) -> tuple[list[Entry], list[Finding]]:
    if toml_depth(text) > MAX_DEPTH:
        raise InputError(f"{rel}: TOML nested deeper than {MAX_DEPTH} levels")
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError) as err:
        raise InputError(f"{rel}: cannot parse TOML ({clip(str(err))})") from None
    findings: list[Finding] = []
    unknown_top = sorted(set(data) - {"version", "endpoint"})
    if unknown_top:
        findings.append(
            Finding(rel, 0, "invalid-entry", f"unknown top-level key {clip(unknown_top[0])}")
        )
    raw_entries = data.get("endpoint", [])
    if not isinstance(raw_entries, list):
        raise InputError(f"{rel}: 'endpoint' must be a list of tables ([[endpoint]])")
    if len(raw_entries) > MAX_ENTRIES:
        raise InputError(f"{rel}: more than {MAX_ENTRIES} entries")
    entries: list[Entry] = []
    seen: dict[str, int] = {}
    search_from = 1
    for position, raw in enumerate(raw_entries, 1):
        if not isinstance(raw, dict):
            findings.append(Finding(rel, 0, "invalid-entry", f"entry {position} is not a table"))
            continue
        host_value = raw.get("host")
        host = host_value.strip().lower().rstrip(".") if isinstance(host_value, str) else ""
        line = line_of_host(text, host, search_from) if host else 0
        if line:
            search_from = line + 1
        label = clip(host) if host else f"entry {position}"
        entry = Entry(host=host, line=line)
        if not host:
            findings.append(Finding(rel, line, "missing-field", f"entry {position} has no host"))
            entry.valid = False
        elif normalise_host(host) != host:
            findings.append(
                Finding(rel, line, "invalid-entry", f"{label}: not an external host name")
            )
            entry.valid = False
        for key in REQUIRED_FIELDS[1:]:
            value = raw.get(key)
            if value is None:
                findings.append(Finding(rel, line, "missing-field", f"{label}: no {key}"))
                entry.valid = False
            elif not isinstance(value, str) or not value.strip():
                findings.append(
                    Finding(
                        rel, line, "invalid-entry", f"{label}: {key} must be a non-empty string"
                    )
                )
                entry.valid = False
            else:
                setattr(entry, key, value.strip())
        if entry.consent and entry.consent not in CONSENT_VALUES:
            findings.append(
                Finding(
                    rel,
                    line,
                    "invalid-entry",
                    f"{label}: consent {clip(entry.consent)} is not one of "
                    + ", ".join(CONSENT_VALUES),
                )
            )
            entry.valid = False
        match = raw.get("match", "exact")
        if not isinstance(match, str) or match not in MATCH_VALUES:
            findings.append(
                Finding(rel, line, "invalid-entry", f"{label}: match must be exact or subdomains")
            )
            entry.valid = False
        else:
            entry.match = match
        where = raw.get("where", [])
        if isinstance(where, list) and all(isinstance(w, str) for w in where):
            entry.where = list(where)
        else:
            findings.append(
                Finding(rel, line, "invalid-entry", f"{label}: where must be a list of strings")
            )
            entry.valid = False
        for key in sorted(set(raw) - set(REQUIRED_FIELDS) - set(OPTIONAL_FIELDS)):
            findings.append(
                Finding(rel, line, "invalid-entry", f"{label}: unknown key {clip(key)}")
            )
            entry.valid = False
        if host:
            if host in seen:
                findings.append(Finding(rel, line, "duplicate-entry", f"{label}: listed twice"))
                entry.valid = False
            else:
                seen[host] = position
        entries.append(entry)
    return entries, findings


def lookup(host: str, entries: list[Entry]) -> Entry | None:
    best: Entry | None = None
    for entry in entries:
        if not entry.host:
            continue
        if entry.host == host:
            return entry
        if (
            entry.match == "subdomains"
            and host.endswith("." + entry.host)
            and (best is None or len(entry.host) > len(best.host))
        ):
            best = entry
    return best


# ------------------------------------------------------------------------------ CLI


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise UsageError(message)


def build_parser() -> Parser:
    parser = Parser(
        prog="network_endpoints.py",
        description=(
            "List external hosts named in the runtime code and check them against the registry."
        ),
    )
    parser.add_argument("--enable", action="store_true", help=f"run the tool (or {ENABLE_ENV}=1)")
    parser.add_argument("--root", metavar="DIR", help="repository root (default: parent of tools/)")
    parser.add_argument(
        "--registry",
        "--config",
        dest="registry",
        metavar="FILE",
        help=f"TOML registry relative to the root (default: {DEFAULT_REGISTRY})",
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    return parser


def emit(
    code: int,
    findings: list[Finding],
    summary: str,
    as_json: bool,
    hosts: list[dict[str, object]] | None = None,
    error: str = "",
) -> int:
    if as_json:
        print(
            json.dumps(
                {
                    "ok": code == 0,
                    "exit_code": code,
                    "error": error,
                    "summary": summary,
                    "hosts": hosts or [],
                    "findings": [
                        {"path": f.path, "line": f.line, "rule": f.rule, "message": f.message}
                        for f in findings
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for item in hosts or []:
            entry = item["registry"]
            assert isinstance(entry, dict)
            places = item["locations"]
            assert isinstance(places, list)
            first = places[0] if places else ""
            if item["registered"]:
                print(
                    f"{item['host']}  purpose: {entry['purpose']}  flag: {entry['flag']}  "
                    f"consent: {entry['consent']}  ({first})"
                )
            else:
                print(f"{item['host']}  NOT REGISTERED  ({first})")
        for finding in findings:
            print(finding.render(), file=sys.stderr)
        if error:
            print(f"cannot check: {error}", file=sys.stderr)
        if summary:
            print(summary)
    return code


def run(args: argparse.Namespace) -> int:
    root = Path(args.root) if args.root else ROOT
    if not root.is_dir():
        raise UsageError(f"--root {root}: not a folder")
    registry_rel = args.registry or DEFAULT_REGISTRY
    registry_text = read_regular(root, registry_rel, MAX_REGISTRY_BYTES)
    entries, findings = load_registry(registry_rel, registry_text)
    hosts, files = scan(root)
    listed: list[dict[str, object]] = []
    unknown = 0
    for host in sorted(hosts):
        places = hosts[host]
        entry = lookup(host, entries)
        registered = entry is not None and entry.valid
        if entry is None:
            unknown += 1
            first = places[0]
            findings.append(
                Finding(first.path, first.line, "unknown-host", f"{host} is not in {registry_rel}")
            )
        listed.append(
            {
                "host": host,
                "registered": registered,
                "locations": [f"{p.path}:{p.line}" for p in places[:20]],
                "registry": {
                    "host": entry.host,
                    "purpose": entry.purpose,
                    "flag": entry.flag,
                    "consent": entry.consent,
                }
                if entry is not None
                else {},
            }
        )
    for entry in entries:
        if not entry.host or not entry.valid:
            continue
        used = any(
            host == entry.host or (entry.match == "subdomains" and host.endswith("." + entry.host))
            for host in hosts
        )
        if not used:
            findings.append(
                Finding(
                    registry_rel,
                    entry.line,
                    "stale-entry",
                    f"{entry.host} is registered but not named in the runtime code",
                )
            )
    findings.sort(key=lambda f: (f.path, f.line, f.rule, f.message))
    if len(findings) > MAX_FINDINGS:
        findings = findings[:MAX_FINDINGS]
    code = 1 if findings else 0
    summary = (
        f"{files} runtime files scanned: {len(hosts)} external hosts, "
        f"{len(hosts) - unknown} registered, {unknown} unknown, "
        f"{len(entries)} registry entries, {len(findings)} findings"
    )
    return emit(code, findings, summary, args.json, listed)


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    try:
        args = build_parser().parse_args(argv)
    except UsageError:
        return 2
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 2
    as_json = args.json
    if not (args.enable or os.environ.get(ENABLE_ENV) == "1"):
        return emit(
            2,
            [],
            "",
            as_json,
            error=f"network_endpoints is off: set {ENABLE_ENV}=1 or pass --enable",
        )
    try:
        return run(args)
    except (InputError, UsageError) as err:
        return emit(2, [], "", as_json, error=str(err))
    except RecursionError:
        return emit(2, [], "", as_json, error="input nested too deeply")
    except BrokenPipeError:
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
