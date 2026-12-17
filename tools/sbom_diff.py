#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Difference between two CycloneDX JSON SBOMs (D190).

The input is two CycloneDX JSON documents, such as the ones written by
tools/sbom_cdx.py and tools/sbom_cyclonedx.py (CycloneDX 1.4 to 1.7).
The output lists:

* components added and removed;
* version changes;
* licence changes, marked when the new licence is unknown or needs a look
  (the licence groups of tools/check_licence_mix.py: permissive, weak,
  strong, review, unknown) or when the new licence is stronger;
* components without a purl or without a hash, in each document;
* one component with two or more versions in one document;
* versions that contain spaces, control, invisible or direction characters,
  or that are not text;
* the same version with a different hash.

A component is known by its purl without the version (and without
qualifiers), else by its group and name, case is ignored. Nested
components are read too, down to the depth limit.

Formats: Markdown (default), --json; --release-notes writes the section
"What changed in the components" / "Shcho zminylos u skladi" in plain
language, in English (--lang en, default) or Ukrainian (--lang uk).

The command line works only with VILNA_SBOM_DIFF=1 (switched off by
default); --help works always. Exit code: 0 the two documents have the
same components, 1 there are differences, 2 wrong call, unreadable input,
over a limit, or switched off. Symbolic links are not followed. Nothing is
read from the network and nothing is written except to standard output.

Run: python3 tools/sbom_diff.py OLD.json NEW.json [--json | --release-notes]
"""

from __future__ import annotations

import argparse
import gettext
import json
import os
import re
import stat
import sys
import unicodedata
from dataclasses import dataclass, field

sys.dont_write_bytecode = True
DOMAIN = "sbom_diff"
ENV_FLAG = "VILNA_SBOM_DIFF"

MAX_BYTES = 50 * 1024 * 1024
MAX_DEPTH = 64
MAX_COMPONENTS = 200_000
MAX_SHOWN = 80
SPEC_VERSIONS = frozenset({"1.4", "1.5", "1.6", "1.7"})
BT = chr(96)


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it."""
    return text


M: dict[str, str] = {
    "switched_off": N_("The SBOM difference is switched off. Set VILNA_SBOM_DIFF=1 to use it."),
    "missing": N_("{path}: no such file."),
    "denied": N_("{path}: permission denied."),
    "not_regular": N_("{path}: not a regular file (a link, a folder or a device)."),
    "cannot_read": N_("{path}: cannot read ({why})."),
    "too_big": N_("{path}: larger than the limit of {limit} bytes."),
    "not_utf8": N_("{path}: not valid UTF-8."),
    "nul": N_("{path}: contains NUL bytes."),
    "bad_json": N_("{path}: not valid JSON ({why})."),
    "duplicate_key": N_("{path}: the JSON repeats a key."),
    "too_deep": N_("{path}: nested deeper than {limit}."),
    "not_cdx": N_("{path}: not a CycloneDX JSON document."),
    "bad_spec": N_("{path}: CycloneDX specVersion {value} is not supported."),
    "bad_components": N_("{path}: {why}."),
    "too_many": N_("{path}: more than {limit} components."),
    "bad_lang": N_("--lang must be en or uk."),
    "two_formats": N_("--json and --release-notes cannot be used together."),
}

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


