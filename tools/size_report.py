#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Show why a new Vilna OS image is larger than the previous one, and who brought the growth.

The tool compares two saved package lists with installed sizes (fixtures):
the list of the previous image (``--old``) and the list of the new image
(``--new``). It never runs ``rpm``, KIWI or anything else and never uses the
network; it only reads the files it is given.

Input formats (detected from the content, or forced with ``--old-format`` /
``--new-format``):

* JSON: a list of objects ``{"name": ..., "size": ...}`` or an object
  ``{"packages": [...]}``; optional fields ``version``, ``arch``, ``source``
  (or ``sourcerpm``), ``requires``, ``required_by`` and ``group``. ``size``
  is the installed size in bytes (``installsize`` is accepted as a name);
* TSV or CSV with a header row that names at least ``name`` and ``size``
  (other columns as above; dependency lists separated by commas, spaces or
  semicolons);
* ``rpm -qa --qf`` style lines without a header: ``name size``,
  ``name<TAB>size<TAB>version`` or ``name<TAB>size<TAB>version<TAB>requires``,
  as written by ``rpm -qa --qf '%{NAME}\t%{INSTALLSIZE}\t%{EVR}\t[%{REQUIRENAME} ]\n'``.
  Lines starting with ``#`` are comments.

The report gives the total size of both images, the net change (bytes, MiB
and percent), the counts of added, removed, grown, shrunk and unchanged
packages, the top contributors to the growth (added packages and packages
that grew, largest growth first), and the packages that shrank or were
removed.

Attribution ("who brought it"): when the lists carry ``requires`` or
``required_by`` data, or a separate ``--deps`` file does, or a KIWI image
description (``--kiwi``) or a root list (``--roots``) names the top-level
packages, every added or grown package is traced back along the reverse
dependencies to the top-level ("root") packages that pulled it in. Cycles
are safe (visited sets, a depth limit and a bounded search). The report
also gives the transitive size each root pulls in, and groups the growth by
source package when ``source`` is present.

The tool is off unless ``VILNA_SIZE_REPORT=1`` or ``--enable`` is given.

Exit codes: 0 the report was made and the growth is within every budget
given; 1 the growth is above ``--max-growth-mb`` / ``--max-growth-bytes``,
or the new image is above ``--max-total-mb``; 2 the tool is off, the call is
wrong, or an input cannot be read or parsed safely.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import stat
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from gettext import gettext as _
from pathlib import Path

ENV_FLAG = "VILNA_SIZE_REPORT"

MIB = 1024 * 1024
MAX_LIST_BYTES = 64 * 1024 * 1024
MAX_XML_BYTES = 4 * 1024 * 1024
MAX_PACKAGES = 200_000
MAX_JSON_DEPTH = 32
MAX_XML_DEPTH = 64
MAX_EDGES = 5_000_000
MAX_ATTR_DEPTH = 128
MAX_TRACE_VISITS = 200_000
MAX_NAME_CHARS = 256
MAX_DEPS_PER_PACKAGE = 20_000
MAX_TOP = 10_000
MAX_SIZE = 1 << 60

FORMATS = ("auto", "json", "tsv", "csv", "rpm")
INT_RE = re.compile(r"^[0-9]+$")
DEP_SPLIT_RE = re.compile(r"[,;\s]+")
NAME_BAD_RE = re.compile(r"[\s|,;\x00-\x1f\x7f]")
SOURCE_RPM_RE = re.compile(r"^(?P<name>.+)-[^-]+-[^-]+\.(?:src|nosrc)\.rpm$")

SIZE_KEYS = ("size", "installsize", "installed_size", "size_bytes")
SOURCE_KEYS = ("source", "sourcerpm", "source_rpm", "sourcerpm_name")


class InputError(Exception):
    """An input cannot be read or parsed safely."""


@dataclass
class Package:
    name: str
    size: int
    version: str = ""
    arch: str = ""
    source: str = ""
    group: str = ""
    requires: set[str] = field(default_factory=set)
    required_by: set[str] = field(default_factory=set)


@dataclass
class PackageList:
    packages: dict[str, Package]
    fmt: str
    has_deps: bool
    path: str


# ------------------------------------------------------------------ safe reading


def read_regular(path: Path, limit: int) -> bytes:
    """Read a regular file without following a symlink, at most ``limit`` bytes."""
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise InputError(
            _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror)
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("{path} is a symbolic link").format(path=path))
    if not stat.S_ISREG(info.st_mode):
        raise InputError(_("{path} is not a regular file").format(path=path))
    if info.st_size > limit:
        raise InputError(_("{path} is larger than {limit} bytes").format(path=path, limit=limit))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise InputError(
            _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror)
        ) from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError(_("{path} is not a regular file").format(path=path))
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
            _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror)
        ) from exc
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if b"\x00" in data:
        raise InputError(_("{path} contains a NUL byte").format(path=path))
    return data


def decode(data: bytes, path: Path) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(_("{path} is not UTF-8").format(path=path)) from exc


# ------------------------------------------------------------------ validation


def check_name(value: object, path: str, where: str) -> str:
    if not isinstance(value, str):
        raise InputError(
            _("{path}: {where}: package name is not a string").format(path=path, where=where)
        )
    name = value.strip()
    if not name:
        raise InputError(_("{path}: {where}: empty package name").format(path=path, where=where))
    if len(name) > MAX_NAME_CHARS:
        raise InputError(
            _("{path}: {where}: package name longer than {n} characters").format(
                path=path, where=where, n=MAX_NAME_CHARS
            )
        )
    if NAME_BAD_RE.search(name):
        raise InputError(
            _("{path}: {where}: package name has whitespace or a control character").format(
                path=path, where=where
            )
        )
    return name


