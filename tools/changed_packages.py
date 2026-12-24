#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""List the OBS packages to build for a list of changed files (#820).

Given the files a change touched, the tool names the RPM packages of
obs/packages/ and the KIWI images of obs/images/ that must be built again,
together with every package that depends on them (transitively). When a
path cannot be attributed to a known package, or belongs to shared build
infrastructure, the safe answer is "build everything".

Where the map comes from (the repository is only read):

* obs/tools/obs_sync.py is parsed with ast (never imported or run): its
  TARBALLS table says which repository folder, extra files and extra
  folders go into the source tarball of each package;
* every folder obs/packages/<name>/ belongs to package <name>, and every
  folder obs/images/<name>/ belongs to image <name>;
* the spec files give the dependencies: BuildRequires, Requires and
  Recommends of other packages of this repository (matched through Name:,
  %package and Provides: names); a KIWI image depends on the packages and
  images it names, and <namedCollection name="X"/> is resolved through
  Provides: pattern() = X;
* paths that are packaged on purpose from nowhere (documentation, the
  site, tools/, ...) are listed in IGNORED_PREFIXES/IGNORED_FILES and need
  no build; shared build inputs (obs/tools/, obs/project/, .github/, ...)
  mean "build all"; anything else is unknown and also means "build all".

Usage:
    VILNA_CHANGED_PACKAGES=1 tools/changed_packages.py [PATH ...]
    git diff --name-only -z BASE HEAD | tools/changed_packages.py --enable --null
    tools/changed_packages.py --enable --git BASE [--head HEAD]
    tools/changed_packages.py --enable --list changed.txt --format github
    tools/changed_packages.py --enable --show-map

Without PATH arguments and without --list/--git, the list is read from
standard input (one path per line, or NUL separated with --null).

Exit codes:
    0 - the selection was computed
    1 - only with --fail-if-all: the answer is "build all"
    2 - usage error, the tool is switched off, or the input or the
        repository map is unreadable, unsafe or over a limit
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import stat
import subprocess
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

FLAG = "VILNA_CHANGED_PACKAGES"
DEFAULT_REPO = Path(__file__).resolve().parents[1]

MAX_INPUT_BYTES = 8 * 1024 * 1024
MAX_LINES = 200_000
MAX_PATH_BYTES = 4096
MAX_DEPTH = 64
MAX_MAP_FILE_BYTES = 4 * 1024 * 1024
MAX_PACKAGES = 5000

FORMATS = ("lines", "json", "github")
DEP_KINDS = ("build", "runtime", "all")

# Repository paths that are inputs of every package build: "build all".
SHARED_PREFIXES = ("obs/tools/", "obs/project/", ".github/")
SHARED_FILES = frozenset({"obs/ci-rpmlintrc"})