class Translator:
    """gettext of the domain; without a catalogue the English key is used."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        try:
            self._t: gettext.NullTranslations = gettext.translation(
                DOMAIN, localedir=localedir, languages=[lang] if lang else None, fallback=True
            )
        except (OSError, ValueError):
            self._t = gettext.NullTranslations()

    def __call__(self, text: str) -> str:
        got = self._t.gettext(text)
        if not isinstance(got, str):
            return text
        if sorted(_PLACEHOLDER.findall(got)) != sorted(_PLACEHOLDER.findall(text)):
            return text
        return got


class InputError(Exception):
    """The input cannot be read; the exit code is 2."""

    def __init__(self, key: str, **values: object) -> None:
        super().__init__(key)
        self.key = key
        self.values = values

    def text(self, t: Translator) -> str:
        template = t(M[self.key])
        values = {
            k: shown(str(v)) if k in ("path", "why", "value") else v for k, v in self.values.items()
        }
        try:
            return template.format(**values)
        except (KeyError, IndexError, ValueError):
            return M[self.key].format(**values)


def enabled(env: dict[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def shown(value: object, limit: int = MAX_SHOWN) -> str:
    """Text safe for a terminal and for Markdown: hidden characters as \\uXXXX."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=True)
    out = []
    for ch in text:
        if ch != " " and (unicodedata.category(ch) in _HIDDEN or not ch.isprintable()):
            code = ord(ch)
            out.append(f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
        elif ch in "|<>&\\" or ch == BT:
            if ch in "|\\":
                out.append("\\" + ch)
            else:
                out.append(f"&#{ord(ch)};")
        else:
            out.append(ch)
    result = "".join(out)
    return result[:limit] + "..." if len(result) > limit else result


# --- reading -----------------------------------------------------------------------------


def read_regular(path: str, limit: int = MAX_BYTES) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError("missing", path=path) from None
    except PermissionError:
        raise InputError("denied", path=path) from None
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):
            raise InputError("not_regular", path=path) from None
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("not_regular", path=path)
        if st.st_size > limit:
            raise InputError("too_big", path=path, limit=limit)
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError("too_big", path=path, limit=limit)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as e:
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    finally:
        os.close(fd)


class DuplicateKey(ValueError):
    pass


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    seen: set[str] = set()
    for key, _ in pairs:
        if key in seen:
            raise DuplicateKey(key)
        seen.add(key)
    return dict(pairs)


def _constant(name: str) -> object:
    raise ValueError(f"{name} is not allowed")


def depth_of(obj: object) -> int:
    best = 0
    stack: list[tuple[object, int]] = [(obj, 1)]
    while stack:
        node, depth = stack.pop()
        best = max(best, depth)
        if best > MAX_DEPTH:
            return best
        if isinstance(node, dict):
            stack.extend((v, depth + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, depth + 1) for v in node)
    return best


def load_bom(path: str) -> dict[str, object]:
    data = read_regular(path)
    if b"\x00" in data:
        raise InputError("nul", path=path)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("not_utf8", path=path) from None
    try:
        obj = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except DuplicateKey:
        raise InputError("duplicate_key", path=path) from None
    except RecursionError:
        raise InputError("too_deep", path=path, limit=MAX_DEPTH) from None
    except ValueError as e:
        raise InputError("bad_json", path=path, why=str(e)[:80]) from None
    if depth_of(obj) > MAX_DEPTH:
        raise InputError("too_deep", path=path, limit=MAX_DEPTH)
    if not isinstance(obj, dict) or obj.get("bomFormat") != "CycloneDX":
        raise InputError("not_cdx", path=path)
    spec = obj.get("specVersion")
    if not isinstance(spec, str) or spec not in SPEC_VERSIONS:
        raise InputError("bad_spec", path=path, value=spec)
    comps = obj.get("components", [])
    if not isinstance(comps, list):
        raise InputError("bad_components", path=path, why="components is not a list")
    meta = obj.get("metadata")
    if meta is not None and not isinstance(meta, dict):
        raise InputError("bad_components", path=path, why="metadata is not an object")
    return obj


# --- licences ----------------------------------------------------------------------------