def check_size(value: object, path: str, where: str) -> int:
    """A size is a non-negative whole number of bytes; anything else is refused."""
    if isinstance(value, bool):
        raise InputError(_("{path}: {where}: size is a boolean").format(path=path, where=where))
    if isinstance(value, int):
        size = value
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise InputError(
                _("{path}: {where}: size is not a finite number").format(path=path, where=where)
            )
        raise InputError(
            _("{path}: {where}: size is not a whole number").format(path=path, where=where)
        )
    elif isinstance(value, str):
        text = value.strip()
        if text[:1] == "-":
            raise InputError(_("{path}: {where}: size is negative").format(path=path, where=where))
        if not INT_RE.match(text):
            raise InputError(
                _("{path}: {where}: size {value} is not a whole number of bytes").format(
                    path=path, where=where, value=repr(text[:40])
                )
            )
        if len(text) > 20:
            raise InputError(_("{path}: {where}: size is too large").format(path=path, where=where))
        size = int(text)
    else:
        raise InputError(_("{path}: {where}: size is missing").format(path=path, where=where))
    if size < 0:
        raise InputError(_("{path}: {where}: size is negative").format(path=path, where=where))
    if size > MAX_SIZE:
        raise InputError(_("{path}: {where}: size is too large").format(path=path, where=where))
    return size


def optional_text(value: object, path: str, where: str, key: str) -> str:
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise InputError(
            _("{path}: {where}: {key} is not a string").format(path=path, where=where, key=key)
        )
    text = str(value).strip()
    if len(text) > 4 * MAX_NAME_CHARS:
        raise InputError(
            _("{path}: {where}: {key} is too long").format(path=path, where=where, key=key)
        )
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise InputError(
            _("{path}: {where}: {key} has a control character").format(
                path=path, where=where, key=key
            )
        )
    return text


def dep_names(value: object, path: str, where: str, key: str) -> tuple[set[str], bool]:
    """Dependency names from a list or a separated string; (names, field present)."""
    if value is None:
        return set(), False
    items: list[object]
    if isinstance(value, str):
        items = [p for p in DEP_SPLIT_RE.split(value.strip()) if p]
    elif isinstance(value, list):
        items = list(value)
    else:
        raise InputError(
            _("{path}: {where}: {key} is not a list or a string").format(
                path=path, where=where, key=key
            )
        )
    if len(items) > MAX_DEPS_PER_PACKAGE:
        raise InputError(
            _("{path}: {where}: more than {n} entries in {key}").format(
                path=path, where=where, n=MAX_DEPS_PER_PACKAGE, key=key
            )
        )
    names = set()
    for item in items:
        # rpm capabilities such as "libc.so.6()(64bit)" or "rpmlib(Foo)" are
        # kept as written; only names of packages in the list are followed.
        names.add(check_name(item, path, where))
    return names, True


def source_name(source: str) -> str:
    """``foo-1.2-3.1.src.rpm`` -> ``foo``; other values are returned unchanged."""
    match = SOURCE_RPM_RE.match(source)
    return match.group("name") if match else source