# Paths that no package of obs/packages takes its sources from. A path that is
# neither mapped to a package nor listed here is unknown and means "build all",
# so a new top-level folder fails safe until someone classifies it.
IGNORED_PREFIXES = (
    "bench/",
    "data/",
    "docs/adr/",
    "docs/agents/",
    "docs/design/blavet/",
    "docs/design/desktop/",
    "docs/design/motion/",
    "docs/design/owl-states/",
    "docs/design/sandro/",
    "docs/design/sounds/",
    "docs/design/store/",
    "docs/design/style/",
    "docs/design/wallpapers/",
    "docs/images/",
    "docs/org-examples/",
    "docs/security/",
    "image/docs/",
    "image/tests/",
    "image/tools/",
    "infra/",
    # mcp/websearch is not built as an RPM in obs/packages (checked on 2026-12-24).
    "mcp/websearch/",
    "sdk/",
    "site/",
    "thirdparty/",
    "tools/",
)
IGNORED_FILES = frozenset(
    {
        ".gitignore",
        "LICENSING.md",
        "README.es.md",
        "README.md",
        "README.uk.md",
        "SECURITY.md",
        "LICENSES/Apache-2.0.txt",
        "LICENSES/CC-BY-4.0.txt",
        "LICENSES/GPL-3.0-or-later.txt",
        "docs/README.md",
        "docs/accessibility-orca.md",
        "docs/agents-compat-matrix.md",
        "docs/alpha-freeze.md",
        "docs/alpha-tester-guide.md",
        "docs/alpha-testers.md",
        "docs/benchmarks.md",
        "docs/cra-vulnerabilities.md",
        "docs/design/brief.md",
        "docs/design/icons/README.md",
        "docs/design/icons/io.github.stdenis1980.Gloxi-symbolic.svg",
        "docs/design/icons/io.github.stdenis1980.Gloxi.svg",
        "docs/design/plymouth/README.md",
        "docs/games.es.md",
        "docs/games.md",
        "docs/games.uk.md",
        "docs/getting-started.es.md",
        "docs/getting-started.md",
        "docs/getting-started.uk.md",
        "docs/gloxi-editors.md",
        "docs/gloxi-skills.md",
        "docs/hardware.md",
        "docs/help-vilna.es.md",
        "docs/help-vilna.md",
        "docs/help-vilna.uk.md",
        "docs/known-limitations.es.md",
        "docs/known-limitations.md",
        "docs/known-limitations.uk.md",
        "docs/live-data-open-meteo.md",
        "docs/roadmap.md",
        "docs/sandro-threat-model.md",
        "docs/sandro-threat-model.uk.md",
        "docs/sbom.md",
        "docs/tracker.md",
        "docs/unit-sandbox.md",
        "image/README.md",
        "image/packages.yaml",
        "image/tinta-bundles.toml",
        "mcp/README.md",
    }
)
# docs/help-*.md are copied into gloxi by tools/build_help_index.py, but the
# packaged help index is committed inside gloxi/, so the docs alone change no RPM.


class InputError(Exception):
    """The input or the repository map cannot be used (exit code 2)."""


@dataclass
class RepoMap:
    """Which paths feed which packages, and who depends on whom."""

    packages: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    # (prefix, unit): a path equal to prefix or under "prefix/" feeds unit.
    folders: list[tuple[str, str]] = field(default_factory=list)
    files: dict[str, set[str]] = field(default_factory=dict)
    # unit -> units it depends on, per kind ("build", "runtime", "recommends").
    deps: dict[str, dict[str, set[str]]] = field(default_factory=dict)
    shared: tuple[str, ...] = SHARED_PREFIXES + tuple(sorted(SHARED_FILES))
    ignored: tuple[str, ...] = IGNORED_PREFIXES + tuple(sorted(IGNORED_FILES))
    notes: list[str] = field(default_factory=list)

    @property
    def units(self) -> list[str]:
        return sorted([*self.packages, *self.images])


@dataclass
class Selection:
    all: bool
    packages: list[str]
    images: list[str]
    changed: list[str]
    dependents: list[str]
    reasons: dict[str, str]
    paths: list[dict[str, object]]


# ---------------------------------------------------------------- safe reading


def read_regular_file(path: str, limit: int) -> bytes:
    """Read a regular file without following a symlink, at most limit bytes."""
    try:
        lst = os.lstat(path)
    except OSError as exc:
        raise InputError(f"{path}: cannot stat: {exc.strerror}") from exc
    if stat.S_ISLNK(lst.st_mode):
        raise InputError(f"{path}: symbolic links are not accepted")
    if not stat.S_ISREG(lst.st_mode):
        raise InputError(f"{path}: not a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise InputError(f"{path}: cannot open: {exc.strerror}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(f"{path}: not a regular file")
        if st.st_size > limit:
            raise InputError(f"{path}: larger than {limit} bytes")
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise InputError(f"{path}: larger than {limit} bytes")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def read_stdin(limit: int) -> bytes:
    data = sys.stdin.buffer.read(limit + 1)
    if len(data) > limit:
        raise InputError(f"standard input: larger than {limit} bytes")
    return data


def decode(data: bytes, what: str) -> str:
    if b"\0" in data:
        raise InputError(f"{what}: contains NUL bytes")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"{what}: not valid UTF-8") from exc


# ---------------------------------------------------------------- path lists


def split_entries(data: bytes, null: bool, what: str) -> list[str]:
    if len(data) > MAX_INPUT_BYTES:
        raise InputError(f"{what}: larger than {MAX_INPUT_BYTES} bytes")
    if null:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise InputError(f"{what}: not valid UTF-8") from exc
        parts = text.split("\0")
    else:
        parts = decode(data, what).split("\n")
    if len(parts) > MAX_LINES + 1:
        raise InputError(f"{what}: more than {MAX_LINES} lines")
    return parts