# Licence groups, the same as tools/check_licence_mix.py (copied, so this file stands alone).
PERMISSIVE = frozenset(
    [
        "0bsd",
        "apache-2.0",
        "apache-1.1",
        "blueoak-1.0.0",
        "bsd-1-clause",
        "bsd-2-clause",
        "bsd-3-clause",
        "bsd-3-clause-clear",
        "bsl-1.0",
        "cc0-1.0",
        "cc-by-3.0",
        "cc-by-4.0",
        "hpnd",
        "isc",
        "mit",
        "mit-0",
        "ncsa",
        "python-2.0",
        "psf-2.0",
        "unicode-3.0",
        "unicode-dfs-2016",
        "unlicense",
        "wtfpl",
        "x11",
        "zlib",
    ]
)
WEAK = frozenset(
    [
        "lgpl-2.0-only",
        "lgpl-2.0-or-later",
        "lgpl-2.1-only",
        "lgpl-2.1-or-later",
        "lgpl-3.0-only",
        "lgpl-3.0-or-later",
        "mpl-1.1",
        "mpl-2.0",
        "epl-1.0",
        "epl-2.0",
        "cddl-1.0",
        "cddl-1.1",
    ]
)
STRONG = frozenset(
    [
        "gpl-1.0-only",
        "gpl-1.0-or-later",
        "gpl-2.0-only",
        "gpl-2.0-or-later",
        "gpl-3.0-only",
        "gpl-3.0-or-later",
        "agpl-1.0-only",
        "agpl-1.0-or-later",
        "agpl-3.0-only",
        "agpl-3.0-or-later",
    ]
)
RESTRICTED = frozenset(
    [
        "busl-1.1",
        "elastic-2.0",
        "sspl-1.0",
        "cc-by-sa-3.0",
        "cc-by-sa-4.0",
        "cc-by-nc-3.0",
        "cc-by-nc-4.0",
        "cc-by-nc-sa-4.0",
        "cc-by-nd-4.0",
        "ofl-1.1",
        "commons-clause",
    ]
)
_FAMILY = re.compile(r"^(a?l?gpl)-(\d\.\d)$", re.IGNORECASE)
_TOKEN = re.compile(r"\(|\)|[^\s()]+")
RANK = {"permissive": 0, "weak": 1, "strong": 2, "review": 3, "unknown": 4}


def normalise_id(lic: str) -> str:
    plus = lic.endswith("+")
    base = lic[:-1] if plus else lic
    if _FAMILY.match(base):
        base = f"{base}-{'or-later' if plus else 'only'}"
    return base.lower()


def category(lic: str, exception: str | None = None) -> str:
    ident = normalise_id(lic)
    if ident.startswith("licenseref-") or ":licenseref-" in ident:
        return "unknown"
    if ident in STRONG:
        return "review" if exception else "strong"
    if exception:
        return "review" if ident in WEAK or ident in PERMISSIVE else "unknown"
    if ident in PERMISSIVE:
        return "permissive"
    if ident in WEAK:
        return "weak"
    return "review" if ident in RESTRICTED else "unknown"


def _name(rank: int) -> str:
    for name, value in RANK.items():
        if value == rank:
            return name
    return "unknown"


def licence_group(expr: str | None) -> str:
    """Group of an SPDX expression: AND takes the worst part, OR the best."""
    if not expr or not expr.strip():
        return "unknown"
    tokens = _TOKEN.findall(expr)
    if len(tokens) > 200:
        return "unknown"
    pos = 0
    depth = 0

    def atom() -> str:
        nonlocal pos, depth
        if pos >= len(tokens):
            raise ValueError
        tok = tokens[pos]
        if tok == "(":
            depth += 1
            if depth > 16:
                raise ValueError
            pos += 1
            got = either()
            if pos >= len(tokens) or tokens[pos] != ")":
                raise ValueError
            pos += 1
            depth -= 1
            return got
        if tok == ")" or tok.upper() in ("AND", "OR", "WITH"):
            raise ValueError
        pos += 1
        exception = None
        if pos < len(tokens) and tokens[pos].upper() == "WITH":
            if pos + 1 >= len(tokens):
                raise ValueError
            exception = tokens[pos + 1]
            pos += 2
        return category(tok, exception)

    def both() -> str:
        nonlocal pos
        ranks = [RANK[atom()]]
        while pos < len(tokens) and tokens[pos].upper() == "AND":
            pos += 1
            ranks.append(RANK[atom()])
        return _name(max(ranks))

    def either() -> str:
        nonlocal pos
        ranks = [RANK[both()]]
        while pos < len(tokens) and tokens[pos].upper() == "OR":
            pos += 1
            ranks.append(RANK[both()])
        return _name(min(ranks))

    try:
        got = either()
    except (ValueError, RecursionError):
        return "unknown"
    return got if pos == len(tokens) else "unknown"