class Collector:
    """Collects packages of one list and refuses duplicates."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.packages: dict[str, Package] = {}
        self.has_deps = False

    def add(self, pkg: Package, deps_present: bool, where: str) -> None:
        if pkg.name in self.packages:
            raise InputError(
                _("{path}: {where}: duplicate package {name}").format(
                    path=self.path, where=where, name=pkg.name
                )
            )
        if len(self.packages) >= MAX_PACKAGES:
            raise InputError(
                _("{path}: more than {n} packages").format(path=self.path, n=MAX_PACKAGES)
            )
        self.packages[pkg.name] = pkg
        self.has_deps = self.has_deps or deps_present


# ------------------------------------------------------------------ JSON


def json_depth(text: str) -> int:
    """Deepest nesting of arrays and objects, counted without parsing or recursion."""
    depth = 0
    deepest = 0
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            deepest = max(deepest, depth)
            if deepest > MAX_JSON_DEPTH:
                return deepest
        elif ch in "]}":
            depth -= 1
    return deepest


def reject_constant(name: str) -> object:
    raise ValueError(f"constant {name}")


def no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {key!r}")
        out[key] = value
    return out


def parse_json(text: str, path: str) -> PackageList:
    depth = json_depth(text)
    if depth > MAX_JSON_DEPTH:
        raise InputError(
            _("{path}: JSON is nested deeper than {n} levels").format(path=path, n=MAX_JSON_DEPTH)
        )
    try:
        data = json.loads(text, parse_constant=reject_constant, object_pairs_hook=no_duplicate_keys)
    except RecursionError as exc:
        raise InputError(_("{path}: JSON is nested too deeply").format(path=path)) from exc
    except ValueError as exc:
        raise InputError(
            _("{path}: invalid JSON: {reason}").format(path=path, reason=str(exc)[:120])
        ) from exc
    if isinstance(data, dict):
        if "packages" not in data:
            raise InputError(_("{path}: JSON object without a 'packages' list").format(path=path))
        rows = data["packages"]
    else:
        rows = data
    if not isinstance(rows, list):
        raise InputError(_("{path}: 'packages' is not a list").format(path=path))
    collector = Collector(path)
    for index, row in enumerate(rows, 1):
        where = f"item {index}"
        if not isinstance(row, dict):
            raise InputError(
                _("{path}: {where}: package is not an object").format(path=path, where=where)
            )
        if "name" not in row:
            raise InputError(
                _("{path}: {where}: package without a name").format(path=path, where=where)
            )
        name = check_name(row["name"], path, where)
        size_value = None
        for key in SIZE_KEYS:
            if key in row:
                size_value = row[key]
                break
        size = check_size(size_value, path, f"{where} ({name})")
        source = ""
        for key in SOURCE_KEYS:
            if key in row:
                source = optional_text(row[key], path, where, key)
                break
        requires, req_present = dep_names(row.get("requires"), path, where, "requires")
        required_by, by_present = dep_names(row.get("required_by"), path, where, "required_by")
        pkg = Package(
            name=name,
            size=size,
            version=optional_text(row.get("version"), path, where, "version"),
            arch=optional_text(row.get("arch"), path, where, "arch"),
            source=source_name(source),
            group=optional_text(row.get("group"), path, where, "group"),
            requires=requires,
            required_by=required_by,
        )
        collector.add(pkg, req_present or by_present, where)
    return PackageList(collector.packages, "json", collector.has_deps, path)


# ------------------------------------------------------------------ text formats

HEADER_ALIASES = {
    "name": "name",
    "package": "name",
    "n": "name",
    "size": "size",
    "installsize": "size",
    "installed_size": "size",
    "size_bytes": "size",
    "version": "version",
    "evr": "version",
    "arch": "arch",
    "source": "source",
    "sourcerpm": "source",
    "source_rpm": "source",
    "requires": "requires",
    "required_by": "required_by",
    "requiredby": "required_by",
    "group": "group",
}


def content_lines(text: str) -> list[tuple[int, str]]:
    out = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        out.append((number, line))
    return out


def detect_format(text: str) -> str:
    stripped = text.lstrip()
    if stripped[:1] in ("[", "{"):
        return "json"
    lines = content_lines(text)
    if not lines:
        return "rpm"
    first = lines[0][1]
    for delim, fmt in (("\t", "tsv"), (",", "csv")):
        if delim in first:
            cells = [c.strip().lower() for c in first.split(delim)]
            names = {HEADER_ALIASES.get(c, "") for c in cells}
            return fmt if {"name", "size"} <= names else "rpm"
    return "rpm"


def header_map(cells: list[str], path: str) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for index, cell in enumerate(cells):
        key = HEADER_ALIASES.get(cell.strip().lower())
        if key is None:
            continue
        if key in mapping:
            raise InputError(
                _("{path}: header names the column {key} twice").format(path=path, key=key)
            )
        mapping[key] = index
    if "name" not in mapping or "size" not in mapping:
        raise InputError(_("{path}: header without 'name' and 'size' columns").format(path=path))
    return mapping


def parse_delimited(text: str, path: str, fmt: str) -> PackageList:
    delim = "\t" if fmt == "tsv" else ","
    collector = Collector(path)
    mapping: dict[str, int] | None = None
    deps_column = False
    lines = content_lines(text)
    for position, (number, line) in enumerate(lines):
        where = f"line {number}"
        try:
            rows = list(csv.reader(io.StringIO(line), delimiter=delim))
        except csv.Error as exc:
            raise InputError(
                _("{path}: {where}: cannot parse: {reason}").format(
                    path=path, where=where, reason=exc
                )
            ) from exc
        cells = rows[0] if rows else []
        if position == 0:
            names = {HEADER_ALIASES.get(c.strip().lower(), "") for c in cells}
            if {"name", "size"} <= names:
                mapping = header_map(cells, path)
                deps_column = "requires" in mapping or "required_by" in mapping
                continue
        if mapping is not None:
            if len(cells) <= max(mapping.values()):
                raise InputError(
                    _("{path}: {where}: fewer columns than the header").format(
                        path=path, where=where
                    )
                )
            get = {k: cells[i] for k, i in mapping.items()}
        else:
            if not cells:
                continue
            get = {"name": cells[0], "size": cells[1] if len(cells) > 1 else None}
            if len(cells) > 2:
                get["version"] = cells[2]
            if len(cells) > 3:
                get["requires"] = delim.join(cells[3:])
                deps_column = True
            if len(cells) > 4 and fmt == "tsv":
                get["source"] = cells[4]
        if get.get("size") is None and "size" not in get:
            raise InputError(_("{path}: {where}: no size column").format(path=path, where=where))
        name = check_name(get["name"], path, where)
        size = check_size(get.get("size"), path, f"{where} ({name})")
        requires, req_present = dep_names(get.get("requires"), path, where, "requires")
        required_by, by_present = dep_names(get.get("required_by"), path, where, "required_by")
        pkg = Package(
            name=name,
            size=size,
            version=optional_text(get.get("version"), path, where, "version"),
            arch=optional_text(get.get("arch"), path, where, "arch"),
            source=source_name(optional_text(get.get("source"), path, where, "source")),
            group=optional_text(get.get("group"), path, where, "group"),
            requires=requires,
            required_by=required_by,
        )
        collector.add(pkg, req_present or by_present, where)
    return PackageList(collector.packages, fmt, collector.has_deps or deps_column, path)


def parse_rpm(text: str, path: str) -> PackageList:
    """Lines of ``rpm -qa --qf``: whitespace separated, dependencies in the 4th field."""
    collector = Collector(path)
    for number, line in content_lines(text):
        where = f"line {number}"
        if "\t" in line:
            fields = [f.strip() for f in line.split("\t")]
            while fields and fields[-1] == "":
                fields.pop()
        else:
            fields = [f.strip() for f in line.split(None, 2)]
            if len(fields) == 3:
                fields = fields[:2] + fields[2].split(None, 1)
        if len(fields) < 2:
            raise InputError(
                _("{path}: {where}: expected 'name size'").format(path=path, where=where)
            )
        if len(fields) > 5:
            raise InputError(
                _("{path}: {where}: more than 5 fields").format(path=path, where=where)
            )
        name = check_name(fields[0], path, where)
        size = check_size(fields[1], path, f"{where} ({name})")
        requires, present = dep_names(
            fields[3] if len(fields) > 3 else None, path, where, "requires"
        )
        pkg = Package(
            name=name,
            size=size,
            version=optional_text(fields[2], path, where, "version") if len(fields) > 2 else "",
            source=source_name(optional_text(fields[4], path, where, "source"))
            if len(fields) > 4
            else "",
            requires=requires,
        )
        collector.add(pkg, present, where)
    return PackageList(collector.packages, "rpm", collector.has_deps, path)


def load_list(path: Path, fmt: str) -> PackageList:
    text = decode(read_regular(path, MAX_LIST_BYTES), path)
    shown = str(path)
    if fmt == "auto":
        fmt = detect_format(text)
    if fmt == "json":
        return parse_json(text, shown)
    if fmt in ("tsv", "csv"):
        return parse_delimited(text, shown, fmt)
    return parse_rpm(text, shown)


# ------------------------------------------------------------------ roots and manifests


def parse_roots(text: str, path: str) -> list[str]:
    roots: list[str] = []
    for number, line in content_lines(text):
        for token in line.split():
            roots.append(check_name(token, path, f"line {number}"))
    return roots


def xml_depth_ok(root: ET.Element) -> bool:
    stack = [(root, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_XML_DEPTH:
            return False
        stack.extend((child, depth + 1) for child in node)
    return True


def parse_kiwi(text: str, path: str) -> list[str]:
    """Top-level entries of a KIWI description: <package> and <namedCollection> names.

    Lists of type ``delete`` and ``uninstall`` are left out; the ``bootstrap``
    packages are part of the image too.
    """
    lowered = text.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise InputError(_("{path}: XML with a DOCTYPE or ENTITY is refused").format(path=path))
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise InputError(
            _("{path}: invalid XML: {reason}").format(path=path, reason=str(exc)[:120])
        ) from exc
    if not xml_depth_ok(root):
        raise InputError(
            _("{path}: XML is nested deeper than {n} levels").format(path=path, n=MAX_XML_DEPTH)
        )
    if root.tag != "image":
        raise InputError(_("{path}: not a KIWI image description").format(path=path))
    names: list[str] = []
    for block in root.findall("packages"):
        if (block.get("type") or "image") in ("delete", "uninstall"):
            continue
        for child in block:
            if child.tag in ("package", "namedCollection"):
                name = child.get("name")
                if name:
                    names.append(check_name(name, path, f"<{child.tag}>"))
    return names


def load_roots_file(path: Path) -> list[str]:
    text = decode(read_regular(path, MAX_XML_BYTES), path)
    return parse_roots(text, str(path))


def load_kiwi(path: Path) -> list[str]:
    text = decode(read_regular(path, MAX_XML_BYTES), path)
    return parse_kiwi(text, str(path))


# ------------------------------------------------------------------ dependency graph


@dataclass
class Graph:
    """requires[p] = packages of the new list that p needs; requirers is the reverse."""

    requires: dict[str, set[str]]
    requirers: dict[str, set[str]]
    edges: int


def build_graph(new: PackageList, old: PackageList, deps: PackageList | None) -> Graph:
    known = set(new.packages)
    requires: dict[str, set[str]] = {name: set() for name in known}
    requirers: dict[str, set[str]] = {name: set() for name in known}
    edges = 0

    def link(a: str, b: str) -> None:
        nonlocal edges
        if a in known and b in known and a != b and b not in requires[a]:
            requires[a].add(b)
            requirers[b].add(a)
            edges += 1
            if edges > MAX_EDGES:
                raise InputError(_("more than {n} dependency edges").format(n=MAX_EDGES))

    for source in (new, old, deps):
        if source is None:
            continue
        for pkg in source.packages.values():
            for dep in pkg.requires:
                link(pkg.name, dep)
            for parent in pkg.required_by:
                link(parent, pkg.name)
    return Graph(requires, requirers, edges)


def find_roots(
    new: PackageList, graph: Graph, explicit: list[str] | None, notes: list[str]
) -> tuple[list[str], str]:
    """Root packages of the new image and where they came from."""
    if explicit is not None:
        roots: list[str] = []
        missing: list[str] = []
        for name in explicit:
            if name in new.packages:
                if name not in roots:
                    roots.append(name)
            elif name not in missing:
                missing.append(name)
        if missing:
            notes.append(
                _("{n} root entries are not packages of the new image (for example {name})").format(
                    n=len(missing), name=missing[0]
                )
            )
        if not roots and missing:
            notes.append(
                _("none of the manifest entries is a package of the new image; ")
                + _("roots are the packages not required by any package instead")
            )
            return sorted(name for name in new.packages if not graph.requirers[name]), (
                "not required by any package"
            )
        return sorted(roots), "manifest"
    roots = sorted(name for name in new.packages if not graph.requirers[name])
    return roots, "not required by any package"


def trace_roots(
    start: str, roots: set[str], graph: Graph, notes: set[str]
) -> tuple[list[str], list[list[str]]]:
    """Roots that reach ``start`` through reverse dependencies, with one path each.

    Breadth-first search upwards with a visited set (cycles are safe), bounded
    by MAX_ATTR_DEPTH and MAX_TRACE_VISITS. When the search stops at the depth
    limit, or never meets a root (a cycle of packages that no root requires),
    the deepest packages found stand in for the roots.
    """
    if start in roots:
        return [start], [[start]]
    parent: dict[str, str | None] = {start: None}
    frontier = [start]
    found: list[str] = []
    depth = 0
    cut = False
    while frontier and not found:
        depth += 1
        if depth > MAX_ATTR_DEPTH:
            cut = True
            break
        nxt: list[str] = []
        for node in frontier:
            for up in sorted(graph.requirers[node]):
                if up in parent:
                    continue
                if len(parent) >= MAX_TRACE_VISITS:
                    cut = True
                    break
                parent[up] = node
                if up in roots:
                    found.append(up)
                else:
                    nxt.append(up)
            if len(parent) >= MAX_TRACE_VISITS:
                break
        if cut:
            break
        frontier = nxt

    def path_of(node: str) -> list[str]:
        path = [node]
        while parent[path[-1]] is not None:
            up = parent[path[-1]]
            assert up is not None
            path.append(up)
        return path

    if found:
        if cut:
            notes.add(_("attribution search hit a limit; some roots may be missing"))
        return sorted(found), [path_of(r) for r in sorted(found)]
    # No root found: take the packages at the top of the explored part.
    tops = [n for n in parent if not any(u in parent for u in graph.requirers[n])]
    if not tops:
        tops = [start]
    if cut:
        notes.add(_("attribution search hit a limit; some roots may be missing"))
    else:
        notes.add(_("some packages are only reached from a dependency cycle without a root"))
    tops = sorted(tops)
    return tops, [path_of(t) for t in tops]


def descendants(root: str, graph: Graph) -> set[str]:
    """Every package reachable from ``root`` through requires, ``root`` included."""
    seen = {root}
    stack = [root]
    while stack:
        node = stack.pop()
        for dep in graph.requires[node]:
            if dep not in seen:
                seen.add(dep)
                stack.append(dep)
    return seen


# ------------------------------------------------------------------ comparison


@dataclass
class Change:
    name: str
    status: str  # added, removed, grown, shrunk, unchanged
    old: int | None
    new: int | None
    old_version: str = ""
    new_version: str = ""
    source: str = ""

    @property
    def delta(self) -> int:
        return (self.new or 0) - (self.old or 0)


def compare(old: PackageList, new: PackageList) -> list[Change]:
    changes = []
    for name in sorted(set(old.packages) | set(new.packages)):
        o = old.packages.get(name)
        n = new.packages.get(name)
        if o is None and n is not None:
            status = "added"
        elif n is None and o is not None:
            status = "removed"
        elif o is not None and n is not None and n.size > o.size:
            status = "grown"
        elif o is not None and n is not None and n.size < o.size:
            status = "shrunk"
        else:
            status = "unchanged"
        src = (n.source if n is not None and n.source else "") or (
            o.source if o is not None else ""
        )
        changes.append(
            Change(
                name=name,
                status=status,
                old=o.size if o is not None else None,
                new=n.size if n is not None else None,
                old_version=o.version if o is not None else "",
                new_version=n.version if n is not None else "",
                source=src,
            )
        )
    return changes


@dataclass
class Report:
    old: PackageList
    new: PackageList
    changes: list[Change]
    top: int
    attribution: dict[str, dict[str, object]]
    roots_origin: str
    root_sizes: list[dict[str, object]]
    by_source: list[dict[str, object]]
    notes: list[str]
    budgets: list[dict[str, object]]

    @property
    def old_total(self) -> int:
        return sum(p.size for p in self.old.packages.values())

    @property
    def new_total(self) -> int:
        return sum(p.size for p in self.new.packages.values())

    def counts(self) -> dict[str, int]:
        out = {k: 0 for k in ("added", "removed", "grown", "shrunk", "unchanged")}
        for c in self.changes:
            out[c.status] += 1
        return out

    def contributors(self) -> list[Change]:
        grown = [c for c in self.changes if c.delta > 0 and c.status in ("added", "grown")]
        return sorted(grown, key=lambda c: (-c.delta, c.name))

    def reductions(self) -> list[Change]:
        shrunk = [c for c in self.changes if c.delta < 0]
        return sorted(shrunk, key=lambda c: (c.delta, c.name))

    @property
    def over_budget(self) -> bool:
        return any(b["exceeded"] for b in self.budgets)


def percent(delta: int, base: int) -> float | None:
    if base == 0:
        return None
    return round(delta * 100.0 / base, 2)


def build_report(
    old: PackageList,
    new: PackageList,
    deps: PackageList | None,
    explicit_roots: list[str] | None,
    top: int,
    budgets: dict[str, float | int | None],
) -> Report:
    notes: list[str] = []
    changes = compare(old, new)
    report = Report(old, new, changes, top, {}, "", [], [], notes, [])
    has_deps = new.has_deps or old.has_deps or (deps is not None and deps.has_deps)
    if has_deps or explicit_roots is not None:
        graph = build_graph(new, old, deps)
        if not has_deps:
            notes.append(
                _("no dependency data: attribution only says whether a package is a root itself")
            )
        roots, origin = find_roots(new, graph, explicit_roots, notes)
        report.roots_origin = origin
        root_set = set(roots)
        soft: set[str] = set()
        for c in report.contributors():
            found, paths = trace_roots(c.name, root_set, graph, soft)
            report.attribution[c.name] = {
                "roots": found,
                "paths": paths,
                "is_root": c.name in root_set,
            }
        notes.extend(sorted(soft))
        for root in roots:
            reach_new = descendants(root, graph)
            size_new = sum(new.packages[p].size for p in reach_new)
            size_old = sum(old.packages[p].size for p in reach_new if p in old.packages)
            growth = sum(c.delta for c in changes if c.name in reach_new and c.delta > 0)
            report.root_sizes.append(
                {
                    "root": root,
                    "packages": len(reach_new),
                    "size_new": size_new,
                    "size_old": size_old,
                    "delta": size_new - size_old,
                    "growth": growth,
                }
            )
        report.root_sizes.sort(key=lambda r: (-int(str(r["growth"])), str(r["root"])))
    else:
        notes.append(
            _(
                "no requires/required_by data, --deps, --roots or --kiwi given: "
                "no attribution of who brought the growth"
            )
        )
    if any(c.source for c in changes):
        groups: dict[str, dict[str, object]] = {}
        for c in changes:
            key = c.source or c.name
            g = groups.setdefault(
                key, {"source": key, "added": 0, "removed": 0, "delta": 0, "growth": 0}
            )
            g["delta"] = as_int(g["delta"]) + c.delta
            if c.delta > 0:
                g["growth"] = as_int(g["growth"]) + c.delta
            if c.status == "added":
                g["added"] = as_int(g["added"]) + 1
            elif c.status == "removed":
                g["removed"] = as_int(g["removed"]) + 1
        report.by_source = sorted(
            (g for g in groups.values() if g["delta"] != 0),
            key=lambda g: (-as_int(g["growth"]), str(g["source"])),
        )
    net = report.new_total - report.old_total
    max_growth_bytes = budgets.get("max_growth_bytes")
    max_growth_mb = budgets.get("max_growth_mb")
    max_total_mb = budgets.get("max_total_mb")
    if max_growth_bytes is not None:
        report.budgets.append(
            {
                "budget": "max_growth_bytes",
                "limit": int(max_growth_bytes),
                "value": net,
                "exceeded": net > int(max_growth_bytes),
            }
        )
    if max_growth_mb is not None:
        limit = float(max_growth_mb) * MIB
        report.budgets.append(
            {
                "budget": "max_growth_mb",
                "limit": float(max_growth_mb),
                "value": round(net / MIB, 3),
                "exceeded": net > limit,
            }
        )
    if max_total_mb is not None:
        limit = float(max_total_mb) * MIB
        report.budgets.append(
            {
                "budget": "max_total_mb",
                "limit": float(max_total_mb),
                "value": round(report.new_total / MIB, 3),
                "exceeded": report.new_total > limit,
            }
        )
    return report


def as_int(value: object) -> int:
    return int(str(value))


# ------------------------------------------------------------------ output


def mib(size: int) -> str:
    return f"{size / MIB:.2f}"


def signed(size: int) -> str:
    return f"{size:+d}"


def signed_mib(size: int) -> str:
    return f"{size / MIB:+.2f}"


def md(text: object) -> str:
    return str(text).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def pct_text(value: float | None) -> str:
    return _("n/a") if value is None else f"{value:+.2f}%"


def size_cell(value: int | None) -> str:
    return "-" if value is None else str(value)


def roots_text(report: Report, name: str) -> str:
    info = report.attribution.get(name)
    if info is None:
        return ""
    roots = info["roots"]
    text = ", ".join(str(r) for r in roots) if isinstance(roots, list) else ""
    if info.get("is_root"):
        text += " " + _("(top-level)")
    return text


def summary_rows(report: Report) -> list[tuple[str, str]]:
    counts = report.counts()
    net = report.new_total - report.old_total
    rows = [
        (_("Old image"), f"{report.old_total} ({mib(report.old_total)} MiB)"),
        (_("New image"), f"{report.new_total} ({mib(report.new_total)} MiB)"),
        (
            _("Net change"),
            f"{signed(net)} bytes "
            f"({signed_mib(net)} MiB, {pct_text(percent(net, report.old_total))})",
        ),
        (_("Packages in old image"), str(len(report.old.packages))),
        (_("Packages in new image"), str(len(report.new.packages))),
        (_("Added"), str(counts["added"])),
        (_("Removed"), str(counts["removed"])),
        (_("Grown"), str(counts["grown"])),
        (_("Shrunk"), str(counts["shrunk"])),
        (_("Unchanged"), str(counts["unchanged"])),
    ]
    for b in report.budgets:
        state = _("exceeded") if b["exceeded"] else _("within budget")
        rows.append((_("Budget {name}").format(name=b["budget"]), f"{b['limit']}: {state}"))
    return rows


def table(head: list[str], rows: list[list[object]]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "| " + " | ".join(["---"] * len(head)) + " |"]
    out += ["| " + " | ".join(md(x) for x in row) + " |" for row in rows]
    return out


def render_markdown(report: Report) -> str:
    lines = [_("# Image size report"), ""]
    lines += table([_("Item"), _("Value")], [[k, v] for k, v in summary_rows(report)])
    attribution = bool(report.roots_origin)
    contributors = report.contributors()
    lines += ["", _("## Top contributors to growth"), ""]
    if contributors:
        head = [_("Package"), _("Change"), _("Old bytes"), _("New bytes"), _("Delta bytes")]
        head += [_("Delta MiB")]
        if attribution:
            head.append(_("Brought by"))
        rows: list[list[object]] = []
        for c in contributors[: report.top]:
            row: list[object] = [
                c.name,
                _(c.status),
                size_cell(c.old),
                size_cell(c.new),
                signed(c.delta),
                signed_mib(c.delta),
            ]
            if attribution:
                row.append(roots_text(report, c.name))
            rows.append(row)
        lines += table(head, rows)
        if len(contributors) > report.top:
            lines += ["", _("+{n} more").format(n=len(contributors) - report.top)]
    else:
        lines.append(_("No package was added or grew."))
    reductions = report.reductions()
    lines += ["", _("## Packages that shrank or were removed"), ""]
    if reductions:
        head = [_("Package"), _("Change"), _("Old bytes"), _("New bytes"), _("Delta bytes")]
        lines += table(
            head,
            [
                [c.name, _(c.status), size_cell(c.old), size_cell(c.new), signed(c.delta)]
                for c in reductions[: report.top]
            ],
        )
        if len(reductions) > report.top:
            lines += ["", _("+{n} more").format(n=len(reductions) - report.top)]
    else:
        lines.append(_("No package shrank or was removed."))
    if attribution:
        lines += [
            "",
            _("## Who brought the growth"),
            "",
            _("Roots: {origin}.").format(origin=_(report.roots_origin)),
            "",
        ]
        if report.attribution:
            rows = []
            for c in contributors[: report.top]:
                paths = report.attribution[c.name]["paths"]
                plist = paths if isinstance(paths, list) else []
                path_text = "; ".join(" -> ".join(p) for p in plist[:3])
                if len(plist) > 3:
                    path_text += " " + _("+{n} more").format(n=len(plist) - 3)
                rows.append([c.name, signed(c.delta), roots_text(report, c.name), path_text])
            lines += table([_("Package"), _("Delta bytes"), _("Brought by"), _("Path")], rows)
        else:
            lines.append(_("No package was added or grew."))
        lines += ["", _("## Size pulled in by each root"), ""]
        if report.root_sizes:
            head = [
                _("Root"),
                _("Packages"),
                _("New bytes"),
                _("Old bytes"),
                _("Delta bytes"),
                _("Growth bytes"),
            ]
            lines += table(
                head,
                [
                    [
                        r["root"],
                        r["packages"],
                        r["size_new"],
                        r["size_old"],
                        signed(as_int(r["delta"])),
                        signed(as_int(r["growth"])),
                    ]
                    for r in report.root_sizes[: report.top]
                ],
            )
            if len(report.root_sizes) > report.top:
                lines += ["", _("+{n} more").format(n=len(report.root_sizes) - report.top)]
        else:
            lines.append(_("No roots found."))
    if report.by_source:
        lines += ["", _("## Growth by source package"), ""]
        head = [_("Source"), _("Added"), _("Removed"), _("Delta bytes"), _("Growth bytes")]
        lines += table(
            head,
            [
                [
                    g["source"],
                    g["added"],
                    g["removed"],
                    signed(as_int(g["delta"])),
                    signed(as_int(g["growth"])),
                ]
                for g in report.by_source[: report.top]
            ],
        )
    if report.notes:
        lines += ["", _("## Notes"), ""] + [f"- {md(n)}" for n in report.notes]
    return "\n".join(lines) + "\n"


def render_text(report: Report) -> str:
    lines = [f"{k}: {v}" for k, v in summary_rows(report)]
    attribution = bool(report.roots_origin)
    lines += ["", _("Top contributors to growth:")]
    for c in report.contributors()[: report.top]:
        parts = [c.name, c.status, size_cell(c.old), size_cell(c.new), signed(c.delta)]
        if attribution:
            parts.append(roots_text(report, c.name))
        lines.append("\t".join(parts))
    lines += ["", _("Packages that shrank or were removed:")]
    for c in report.reductions()[: report.top]:
        lines.append(
            "\t".join([c.name, c.status, size_cell(c.old), size_cell(c.new), signed(c.delta)])
        )
    if attribution and report.root_sizes:
        lines += ["", _("Size pulled in by each root:")]
        for r in report.root_sizes[: report.top]:
            lines.append(
                "\t".join(
                    [
                        str(r["root"]),
                        str(r["packages"]),
                        str(r["size_new"]),
                        str(r["size_old"]),
                        signed(as_int(r["delta"])),
                    ]
                )
            )
    if report.by_source:
        lines += ["", _("Growth by source package:")]
        for g in report.by_source[: report.top]:
            lines.append("\t".join([str(g["source"]), signed(as_int(g["delta"]))]))
    lines += [f"note: {n}" for n in report.notes]
    return "\n".join(lines) + "\n"


def render_json(report: Report) -> str:
    net = report.new_total - report.old_total

    def change_json(c: Change) -> dict[str, object]:
        out: dict[str, object] = {
            "name": c.name,
            "status": c.status,
            "old": c.old,
            "new": c.new,
            "delta": c.delta,
            "old_version": c.old_version,
            "new_version": c.new_version,
            "source": c.source,
        }
        if c.name in report.attribution:
            out["brought_by"] = report.attribution[c.name]["roots"]
            out["paths"] = report.attribution[c.name]["paths"]
        return out

    data = {
        "summary": {
            "old_total_bytes": report.old_total,
            "new_total_bytes": report.new_total,
            "net_change_bytes": net,
            "net_change_mib": round(net / MIB, 3),
            "net_change_percent": percent(net, report.old_total),
            "old_packages": len(report.old.packages),
            "new_packages": len(report.new.packages),
            **report.counts(),
        },
        "inputs": {
            "old": {"path": report.old.path, "format": report.old.fmt},
            "new": {"path": report.new.path, "format": report.new.fmt},
        },
        "top_contributors": [change_json(c) for c in report.contributors()[: report.top]],
        "reductions": [change_json(c) for c in report.reductions()[: report.top]],
        "changes": [change_json(c) for c in report.changes],
        "attribution": {
            "available": bool(report.roots_origin),
            "roots_origin": report.roots_origin,
            "roots": report.root_sizes,
        },
        "by_source": report.by_source,
        "budgets": report.budgets,
        "over_budget": report.over_budget,
        "notes": report.notes,
    }
    return json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


# ------------------------------------------------------------------ CLI


def non_negative_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(_("not a number: {text}").format(text=text)) from exc
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(
            _("must be a finite number that is not negative: {text}").format(text=text)
        )
    return value


def non_negative_int(text: str) -> int:
    if not INT_RE.match(text.strip()):
        raise argparse.ArgumentTypeError(
            _("must be a whole number that is not negative: {text}").format(text=text)
        )
    return int(text.strip())


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        print(_("error: {message}").format(message=message), file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> Parser:
    parser = Parser(
        prog="size_report.py",
        description=_(
            "Compare two package lists with sizes and show why the new image is larger "
            "and who brought the growth."
        ),
    )
    parser.add_argument("lists", nargs="*", metavar="LIST", help=_("old and new package lists"))
    parser.add_argument(
        "--enable",
        action="store_true",
        help=_("run even when {flag} is not 1").format(flag=ENV_FLAG),
    )
    parser.add_argument("--old", type=Path, help=_("package list of the previous image"))
    parser.add_argument("--new", type=Path, help=_("package list of the new image"))
    for side in ("old", "new"):
        parser.add_argument(
            f"--{side}-format",
            choices=FORMATS,
            default="auto",
            help=_("format of the {side} list (default: auto)").format(side=side),
        )
    parser.add_argument(
        "--deps",
        type=Path,
        help=_("extra dependency data (same formats, with requires or required_by)"),
    )
    parser.add_argument("--deps-format", choices=FORMATS, default="auto")
    parser.add_argument(
        "--roots", type=Path, help=_("file with the names of the top-level packages, one per line")
    )
    parser.add_argument(
        "--kiwi",
        type=Path,
        action="append",
        default=[],
        help=_("KIWI image description whose <package> and <namedCollection> entries are roots"),
    )
    parser.add_argument(
        "--top",
        type=non_negative_int,
        default=10,
        help=_("how many rows to show in each table (default: 10)"),
    )
    parser.add_argument("--max-growth-mb", type=non_negative_float, help=_("growth budget in MiB"))
    parser.add_argument(
        "--max-growth-bytes", type=non_negative_int, help=_("growth budget in bytes")
    )
    parser.add_argument(
        "--max-total-mb", type=non_negative_float, help=_("size budget of the new image in MiB")
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "text", "json"),
        default="markdown",
        help=_("output format (default: markdown)"),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.enable and os.environ.get(ENV_FLAG, "") != "1":
        print(
            _("size_report is off: set {flag}=1 or pass --enable").format(flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    old_path, new_path = args.old, args.new
    if args.lists:
        if len(args.lists) != 2 or old_path is not None or new_path is not None:
            print(
                _(
                    "error: give the old and new lists either as two arguments or with "
                    "--old and --new"
                ),
                file=sys.stderr,
            )
            return 2
        old_path, new_path = Path(args.lists[0]), Path(args.lists[1])
    if old_path is None or new_path is None:
        print(_("error: the old and the new package list are both needed"), file=sys.stderr)
        return 2
    if args.top > MAX_TOP:
        print(_("error: --top is larger than {n}").format(n=MAX_TOP), file=sys.stderr)
        return 2
    if len(args.kiwi) > 16:
        print(_("error: more than 16 --kiwi files"), file=sys.stderr)
        return 2
    try:
        old = load_list(old_path, args.old_format)
        new = load_list(new_path, args.new_format)
        deps = load_list(args.deps, args.deps_format) if args.deps is not None else None
        explicit: list[str] | None = None
        if args.roots is not None:
            explicit = load_roots_file(args.roots)
        for kiwi in args.kiwi:
            explicit = (explicit or []) + load_kiwi(kiwi)
    except InputError as exc:
        print(_("error: {reason}").format(reason=exc), file=sys.stderr)
        return 2
    if not old.packages and not new.packages:
        print(_("error: both package lists are empty"), file=sys.stderr)
        return 2
    budgets: dict[str, float | int | None] = {
        "max_growth_bytes": args.max_growth_bytes,
        "max_growth_mb": args.max_growth_mb,
        "max_total_mb": args.max_total_mb,
    }
    try:
        report = build_report(old, new, deps, explicit, args.top, budgets)
    except InputError as exc:
        print(_("error: {reason}").format(reason=exc), file=sys.stderr)
        return 2
    if not old.packages or not new.packages:
        report.notes.append(_("one of the package lists is empty"))
    render = {"markdown": render_markdown, "text": render_text, "json": render_json}[args.format]
    try:
        sys.stdout.write(render(report))
    except BrokenPipeError:
        return 0
    return 1 if report.over_budget else 0


if __name__ == "__main__":
    sys.exit(main())