_STATUS = re.compile(r"^[ACDMRTUXB][0-9]*$")


def parse_entries(entries: Iterable[str], name_status: bool) -> list[str]:
    """Turn raw list entries into repository paths (both sides of a rename)."""
    paths: list[str] = []
    for raw in entries:
        entry = raw[:-1] if raw.endswith("\r") else raw
        if entry == "":
            continue
        if name_status and "\t" in entry:
            fields = entry.split("\t")
            if not _STATUS.match(fields[0]) or len(fields) < 2:
                raise InputError(f"bad --name-status line: {ascii(entry)}")
            paths.extend(f for f in fields[1:] if f != "")
        else:
            paths.append(entry)
    return paths


def normalise(path: str) -> str:
    """Validate a repository-relative path and return it in canonical form."""
    shown = ascii(path)
    if len(path.encode("utf-8", "surrogateescape")) > MAX_PATH_BYTES:
        raise InputError(f"path longer than {MAX_PATH_BYTES} bytes: {shown[:80]}")
    if "\0" in path:
        raise InputError(f"path contains a NUL byte: {shown}")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in path):
        raise InputError(f"path contains a control character: {shown}")
    if "\\" in path:
        raise InputError(f"path contains a backslash: {shown}")
    if path.startswith("/"):
        raise InputError(f"absolute path: {shown}")
    while path.startswith("./"):
        path = path[2:]
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if not parts:
        raise InputError(f"empty path: {shown}")
    if any(p == ".." for p in parts):
        raise InputError(f"path goes outside the repository: {shown}")
    if len(parts) > MAX_DEPTH:
        raise InputError(f"path deeper than {MAX_DEPTH} components: {shown[:80]}")
    return "/".join(parts)


# ---------------------------------------------------------------- repo map


def _read_repo_text(repo: Path, rel: str) -> str:
    return decode(read_regular_file(str(repo / rel), MAX_MAP_FILE_BYTES), rel)


def _literal(node: ast.AST, what: str) -> object:
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError) as exc:
        raise InputError(f"obs/tools/obs_sync.py: {what} is not a literal") from exc