def component_licences(comp: dict[str, object]) -> list[str]:
    """Licence expressions of a component, from both CycloneDX licence forms."""
    out: list[str] = []
    items = comp.get("licenses")
    if isinstance(items, list):
        for item in items[:50]:
            if not isinstance(item, dict):
                continue
            if isinstance(item.get("expression"), str):
                out.append(item["expression"].strip())
            elif isinstance(item.get("license"), dict):
                lic = item["license"]
                value = lic.get("id", lic.get("name"))
                if isinstance(value, str):
                    out.append(value.strip())
    return sorted(set(x for x in out if x))


# --- components --------------------------------------------------------------------------


@dataclass
class Component:
    key: str
    name: str
    version: str | None
    raw_version: object
    purl: str | None
    hashes: tuple[tuple[str, str], ...]
    licences: tuple[str, ...]
    version_problem: str = ""


def purl_without_version(purl: str) -> str:
    base = purl.split("#", 1)[0].split("?", 1)[0]
    at = base.rfind("@")
    if at > base.find("/"):
        base = base[:at]
    return base.lower()


def version_problem(raw: object) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        return "not text"
    if raw != raw.strip():
        return "leading or trailing space"
    for ch in raw:
        cat = unicodedata.category(ch)
        if cat in _HIDDEN or ch.isspace():
            return "space, control or direction character"
    return ""


def make_component(comp: dict[str, object]) -> Component | None:
    name = comp.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    purl = comp.get("purl") if isinstance(comp.get("purl"), str) and comp.get("purl") else None
    group = comp.get("group") if isinstance(comp.get("group"), str) else ""
    if purl:
        key = "purl:" + purl_without_version(purl)
    else:
        key = "name:" + (group + "/" if group else "") + name.strip().casefold()
    raw = comp.get("version")
    version = raw.strip() if isinstance(raw, str) else None
    hashes: list[tuple[str, str]] = []
    if isinstance(comp.get("hashes"), list):
        for h in comp["hashes"][:50]:
            if (
                isinstance(h, dict)
                and isinstance(h.get("alg"), str)
                and isinstance(h.get("content"), str)
                and h["content"].strip()
            ):
                hashes.append((h["alg"].upper(), h["content"].strip().lower()))
    return Component(
        key=key,
        name=name.strip(),
        version=version or None,
        raw_version=raw,
        purl=purl,
        hashes=tuple(sorted(hashes)),
        licences=tuple(component_licences(comp)),
        version_problem=version_problem(raw),
    )


def collect(bom: dict[str, object], path: str) -> list[Component]:
    """All components, nested ones included, and the metadata component."""
    out: list[Component] = []
    meta = bom.get("metadata")
    roots: list[object] = list(bom.get("components", []))  # type: ignore[arg-type]
    if isinstance(meta, dict) and isinstance(meta.get("component"), dict):
        roots.insert(0, meta["component"])
    stack: list[tuple[object, int]] = [(c, 1) for c in reversed(roots)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise InputError("too_deep", path=path, limit=MAX_DEPTH)
        if not isinstance(node, dict):
            raise InputError("bad_components", path=path, why="a component is not an object")
        made = make_component(node)
        if made is not None:
            out.append(made)
        if len(out) > MAX_COMPONENTS:
            raise InputError("too_many", path=path, limit=MAX_COMPONENTS)
        kids = node.get("components")
        if isinstance(kids, list):
            stack.extend((k, depth + 1) for k in reversed(kids))
        elif kids is not None:
            raise InputError("bad_components", path=path, why="nested components is not a list")
    return out


def group_by_key(comps: list[Component]) -> dict[str, list[Component]]:
    out: dict[str, list[Component]] = {}
    for c in comps:
        out.setdefault(c.key, []).append(c)
    return out


def versions_of(items: list[Component]) -> list[str]:
    return sorted({c.version for c in items if c.version})


def licences_of(items: list[Component]) -> list[str]:
    return sorted({lic for c in items for lic in c.licences})


def _worst(licences: list[str]) -> str:
    if not licences:
        return "unknown"
    return _name(max(RANK[licence_group(x)] for x in licences))


@dataclass
class Diff:
    added: list[dict[str, object]] = field(default_factory=list)
    removed: list[dict[str, object]] = field(default_factory=list)
    version_changes: list[dict[str, object]] = field(default_factory=list)
    licence_changes: list[dict[str, object]] = field(default_factory=list)
    hash_changes: list[dict[str, object]] = field(default_factory=list)
    missing: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    multi_version: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    odd_versions: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)

    def changed(self) -> bool:
        return bool(
            self.added
            or self.removed
            or self.version_changes
            or self.licence_changes
            or self.hash_changes
        )


def _missing(comps: list[Component]) -> list[dict[str, object]]:
    out = []
    for c in comps:
        lacks = [what for what, have in (("purl", c.purl), ("hash", c.hashes)) if not have]
        if lacks:
            out.append({"name": c.name, "version": c.version, "missing": lacks})
    return sorted(out, key=lambda e: (str(e["name"]), str(e["version"])))


def _multi(groups: dict[str, list[Component]]) -> list[dict[str, object]]:
    out = []
    for key, items in groups.items():
        versions = versions_of(items)
        if len(versions) > 1:
            out.append({"name": items[0].name, "key": key, "versions": versions})
    return sorted(out, key=lambda e: str(e["key"]))


def _odd(comps: list[Component]) -> list[dict[str, object]]:
    return [
        {
            "name": c.name,
            "version": c.raw_version
            if isinstance(c.raw_version, str)
            else json.dumps(c.raw_version),
            "problem": c.version_problem,
        }
        for c in comps
        if c.version_problem
    ]


def diff_boms(old: list[Component], new: list[Component]) -> Diff:
    d = Diff()
    go, gn = group_by_key(old), group_by_key(new)
    for key in sorted(set(gn) - set(go)):
        items = gn[key]
        d.added.append(
            {
                "name": items[0].name,
                "versions": versions_of(items),
                "licences": licences_of(items),
                "purl": items[0].purl,
            }
        )
    for key in sorted(set(go) - set(gn)):
        items = go[key]
        d.removed.append(
            {"name": items[0].name, "versions": versions_of(items), "purl": items[0].purl}
        )
    for key in sorted(set(go) & set(gn)):
        a, b = go[key], gn[key]
        va, vb = versions_of(a), versions_of(b)
        if va != vb:
            d.version_changes.append({"name": b[0].name, "old": va, "new": vb})
        la, lb = licences_of(a), licences_of(b)
        if la != lb:
            group_old = _worst(la)
            group_new = _worst(lb)
            flags = []
            if group_new in ("unknown", "review"):
                flags.append(group_new)
            if RANK[group_new] > RANK[group_old] and group_new not in flags:
                flags.append("stronger")
            d.licence_changes.append(
                {
                    "name": b[0].name,
                    "old": la,
                    "new": lb,
                    "old_group": group_old,
                    "new_group": group_new,
                    "flags": flags,
                }
            )
        if va == vb:
            ha = sorted({h for c in a for h in c.hashes})
            hb = sorted({h for c in b for h in c.hashes})
            if ha and hb and ha != hb:
                d.hash_changes.append({"name": b[0].name, "version": vb[0] if vb else None})
    d.missing = {"old": _missing(old), "new": _missing(new)}
    d.multi_version = {"old": _multi(go), "new": _multi(gn)}
    d.odd_versions = {"old": _odd(old), "new": _odd(new)}
    d.counts = {"old": len(old), "new": len(new)}
    return d


# --- output ------------------------------------------------------------------------------


def _v(versions: object, empty: str = "(no version)") -> str:
    if isinstance(versions, list):
        return ", ".join(shown(v) for v in versions) or empty
    return shown(versions) if versions else empty


def _lic(values: object, empty: str = "-") -> str:
    if isinstance(values, list) and values:
        return ", ".join(shown(x) for x in values)
    return empty