def parse_tarballs(source: str) -> dict[str, dict[str, object]]:
    """Read the TARBALLS table of obs_sync.py without running it."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise InputError(f"obs/tools/obs_sync.py: cannot parse: {exc}") from exc
    table: ast.Dict | None = None
    for node in tree.body:
        target: ast.expr | None = None
        if isinstance(node, ast.AnnAssign):
            target = node.target
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == "TARBALLS":
            if not isinstance(node.value, ast.Dict):
                raise InputError("obs/tools/obs_sync.py: TARBALLS is not a dict literal")
            table = node.value
    if table is None:
        raise InputError("obs/tools/obs_sync.py: no TARBALLS table found")
    result: dict[str, dict[str, object]] = {}
    for key, value in zip(table.keys, table.values, strict=True):
        if key is None:
            raise InputError("obs/tools/obs_sync.py: TARBALLS uses ** unpacking")
        name = _literal(key, "a TARBALLS key")
        if not isinstance(name, str):
            raise InputError("obs/tools/obs_sync.py: a TARBALLS key is not a string")
        if not isinstance(value, ast.Call) or getattr(value.func, "id", None) != "Tarball":
            raise InputError(f"obs/tools/obs_sync.py: TARBALLS[{name!r}] is not Tarball(...)")
        if not value.args:
            raise InputError(f"obs/tools/obs_sync.py: TARBALLS[{name!r}] has no folder")
        folder = _literal(value.args[0], f"the folder of {name}")
        if not isinstance(folder, str) or not folder:
            raise InputError(f"obs/tools/obs_sync.py: the folder of {name} is not a string")
        extra: object = value.args[2] if len(value.args) > 2 else ()
        extra_folders: object = value.args[3] if len(value.args) > 3 else ()
        if isinstance(extra, ast.AST):
            extra = _literal(extra, f"extra of {name}")
        if isinstance(extra_folders, ast.AST):
            extra_folders = _literal(extra_folders, f"extra_folders of {name}")
        for kw in value.keywords:
            if kw.arg == "extra":
                extra = _literal(kw.value, f"extra of {name}")
            elif kw.arg == "extra_folders":
                extra_folders = _literal(kw.value, f"extra_folders of {name}")
            elif kw.arg is None:
                raise InputError(f"obs/tools/obs_sync.py: TARBALLS[{name!r}] uses ** keywords")
        files: list[str] = []
        for item in extra if isinstance(extra, tuple) else ():
            if not (isinstance(item, tuple) and item and isinstance(item[0], str)):
                raise InputError(f"obs/tools/obs_sync.py: bad extra entry of {name}")
            files.append(item[0])
        dirs: list[str] = []
        for item in extra_folders if isinstance(extra_folders, tuple) else ():
            if not (isinstance(item, tuple) and item and isinstance(item[0], str)):
                raise InputError(f"obs/tools/obs_sync.py: bad extra_folders entry of {name}")
            dirs.append(item[0])
        if not isinstance(extra, tuple) or not isinstance(extra_folders, tuple):
            raise InputError(f"obs/tools/obs_sync.py: extra of {name} is not a tuple")
        result[name] = {"folder": folder, "files": files, "folders": dirs}
    return result


def _subdirs(path: Path) -> list[str]:
    if not path.is_dir() or path.is_symlink():
        return []
    return sorted(p.name for p in path.iterdir() if p.is_dir() and not p.is_symlink())


_DEP_LINE = re.compile(r"^(BuildRequires|Requires|Recommends)\s*:\s*(.*?)\s*$", re.MULTILINE)
_PROVIDES_LINE = re.compile(r"^(?:Name|Provides)\s*:\s*(\S+)", re.MULTILINE)
_SUBPACKAGE = re.compile(r"^%package\s+(.*?)\s*$", re.MULTILINE)
_PYTHON_MODULE = re.compile(r"%\{(?:python_module|pythons)\s+([^}]*)\}")
_TOKEN_SPLIT = re.compile(r"[\s,()]+|\bif\b|\bwith\b|\bor\b")
_PATTERN_PROVIDES = re.compile(r"^Provides:\s*pattern\(\)\s*=\s*(\S+)", re.MULTILINE)


def spec_names(pkg: str, text: str) -> set[str]:
    """Names under which other specs can refer to this package."""
    names = {pkg}
    for m in _PROVIDES_LINE.finditer(text):
        names.add(m.group(1).replace("%{name}", pkg))
    for m in _SUBPACKAGE.finditer(text):
        words = m.group(1).split()
        if not words:
            continue
        if words[0] == "-n" and len(words) > 1:
            names.add(words[1].replace("%{name}", pkg))
        elif not words[0].startswith("-"):
            names.add(f"{pkg}-{words[0]}")
    return {n for n in names if n and not n.startswith("%")}


def spec_deps(text: str) -> dict[str, set[str]]:
    """Dependency tokens of a spec, per kind."""
    out: dict[str, set[str]] = {"build": set(), "runtime": set(), "recommends": set()}
    kind_of = {"BuildRequires": "build", "Requires": "runtime", "Recommends": "recommends"}
    for m in _DEP_LINE.finditer(text):
        kind = kind_of[m.group(1)]
        value = _PYTHON_MODULE.sub(lambda mm: " " + mm.group(1) + " ", m.group(2))
        for tok in _TOKEN_SPLIT.split(value):
            tok = tok.strip()
            if tok and not tok.startswith("%"):
                out[kind].add(tok)
    return out


def _match_unit(token: str, owners: Mapping[str, str]) -> str | None:
    if token in owners:
        return owners[token]
    # python3-foo / python3.13-foo built from a python-* package.
    m = re.match(r"^python3?(?:\d+(?:\.\d+)*)?-(.+)$", token)
    if m and m.group(1) in owners:
        return owners[m.group(1)]
    if m and "python-" + m.group(1) in owners:
        return owners["python-" + m.group(1)]
    # %{python_module vilna-privacy-gateway} names the python-vilna-privacy-gateway package.
    if "python-" + token in owners:
        return owners["python-" + token]
    return None


_KIWI_PACKAGE = re.compile(r'<package\s+name="([^"]+)"')
_KIWI_COLLECTION = re.compile(r'<namedCollection\s+name="([^"]+)"')


def load_repo_map(repo: Path) -> RepoMap:
    if not repo.is_dir():
        raise InputError(f"{repo}: not a directory")
    pkg_root = repo / "obs" / "packages"
    if not pkg_root.is_dir():
        raise InputError(f"{repo}: no obs/packages folder")
    rmap = RepoMap()
    rmap.packages = _subdirs(pkg_root)
    rmap.images = _subdirs(repo / "obs" / "images")
    if len(rmap.packages) + len(rmap.images) > MAX_PACKAGES:
        raise InputError("too many packages")
    clash = set(rmap.packages) & set(rmap.images)
    if clash:
        raise InputError(f"both a package and an image: {', '.join(sorted(clash))}")
    packages = set(rmap.packages)
    images = set(rmap.images)

    for pkg in rmap.packages:
        rmap.folders.append((f"obs/packages/{pkg}", pkg))
    for img in rmap.images:
        rmap.folders.append((f"obs/images/{img}", img))

    tarballs = parse_tarballs(_read_repo_text(repo, "obs/tools/obs_sync.py"))
    for name, info in sorted(tarballs.items()):
        if name not in packages:
            rmap.notes.append(f"TARBALLS names {name}, which is not in obs/packages")
            continue
        rmap.folders.append((str(info["folder"]).strip("/"), name))
        for d in info["folders"]:  # type: ignore[attr-defined]
            rmap.folders.append((str(d).strip("/"), name))
        for f in info["files"]:  # type: ignore[attr-defined]
            rmap.files.setdefault(str(f), set()).add(name)

    owners: dict[str, str] = {}
    patterns: dict[str, str] = {}
    spec_text: dict[str, str] = {}
    for pkg in rmap.packages:
        spec = pkg_root / pkg / f"{pkg}.spec"
        if not spec.is_file() or spec.is_symlink():
            rmap.notes.append(f"{pkg}: no {pkg}.spec")
            continue
        text = _read_repo_text(repo, f"obs/packages/{pkg}/{pkg}.spec")
        spec_text[pkg] = text
        for n in spec_names(pkg, text):
            owners.setdefault(n, pkg)
        for m in _PATTERN_PROVIDES.finditer(text):
            patterns[m.group(1)] = pkg

    for pkg, text in spec_text.items():
        deps = spec_deps(text)
        entry = rmap.deps.setdefault(pkg, {"build": set(), "runtime": set(), "recommends": set()})
        for kind, tokens in deps.items():
            for tok in tokens:
                unit = _match_unit(tok, owners)
                if unit is not None and unit != pkg:
                    entry[kind].add(unit)

    for img in rmap.images:
        kiwi = repo / "obs" / "images" / img / f"{img}.kiwi"
        entry = rmap.deps.setdefault(img, {"build": set(), "runtime": set(), "recommends": set()})
        if not kiwi.is_file() or kiwi.is_symlink():
            # Unknown contents: assume the image uses every package.
            rmap.notes.append(f"{img}: no {img}.kiwi, the image depends on every package")
            entry["runtime"].update(packages)
            continue
        text = _read_repo_text(repo, f"obs/images/{img}/{img}.kiwi")
        for tok in _KIWI_PACKAGE.findall(text):
            if (tok in packages or tok in images) and tok != img:
                entry["runtime"].add(tok)
        for coll in _KIWI_COLLECTION.findall(text):
            if coll in patterns:
                entry["runtime"].add(patterns[coll])
            else:
                rmap.notes.append(f"{img}: collection {coll} is not provided by obs/packages")
    return rmap


def _str_list(value: object, path: str, what: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise InputError(f"{path}: {what} must be a list of strings")
    return list(value)


def load_manifest(path: str) -> RepoMap:
    """A fixture map: JSON with packages, images, sources, files, deps, shared, ignored."""
    text = decode(read_regular_file(path, MAX_MAP_FILE_BYTES), path)
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise InputError(f"{path}: invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise InputError(f"{path}: the manifest must be a JSON object")
    rmap = RepoMap()

    def units(key: str) -> dict[str, dict[str, object]]:
        value = data.get(key, {})
        if not isinstance(value, dict):
            raise InputError(f"{path}: {key} must be an object")
        for name, body in value.items():
            if not isinstance(body, dict):
                raise InputError(f"{path}: {key}.{name} must be an object")
        return value

    pkgs = units("packages")
    imgs = units("images")
    rmap.packages = sorted(pkgs)
    rmap.images = sorted(imgs)
    if set(pkgs) & set(imgs):
        raise InputError(f"{path}: a name is both a package and an image")
    known = set(pkgs) | set(imgs)
    for name, body in [*pkgs.items(), *imgs.items()]:
        for folder in _str_list(body.get("sources", []), path, f"{name}.sources"):
            rmap.folders.append((normalise(folder), name))
        for f in _str_list(body.get("files", []), path, f"{name}.files"):
            rmap.files.setdefault(normalise(f), set()).add(name)
        entry = rmap.deps.setdefault(name, {"build": set(), "runtime": set(), "recommends": set()})
        for kind in ("build", "runtime", "recommends"):
            key = "depends" if kind == "runtime" else kind
            for dep in _str_list(body.get(key, []), path, f"{name}.{key}"):
                if dep not in known:
                    raise InputError(f"{path}: {name} depends on unknown unit {dep}")
                entry[kind].add(dep)
    rmap.shared = tuple(_str_list(data.get("shared", []), path, "shared"))
    rmap.ignored = tuple(_str_list(data.get("ignored", []), path, "ignored"))
    return rmap


# ---------------------------------------------------------------- selection


def _under(path: str, prefix: str) -> bool:
    prefix = prefix.rstrip("/")
    return bool(prefix) and (path == prefix or path.startswith(prefix + "/"))


def classify(path: str, rmap: RepoMap) -> tuple[str, set[str]]:
    """Return (kind, units) for one path; kind is mapped/shared/ignored/unknown."""
    if any(_under(path, p) for p in rmap.shared):
        return "shared", set()
    units: set[str] = set(rmap.files.get(path, set()))
    for prefix, unit in rmap.folders:
        if _under(path, prefix):
            units.add(unit)
    if (path.startswith("obs/packages/") or path.startswith("obs/images/")) and not units:
        # A folder of obs/ that is not a known package or image.
        return "unknown", set()
    if units:
        return "mapped", units
    if any(_under(path, p) for p in rmap.ignored):
        return "ignored", set()
    return "unknown", set()


def reverse_graph(rmap: RepoMap, dep_kinds: str) -> dict[str, set[str]]:
    kinds = {"build": ["build"], "runtime": ["build", "runtime"]}.get(
        dep_kinds, ["build", "runtime", "recommends"]
    )
    rev: dict[str, set[str]] = {u: set() for u in rmap.units}
    for unit, entry in rmap.deps.items():
        for kind in kinds:
            for dep in entry.get(kind, set()):
                rev.setdefault(dep, set()).add(unit)
    return rev


def closure(seeds: Iterable[str], rev: Mapping[str, set[str]]) -> set[str]:
    """All units reachable from seeds; cycles end because each unit is visited once."""
    seen: set[str] = set()
    stack = list(seeds)
    while stack:
        unit = stack.pop()
        if unit in seen:
            continue
        seen.add(unit)
        stack.extend(sorted(rev.get(unit, set()) - seen))
    return seen


def find_cycles(rev: Mapping[str, set[str]]) -> list[list[str]]:
    """Cycles of the dependency graph (for the map report), iterative DFS."""
    cycles: list[list[str]] = []
    state: dict[str, int] = {}
    for start in sorted(rev):
        if state.get(start):
            continue
        stack: list[tuple[str, Iterable[str]]] = [(start, iter(sorted(rev.get(start, ()))))]
        path = [start]
        state[start] = 1
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)  # type: ignore[call-overload]
            if nxt is None:
                state[node] = 2
                stack.pop()
                path.pop()
                continue
            if state.get(nxt) == 1:
                cycles.append([*path[path.index(nxt) :], nxt])
            elif not state.get(nxt):
                state[nxt] = 1
                path.append(nxt)
                stack.append((nxt, iter(sorted(rev.get(nxt, ())))))
    return cycles


def select(
    paths: list[str],
    rmap: RepoMap,
    *,
    dep_kinds: str = "runtime",
    empty_means_all: bool = True,
    with_images: bool = True,
) -> Selection:
    reasons: dict[str, str] = {}
    report: list[dict[str, object]] = []
    seeds: set[str] = set()
    build_all = False
    if not paths:
        if empty_means_all:
            build_all = True
            reasons["(empty input)"] = "empty input: build all"
        report.append({"path": "", "kind": "empty", "units": []})
    for path in paths:
        kind, units = classify(path, rmap)
        report.append({"path": path, "kind": "units", "units": sorted(units)})
        report[-1]["kind"] = kind
        if kind == "shared":
            build_all = True
            reasons[path] = "shared build input: build all"
        elif kind == "unknown":
            build_all = True
            reasons[path] = "unknown path: build all"
        seeds.update(units)

    packages = set(rmap.packages)
    images = set(rmap.images)
    if build_all:
        chosen = packages | (images if with_images else set())
        changed = sorted(seeds)
        dependents: list[str] = []
    else:
        rev = reverse_graph(rmap, dep_kinds)
        closed = closure(seeds, rev)
        if not with_images:
            closed -= images
        chosen = closed
        changed = sorted(seeds)
        dependents = sorted(closed - seeds)
    return Selection(
        all=build_all,
        packages=sorted(chosen & packages),
        images=sorted(chosen & images),
        changed=changed,
        dependents=dependents,
        reasons=reasons,
        paths=report,
    )


# ---------------------------------------------------------------- output

_HEREDOC = "CHANGED_PACKAGES_EOF"


def render(sel: Selection, fmt: str) -> str:
    if fmt == "json":
        data = {
            "all": sel.all,
            "packages": sel.packages,
            "images": sel.images,
            "changed": sel.changed,
            "dependents": sel.dependents,
            "reasons": sel.reasons,
            "paths": sel.paths,
        }
        return json.dumps(data, indent=2, sort_keys=True) + "\n"
    if fmt == "github":
        lines = [
            f"all={'true' if sel.all else 'false'}",
            f"packages={json.dumps(sel.packages, separators=(',', ':'))}",
            f"images={json.dumps(sel.images, separators=(',', ':'))}",
            f"count={len(sel.packages) + len(sel.images)}",
            f"packages_lines<<{_HEREDOC}",
            *sel.packages,
            _HEREDOC,
        ]
        return "\n".join(lines) + "\n"
    out = [f"all={'true' if sel.all else 'false'}"]
    out += [f"package {p}" for p in sel.packages]
    out += [f"image {i}" for i in sel.images]
    return "\n".join(out) + "\n"


def render_map(rmap: RepoMap) -> str:
    rev = reverse_graph(rmap, "all")
    data = {
        "packages": rmap.packages,
        "images": rmap.images,
        "folders": sorted([list(f) for f in rmap.folders]),
        "files": {k: sorted(v) for k, v in sorted(rmap.files.items())},
        "depends_on": {
            u: {k: sorted(v) for k, v in sorted(rmap.deps.get(u, {}).items())} for u in rmap.units
        },
        "cycles": find_cycles(rev),
        "notes": rmap.notes,
        "shared": list(rmap.shared),
        "ignored": list(rmap.ignored),
    }
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


# ---------------------------------------------------------------- git


def git_changed(repo: Path, base: str, head: str | None) -> list[str]:
    for rev in (base, head):
        if rev is not None and (not rev or rev.startswith("-")):
            raise InputError(f"bad revision: {ascii(rev)}")
    cmd = ["git", "-C", str(repo), "diff", "--no-renames", "--name-only", "-z", base]
    if head:
        cmd.append(head)
    cmd.append("--")
    try:
        proc = subprocess.run(cmd, capture_output=True, check=False, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InputError(f"git diff failed: {exc}") from exc
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise InputError(f"git diff failed: {msg[0] if msg else proc.returncode}")
    return split_entries(proc.stdout, True, "git diff output")


# ---------------------------------------------------------------- CLI


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="changed_packages.py",
        description="List the OBS packages to build for a list of changed files (#820).",
        epilog=(
            "Exit codes: 0 selection computed; 1 'build all' with --fail-if-all; "
            "2 usage error, switched off, or bad input/map. Switched off unless "
            f"{FLAG}=1 or --enable."
        ),
    )
    p.add_argument("paths", nargs="*", help="changed repository paths")
    p.add_argument("--enable", action="store_true", help=f"run even if {FLAG} is not 1")
    p.add_argument("--repo", default=str(DEFAULT_REPO), help="repository root")
    p.add_argument("--manifest", help="fixture map (JSON) instead of reading the repository")
    p.add_argument("--list", metavar="FILE", help="read the changed paths from FILE ('-' = stdin)")
    p.add_argument("--null", action="store_true", help="the list is NUL separated (git -z)")
    p.add_argument(
        "--name-status", action="store_true", help="the list is git diff --name-status output"
    )
    p.add_argument("--git", metavar="BASE", help="take the changed paths from git diff BASE")
    p.add_argument("--head", metavar="REV", help="with --git: diff BASE..REV instead of BASE")
    p.add_argument("--format", choices=FORMATS, default="lines", help="output format")
    p.add_argument(
        "--deps",
        choices=DEP_KINDS,
        default="runtime",
        help="which dependents to add: build (BuildRequires), runtime (+ Requires, default), "
        "all (+ Recommends)",
    )
    p.add_argument("--no-images", action="store_true", help="do not list KIWI images")
    p.add_argument(
        "--empty-means-none",
        action="store_true",
        help="an empty list means 'build nothing' instead of 'build all'",
    )
    p.add_argument("--fail-if-all", action="store_true", help="exit 1 when the answer is build all")
    p.add_argument("--show-map", action="store_true", help="print the package map as JSON")
    p.add_argument(
        "--github-output",
        metavar="FILE",
        help="append GitHub Actions outputs to FILE (default: $GITHUB_OUTPUT when set)",
    )
    return p


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 2
    if not args.enable and env.get(FLAG) != "1":
        print(f"changed_packages.py: switched off (set {FLAG}=1 or pass --enable)", file=sys.stderr)
        return 2
    try:
        repo = Path(args.repo)
        rmap = load_manifest(args.manifest) if args.manifest else load_repo_map(repo)
        if args.show_map:
            sys.stdout.write(render_map(rmap))
            return 0
        raw: list[str] = []
        sources = sum(bool(x) for x in (args.paths, args.list, args.git))
        if sources > 1:
            raise InputError("give the changed paths once: arguments, --list or --git")
        if args.head and not args.git:
            raise InputError("--head needs --git")
        if args.git:
            if args.null or args.name_status:
                raise InputError("--null/--name-status do not apply to --git")
            raw = git_changed(repo, args.git, args.head)
        elif args.paths:
            if args.null or args.name_status:
                raise InputError("--null/--name-status apply to --list or standard input")
            raw = list(args.paths)
        else:
            if args.list and args.list != "-":
                data = read_regular_file(args.list, MAX_INPUT_BYTES)
                what = args.list
            else:
                data = read_stdin(MAX_INPUT_BYTES)
                what = "standard input"
            raw = split_entries(data, args.null, what)
        entries = parse_entries(raw, args.name_status)
        paths: list[str] = []
        seen: set[str] = set()
        for entry in entries:
            path = normalise(entry)
            if path not in seen:
                seen.add(path)
                paths.append(path)
        sel = select(
            paths,
            rmap,
            dep_kinds=args.deps,
            empty_means_all=not args.empty_means_none,
            with_images=not args.no_images,
        )
        sys.stdout.write(render(sel, args.format))
        gh_out = args.github_output or env.get("GITHUB_OUTPUT")
        if gh_out:
            _append_github_output(gh_out, render(sel, "github"))
        return 1 if (args.fail_if_all and sel.all) else 0
    except InputError as exc:
        print(f"changed_packages.py: error: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 2


def _append_github_output(path: str, text: str) -> None:
    try:
        if os.path.lexists(path) and not stat.S_ISREG(os.lstat(path).st_mode):
            raise InputError(f"{path}: GitHub output is not a regular file")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text)
    except OSError as exc:
        raise InputError(f"{path}: cannot write GitHub output: {exc.strerror}") from exc


if __name__ == "__main__":
    sys.exit(main())