def render_markdown(d: Diff, old_name: str, new_name: str) -> str:
    lines = [f"# SBOM difference: {shown(old_name)} -> {shown(new_name)}", ""]
    lines.append(f"Components: {d.counts['old']} -> {d.counts['new']}.")
    lines.append("")

    def table(title: str, head: str, rows: list[str]) -> None:
        lines.append(f"## {title} ({len(rows)})")
        lines.append("")
        if rows:
            lines.append(head)
            lines.append("|" + " --- |" * (head.count("|") - 1))
            lines.extend(rows)
        else:
            lines.append("None.")
        lines.append("")

    table(
        "Added",
        "| Component | Version | Licence |",
        [f"| {shown(e['name'])} | {_v(e['versions'])} | {_lic(e['licences'])} |" for e in d.added],
    )
    table(
        "Removed",
        "| Component | Version |",
        [f"| {shown(e['name'])} | {_v(e['versions'])} |" for e in d.removed],
    )
    table(
        "Version changes",
        "| Component | Old | New |",
        [f"| {shown(e['name'])} | {_v(e['old'])} | {_v(e['new'])} |" for e in d.version_changes],
    )
    table(
        "Licence changes",
        "| Component | Old | New | Note |",
        [
            f"| {shown(e['name'])} | {_lic(e['old'], '(none)')} | {_lic(e['new'], '(none)')} | "
            f"{', '.join(e['flags']) or '-'} |"  # type: ignore[arg-type]
            for e in d.licence_changes
        ],
    )
    table(
        "Same version, different hash",
        "| Component | Version |",
        [f"| {shown(e['name'])} | {_v(e['version'])} |" for e in d.hash_changes],
    )
    for side, label in (("old", old_name), ("new", new_name)):
        table(
            f"Without a purl or a hash in {shown(label)}",
            "| Component | Version | Missing |",
            [
                f"| {shown(e['name'])} | {_v(e['version'])} | {', '.join(e['missing'])} |"  # type: ignore[arg-type]
                for e in d.missing[side]
            ],
        )
        table(
            f"One component with several versions in {shown(label)}",
            "| Component | Versions |",
            [f"| {shown(e['name'])} | {_v(e['versions'])} |" for e in d.multi_version[side]],
        )
        table(
            f"Versions with spaces or hidden characters in {shown(label)}",
            "| Component | Version | Problem |",
            [
                f"| {shown(e['name'])} | {shown(e['version'])} | {e['problem']} |"
                for e in d.odd_versions[side]
            ],
        )
    return "\n".join(lines).rstrip() + "\n"


def render_json(d: Diff) -> str:
    return (
        json.dumps(
            {
                "format": "vilna-sbom-diff/1",
                "counts": d.counts,
                "added": d.added,
                "removed": d.removed,
                "version_changes": d.version_changes,
                "licence_changes": d.licence_changes,
                "hash_changes": d.hash_changes,
                "missing_purl_or_hash": d.missing,
                "multiple_versions": d.multi_version,
                "odd_versions": d.odd_versions,
                "changed": d.changed(),
            },
            ensure_ascii=True,
            indent=1,
        )
        + "\n"
    )


NOTES: dict[str, dict[str, object]] = {
    "en": {
        "title": "## What changed in the components",
        "none": "The components are the same as in the previous release.",
        "added": "Added ({n}): {items}.",
        "removed": "Removed ({n}): {items}.",
        "versions": "New versions ({n}): {items}.",
        "licences": "Licence changes ({n}): {items}.",
        "flag": {
            "unknown": "the new licence is unknown",
            "review": "the new licence needs a look",
            "stronger": "the new licence is stricter",
        },
        "hashes": "Same version but a different file hash ({n}): {items}.",
        "missing": "Without a purl or a hash: {n}.",
        "multi": "Listed with more than one version: {n}.",
        "odd": "Versions with spaces or hidden characters: {n}.",
    },
    "uk": {
        "title": "## Що змінилось у складі",
        "no_version": "(без версії)",
        "none": "Склад той самий, що й у попередньому випуску.",
        "added": "Додано ({n}): {items}.",
        "removed": "Прибрано ({n}): {items}.",
        "versions": "Нові версії ({n}): {items}.",
        "licences": "Зміни ліцензій ({n}): {items}.",
        "flag": {
            "unknown": "нова ліцензія невідома",
            "review": "нову ліцензію треба переглянути",
            "stronger": "нова ліцензія суворіша",
        },
        "hashes": "Та сама версія, але інший хеш файлу ({n}): {items}.",
        "missing": "Без purl або хеша: {n}.",
        "multi": "Записано з кількома версіями: {n}.",
        "odd": "Версії з пробілами або прихованими символами: {n}.",
    },
}
MAX_LISTED = 50


def _join(items: list[str]) -> str:
    text = "; ".join(items[:MAX_LISTED])
    if len(items) > MAX_LISTED:
        text += f"; ... (+{len(items) - MAX_LISTED})"
    return text


def render_notes(d: Diff, lang: str) -> str:
    t = NOTES[lang]
    flag_text: dict[str, str] = t["flag"]  # type: ignore[assignment]
    none = str(t.get("no_version", "(no version)"))

    def v(versions: object) -> str:
        return _v(versions, none)

    lines = [str(t["title"]), ""]
    body: list[str] = []
    if d.added:
        body.append(
            str(t["added"]).format(
                n=len(d.added),
                items=_join([f"{shown(e['name'])} {v(e['versions'])}" for e in d.added]),
            )
        )
    if d.removed:
        body.append(
            str(t["removed"]).format(
                n=len(d.removed),
                items=_join([f"{shown(e['name'])} {v(e['versions'])}" for e in d.removed]),
            )
        )
    if d.version_changes:
        body.append(
            str(t["versions"]).format(
                n=len(d.version_changes),
                items=_join(
                    [
                        f"{shown(e['name'])} {v(e['old'])} -> {v(e['new'])}"
                        for e in d.version_changes
                    ]
                ),
            )
        )
    if d.licence_changes:
        items = []
        for e in d.licence_changes:
            note = ", ".join(flag_text[f] for f in e["flags"])  # type: ignore[attr-defined]
            items.append(
                f"{shown(e['name'])} {_lic(e['old'])} -> {_lic(e['new'])}"
                + (f" ({note})" if note else "")
            )
        body.append(str(t["licences"]).format(n=len(d.licence_changes), items=_join(items)))
    if d.hash_changes:
        body.append(
            str(t["hashes"]).format(
                n=len(d.hash_changes),
                items=_join([shown(e["name"]) for e in d.hash_changes]),
            )
        )
    if not body:
        body.append(str(t["none"]))
    lines.extend("- " + b for b in body)
    miss = len(d.missing["new"])
    multi = len(d.multi_version["new"])
    odd = len(d.odd_versions["new"])
    if miss:
        lines.append("- " + str(t["missing"]).format(n=miss))
    if multi:
        lines.append("- " + str(t["multi"]).format(n=multi))
    if odd:
        lines.append("- " + str(t["odd"]).format(n=odd))
    return "\n".join(lines) + "\n"


# --- command line ------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sbom_diff.py",
        description="Difference between two CycloneDX JSON SBOMs. "
        "Switched off unless VILNA_SBOM_DIFF=1.",
    )
    p.add_argument("old", help="the older CycloneDX JSON")
    p.add_argument("new", help="the newer CycloneDX JSON")
    p.add_argument("--json", action="store_true", help="JSON output")
    p.add_argument("--release-notes", action="store_true", help="a plain-language section")
    p.add_argument("--lang", default="en", help="language of the release notes: en or uk")
    p.add_argument("--localedir", help="where the gettext catalogues are")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    t = Translator(None, args.localedir)
    if not enabled():
        print(f"{DOMAIN}: {t(M['switched_off'])}", file=sys.stderr)
        return 2
    try:
        if args.lang not in NOTES:
            raise InputError("bad_lang")
        if args.json and args.release_notes:
            raise InputError("two_formats")
        old = collect(load_bom(args.old), args.old)
        new = collect(load_bom(args.new), args.new)
        d = diff_boms(old, new)
    except InputError as err:
        print(f"{DOMAIN}: {err.text(t)}", file=sys.stderr)
        return 2
    except (OSError, ValueError, RecursionError) as err:
        print(f"{DOMAIN}: cannot compare ({type(err).__name__}).", file=sys.stderr)
        return 2
    if args.json:
        sys.stdout.write(render_json(d))
    elif args.release_notes:
        sys.stdout.write(render_notes(d, args.lang))
    else:
        sys.stdout.write(render_markdown(d, args.old, args.new))
    return 1 if d.changed() else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
