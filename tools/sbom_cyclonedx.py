#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a CycloneDX 1.6 JSON SBOM from tools/sbom.py and tools/sbom_image.py.

    python3 tools/sbom_cyclonedx.py                          # the document on stdout
    python3 tools/sbom_cyclonedx.py --version 0.4 --out vilna.cdx.json
    python3 tools/sbom_cyclonedx.py --check                  # build it and check its integrity (CI)
    python3 tools/sbom_cyclonedx.py --created 2026-11-30T10:00:00Z --root /path/to/checkout
    python3 tools/sbom_cyclonedx.py --versions versions.json # RPM versions for the image half

The data comes from the two SPDX generators, by import: ``sbom.build`` (our code,
locked dependencies, Tinta bundles) and ``sbom_image.build`` (the openSUSE packages
the images install). This tool does not parse lock files, specs or KIWI itself.

The document is CycloneDX 1.6 JSON with the fields BSI TR-03183-2 requires, when
the source data has them:

* supplier, name, version, licence, hash — on each component;
* dependency relationships — the ``dependencies`` array;
* author of the SBOM — ``metadata.authors`` and ``metadata.tools``;
* timestamp — ``metadata.timestamp``, from SOURCE_DATE_EPOCH, else ``--created``,
  else the clock (the same rule as ``tools/sbom.py``).

A field that the SPDX documents do not have is left out and listed as a warning
(``<bom-ref>: warning: missing <field> (BSI TR-03183-2)``). Nothing is invented:
NOASSERTION is not written as a licence, a version, a supplier or a hash; our own
components keep having no hash, locked packages keep having no licence, image RPMs
keep having no version until ``--versions`` fills it.

``--check`` checks the built document: ``bomFormat`` and ``specVersion``; a
``urn:uuid:`` serial number; a timestamp and an author; unique ``bom-ref`` values;
every ``dependsOn`` points at a component that exists; every component has a type
and a name. Missing BSI fields are warnings, not errors. Exit 0 allows warnings;
exit 1 means errors (nothing is written); exit 2 is a wrong call.

The output is deterministic: the same files and the same timestamp give the same
bytes. The serial number is a UUID v5 of the content without the timestamp, so it
does not depend on the clock once the timestamp is fixed. Only ASCII is written
(non-ASCII characters are ``\\u`` escapes). Only ``git ls-files`` is run; nothing
is read from the network.

Exit code: 0 all good (warnings allowed), 1 problems found (nothing is written), 2 wrong call.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import sbom  # noqa: E402
import sbom_image  # noqa: E402

ROOT = TOOLS.parent
SPEC_VERSION = "1.6"
BOM_FORMAT = "CycloneDX"
BOM_VERSION = 1
TOOL_NAME = "vilna-tools-sbom-cyclonedx"
AUTHOR_NAME = "Vilna OS project"
DEFAULT_VERSION = sbom.DEFAULT_VERSION
SOURCE_PREFIX = "src"
IMAGE_PREFIX = "img"
ROOT_SPDX = sbom.ROOT_ID
SERIAL_BASE = "https://vilnaos.com/cdx/"
CREATED_RE = sbom.CREATED_RE
VERSION_RE = sbom.VERSION_RE
UUID_RE = re.compile(
    r"^urn:uuid:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
BSI_COMPONENT_FIELDS = ("supplier", "name", "version", "license", "hash")
# SPDX algorithm name -> CycloneDX 1.6 ``alg`` enum.
HASH_ALG = {
    "SHA256": "SHA-256",
    "SHA-256": "SHA-256",
    "SHA1": "SHA-1",
    "SHA-1": "SHA-1",
    "SHA384": "SHA-384",
    "SHA-384": "SHA-384",
    "SHA512": "SHA-512",
    "SHA-512": "SHA-512",
    "SHA3-256": "SHA3-256",
    "SHA3-384": "SHA3-384",
    "SHA3-512": "SHA3-512",
    "MD5": "MD5",
    "BLAKE2b-256": "BLAKE2b-256",
    "BLAKE2b-384": "BLAKE2b-384",
    "BLAKE2b-512": "BLAKE2b-512",
    "BLAKE3": "BLAKE3",
}
PURPOSE_TYPE = {
    "OPERATING-SYSTEM": "operating-system",
    "APPLICATION": "application",
    "LIBRARY": "library",
    "FRAMEWORK": "framework",
    "CONTAINER": "container",
    "DEVICE": "device",
    "FIRMWARE": "firmware",
    "FILE": "file",
    "INSTALL": "application",
    "ARCHIVE": "file",
    "SOURCE": "file",
    "OTHER": "library",
}
DEPENDENCY_KINDS = frozenset({"CONTAINS", "DEPENDS_ON"})
SUPPLIER_PREFIXES = ("Organization: ", "Person: ", "Tool: ")


@dataclass(frozen=True)
class Problem:
    path: str
    text: str
    warning: bool = False

    def __str__(self) -> str:
        return f"{self.path}: {'warning: ' if self.warning else ''}{self.text}"


def adopt(problem: object) -> Problem:
    """Copy a Problem from ``sbom`` or ``sbom_image`` into this module's type."""
    path = getattr(problem, "path", "document")
    text = getattr(problem, "text", str(problem))
    warning = bool(getattr(problem, "warning", False))
    return Problem(str(path), str(text), warning)


def bom_ref(prefix: str, spdx_id: str) -> str:
    return f"{prefix}:{spdx_id}"


def is_asserted(value: object) -> bool:
    return isinstance(value, str) and value.strip() and value.strip() != sbom.NOASSERTION


def organization_name(value: str) -> str:
    text = value.strip()
    for prefix in SUPPLIER_PREFIXES:
        if text.startswith(prefix):
            return text[len(prefix) :].strip()
    return text


def cdx_license(expr: str) -> dict:
    """A CycloneDX licence object for an SPDX expression; never ``NOASSERTION``."""
    token = expr.strip()
    if sbom.LICENSE_ID_RE.fullmatch(token) and not token.startswith(
        ("LicenseRef-", "DocumentRef-")
    ):
        return {"license": {"id": token}}
    if token.startswith("LicenseRef-") or token.startswith("DocumentRef-"):
        return {"license": {"name": token}}
    return {"expression": token}


def license_from(pkg: dict) -> dict | None:
    """The concluded licence if it is real, else the declared one; otherwise None."""
    for key in ("licenseConcluded", "licenseDeclared"):
        value = pkg.get(key)
        if not is_asserted(value):
            continue
        expr = sbom.license_expression(value)
        if expr:
            return cdx_license(expr)
        return cdx_license(str(value).strip())
    return None


def hashes_from(pkg: dict) -> list[dict]:
    raw = pkg.get("checksums")
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        alg = HASH_ALG.get(str(item.get("algorithm", "")).strip())
        content = item.get("checksumValue")
        if not alg or not isinstance(content, str) or not re.fullmatch(r"[0-9a-fA-F]+", content):
            continue
        key = (alg, content.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append({"alg": alg, "content": content.lower()})
    return sorted(out, key=lambda h: (h["alg"], h["content"]))


def purl_from(pkg: dict) -> str | None:
    refs = pkg.get("externalRefs")
    if not isinstance(refs, list):
        return None
    for ref in refs:
        if isinstance(ref, dict) and ref.get("referenceType") == "purl":
            locator = ref.get("referenceLocator")
            if isinstance(locator, str) and locator.startswith("pkg:"):
                return locator
    return None


def component_type(pkg: dict) -> str:
    purpose = pkg.get("primaryPackagePurpose")
    if isinstance(purpose, str) and purpose in PURPOSE_TYPE:
        return PURPOSE_TYPE[purpose]
    ident = str(pkg.get("SPDXID", ""))
    if ident.startswith("SPDXRef-Image-"):
        return "operating-system"
    if ident.startswith("SPDXRef-Bundle-"):
        return "application"
    return "library"


def supplier_from(pkg: dict) -> dict | None:
    value = pkg.get("supplier")
    if not is_asserted(value):
        return None
    name = organization_name(str(value))
    return {"name": name} if name else None


def version_from(pkg: dict) -> str | None:
    value = pkg.get("versionInfo")
    return value.strip() if is_asserted(value) else None


def component_from(pkg: dict, ref: str, problems: list[Problem]) -> dict:
    """One CycloneDX component; missing BSI fields are warnings, not invented values."""
    name = pkg.get("name")
    label = ref
    if not isinstance(name, str) or not name.strip():
        problems.append(Problem(label, "name is missing or empty"))
        name = ""
    else:
        name = name.strip()
    comp: dict = {"type": component_type(pkg), "bom-ref": ref, "name": name}
    version = version_from(pkg)
    if version:
        comp["version"] = version
    else:
        problems.append(Problem(label, "missing version (BSI TR-03183-2)", True))
    supplier = supplier_from(pkg)
    if supplier:
        comp["supplier"] = supplier
    else:
        problems.append(Problem(label, "missing supplier (BSI TR-03183-2)", True))
    licence = license_from(pkg)
    if licence:
        comp["licenses"] = [licence]
    else:
        problems.append(Problem(label, "missing license (BSI TR-03183-2)", True))
    hashes = hashes_from(pkg)
    if hashes:
        comp["hashes"] = hashes
    else:
        problems.append(Problem(label, "missing hash (BSI TR-03183-2)", True))
    purl = purl_from(pkg)
    if purl:
        comp["purl"] = purl
    info = pkg.get("sourceInfo")
    if isinstance(info, str) and info.strip():
        comp["description"] = info.strip()
    download = pkg.get("downloadLocation")
    if isinstance(download, str) and download.startswith(("http://", "https://")):
        comp["externalReferences"] = [{"type": "distribution", "url": download}]
    return comp


def map_packages(
    packages: object, prefix: str, problems: list[Problem]
) -> tuple[dict[str, dict], dict[str, str]]:
    """``spdx_id -> component`` and ``spdx_id -> bom-ref`` for one SPDX document."""
    comps: dict[str, dict] = {}
    refs: dict[str, str] = {}
    if not isinstance(packages, list):
        problems.append(Problem("packages", "must be a list"))
        return comps, refs
    for n, pkg in enumerate(packages):
        where = f"packages[{n}]"
        if not isinstance(pkg, dict):
            problems.append(Problem(where, "a package must be an object"))
            continue
        ident = pkg.get("SPDXID")
        if not isinstance(ident, str) or not ident:
            problems.append(Problem(where, "SPDXID is missing"))
            continue
        if ident in refs:
            problems.append(Problem(where, f"SPDXID {ident} is used twice"))
            continue
        ref = bom_ref(prefix, ident)
        refs[ident] = ref
        comps[ident] = component_from(pkg, ref, problems)
    return comps, refs


def collect_edges(
    relationships: object, refs: dict[str, str], problems: list[Problem], origin: str
) -> tuple[dict[str, set[str]], set[str]]:
    """``bom-ref -> dependsOn`` and the set of DESCRIBES targets (as bom-refs)."""
    edges: dict[str, set[str]] = defaultdict(set)
    described: set[str] = set()
    if not isinstance(relationships, list):
        problems.append(Problem(f"{origin}.relationships", "must be a list"))
        return edges, described
    for n, rel in enumerate(relationships):
        where = f"{origin}.relationships[{n}]"
        if not isinstance(rel, dict):
            problems.append(Problem(where, "a relationship must be an object"))
            continue
        source = rel.get("spdxElementId")
        kind = rel.get("relationshipType")
        target = rel.get("relatedSpdxElement")
        if kind == "DESCRIBES" and source == "SPDXRef-DOCUMENT" and target in refs:
            described.add(refs[target])
            continue
        if kind not in DEPENDENCY_KINDS:
            continue
        if source not in refs or target not in refs:
            # DOCUMENT CONTAINS nothing; dangling edges are reported by the SPDX check.
            continue
        edges[refs[source]].add(refs[target])
    return edges, described


def content_hash(doc: dict) -> str:
    """SHA-256 of the document without ``timestamp`` and ``serialNumber``."""
    body = json.loads(json.dumps(doc))
    body.pop("serialNumber", None)
    meta = body.get("metadata")
    if isinstance(meta, dict):
        meta.pop("timestamp", None)
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def assign_serial(doc: dict, version: str) -> None:
    digest = content_hash(doc)
    ident = uuid.uuid5(uuid.NAMESPACE_URL, f"{SERIAL_BASE}vilna-{version}-{digest}")
    doc["serialNumber"] = f"urn:uuid:{ident}"


def tools_block() -> dict:
    return {
        "components": [
            {
                "type": "application",
                "name": TOOL_NAME,
                "description": (
                    "Builds CycloneDX 1.6 JSON from tools/sbom.py and tools/sbom_image.py"
                ),
            }
        ]
    }


def merge_edges(*groups: dict[str, set[str]]) -> dict[str, set[str]]:
    merged: dict[str, set[str]] = defaultdict(set)
    for group in groups:
        for src, dests in group.items():
            merged[src].update(dests)
    return merged


def convert(
    source_doc: dict,
    image_doc: dict,
    created: str,
    version: str,
    problems: list[Problem],
) -> dict:
    """Turn the two SPDX documents into one CycloneDX 1.6 document."""
    source_comps, source_refs = map_packages(source_doc.get("packages"), SOURCE_PREFIX, problems)
    image_comps, image_refs = map_packages(image_doc.get("packages"), IMAGE_PREFIX, problems)
    source_edges, source_described = collect_edges(
        source_doc.get("relationships"), source_refs, problems, "source"
    )
    image_edges, image_described = collect_edges(
        image_doc.get("relationships"), image_refs, problems, "image"
    )
    edges = merge_edges(source_edges, image_edges)

    root_id = ROOT_SPDX if ROOT_SPDX in source_comps else next(iter(source_described), None)
    if root_id is None or root_id not in source_comps:
        problems.append(Problem("metadata.component", "the source SBOM has no root package"))
        root = {
            "type": "operating-system",
            "bom-ref": bom_ref(SOURCE_PREFIX, ROOT_SPDX),
            "name": "Vilna OS",
        }
        if version:
            root["version"] = version
        root_ref = root["bom-ref"]
    else:
        root = source_comps.pop(root_id)
        root_ref = root["bom-ref"]

    # Images are the other half of the product: the root depends on each described image.
    edges[root_ref].update(image_described)

    components = list(source_comps.values()) + list(image_comps.values())
    components.sort(key=lambda c: c["bom-ref"])
    used = {root_ref}
    for comp in components:
        if comp["bom-ref"] in used:
            problems.append(Problem(comp["bom-ref"], "bom-ref is used twice"))
        used.add(comp["bom-ref"])

    all_refs = used | set(edges)
    dep_entries = []
    for ref in sorted(all_refs):
        if ref not in used:
            problems.append(Problem(ref, "dependsOn refers to a component that does not exist"))
            continue
        deps = sorted(edges.get(ref, ()))
        for dest in deps:
            if dest not in used:
                problems.append(
                    Problem(ref, f"dependsOn {dest} refers to a component that does not exist")
                )
        dep_entries.append({"ref": ref, "dependsOn": deps})

    doc: dict = {
        "bomFormat": BOM_FORMAT,
        "specVersion": SPEC_VERSION,
        "version": BOM_VERSION,
        "metadata": {
            "timestamp": created,
            "tools": tools_block(),
            "authors": [{"name": AUTHOR_NAME}],
            "component": root,
        },
        "components": components,
        "dependencies": dep_entries,
    }
    assign_serial(doc, version)
    return doc


def check_component(comp: object, where: str, refs: set[str]) -> list[Problem]:
    if not isinstance(comp, dict):
        return [Problem(where, "a component must be an object")]
    problems: list[Problem] = []
    ident = comp.get("bom-ref")
    if not isinstance(ident, str) or not ident:
        problems.append(Problem(where, "bom-ref is missing or empty"))
    elif ident in refs:
        problems.append(Problem(where, f"bom-ref {ident} is used twice"))
    else:
        refs.add(ident)
    name = comp.get("name")
    if not isinstance(name, str) or not name.strip():
        problems.append(Problem(where, "name is missing or empty"))
    typ = comp.get("type")
    if not isinstance(typ, str) or not typ:
        problems.append(Problem(where, "type is missing or empty"))
    # Invented placeholders must not appear in a written document.
    for key, bad in (
        ("licenses", "NOASSERTION"),
        ("version", sbom.NOASSERTION),
    ):
        value = comp.get(key)
        if key == "version" and value == bad:
            problems.append(Problem(where, "version must be omitted when it is not known"))
        if key == "licenses" and isinstance(value, list):
            text = json.dumps(value)
            if "NOASSERTION" in text:
                problems.append(Problem(where, "license must be omitted when it is not known"))
    return problems


def check_document(doc: object) -> list[Problem]:
    """The integrity of a CycloneDX 1.6 document (see the module docstring)."""
    if not isinstance(doc, dict):
        return [Problem("document", "must be a JSON object")]
    problems: list[Problem] = []
    if doc.get("bomFormat") != BOM_FORMAT:
        problems.append(Problem("bomFormat", f"must be {BOM_FORMAT}"))
    if doc.get("specVersion") != SPEC_VERSION:
        problems.append(Problem("specVersion", f"must be {SPEC_VERSION}"))
    if doc.get("version") != BOM_VERSION:
        problems.append(Problem("version", f"must be {BOM_VERSION}"))
    serial = doc.get("serialNumber")
    if not isinstance(serial, str) or not UUID_RE.fullmatch(serial):
        problems.append(Problem("serialNumber", "must be a urn:uuid: UUID"))
    meta = doc.get("metadata")
    if not isinstance(meta, dict):
        return problems + [Problem("metadata", "must be an object")]
    created = meta.get("timestamp")
    if not isinstance(created, str) or not CREATED_RE.fullmatch(created):
        problems.append(Problem("metadata.timestamp", "must look like 2026-11-30T10:00:00Z"))
    authors = meta.get("authors")
    tools = meta.get("tools")
    has_author = isinstance(authors, list) and any(
        isinstance(a, dict) and isinstance(a.get("name"), str) and a["name"].strip()
        for a in authors
    )
    has_tool = False
    if isinstance(tools, dict):
        tool_comps = tools.get("components")
        if isinstance(tool_comps, list):
            has_tool = any(
                isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"].strip()
                for t in tool_comps
            )
    elif isinstance(tools, list):
        has_tool = any(
            isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"].strip()
            for t in tools
        )
    if not has_author and not has_tool:
        problems.append(Problem("metadata", "missing author of the SBOM (BSI TR-03183-2)"))
    refs: set[str] = set()
    root = meta.get("component")
    problems.extend(check_component(root, "metadata.component", refs))
    components = doc.get("components")
    if not isinstance(components, list):
        problems.append(Problem("components", "must be a list"))
        components = []
    for n, comp in enumerate(components):
        problems.extend(check_component(comp, f"components[{n}]", refs))
    deps = doc.get("dependencies")
    if not isinstance(deps, list):
        return problems + [Problem("dependencies", "must be a list")]
    seen_dep: set[str] = set()
    for n, entry in enumerate(deps):
        where = f"dependencies[{n}]"
        if not isinstance(entry, dict):
            problems.append(Problem(where, "a dependency entry must be an object"))
            continue
        ref = entry.get("ref")
        if not isinstance(ref, str) or ref not in refs:
            problems.append(Problem(where, f"ref {ref!r} is not a component of the document"))
        elif ref in seen_dep:
            problems.append(Problem(where, f"ref {ref} is listed twice"))
        else:
            seen_dep.add(ref)
        children = entry.get("dependsOn", [])
        if not isinstance(children, list):
            problems.append(Problem(where, "dependsOn must be a list"))
            continue
        seen_child: set[str] = set()
        for child in children:
            if not isinstance(child, str) or child not in refs:
                problems.append(
                    Problem(where, f"dependsOn {child!r} is not a component of the document")
                )
            elif child in seen_child:
                problems.append(Problem(where, f"dependsOn {child} is listed twice"))
            else:
                seen_child.add(child)
    return problems


def missing_counts(problems: Sequence[Problem]) -> dict[str, int]:
    counts = dict.fromkeys(BSI_COMPONENT_FIELDS, 0)
    for problem in problems:
        if not problem.warning:
            continue
        for field in BSI_COMPONENT_FIELDS:
            if problem.text.startswith(f"missing {field} "):
                counts[field] += 1
    return counts


def build(
    root: Path,
    files: Iterable[str],
    version: str,
    created: str,
    versions: dict[str, str] | None = None,
) -> tuple[dict, list[Problem]]:
    """The CycloneDX document for the tracked ``files`` under ``root``, and what went wrong."""
    tracked = sorted(set(files))
    problems: list[Problem] = []
    source_doc, source_problems = sbom.build(root, tracked, version, created)
    problems.extend(adopt(p) for p in source_problems)
    problems.extend(adopt(p) for p in sbom.check_document(source_doc))
    image_doc, image_problems = sbom_image.build(root, tracked, version, created, versions)
    problems.extend(adopt(p) for p in image_problems)
    if image_doc.get("packages"):
        problems.extend(adopt(p) for p in sbom_image.check_document(image_doc))
    doc = convert(source_doc, image_doc, created, version, problems)
    problems.extend(check_document(doc))
    return doc, problems


def render(doc: dict) -> str:
    return json.dumps(doc, indent=2) + "\n"


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sbom_cyclonedx.py",
        description="Build a CycloneDX 1.6 JSON SBOM of Vilna OS from tools/sbom.py and "
        "tools/sbom_image.py.",
    )
    p.add_argument("--version", default=DEFAULT_VERSION, help="version of Vilna OS")
    p.add_argument("--out", metavar="FILE", help="write the document here, not to stdout")
    p.add_argument("--created", metavar="TIME", help="created time, like 2026-11-30T10:00:00Z")
    p.add_argument("--versions", metavar="FILE", help="JSON {rpm name: version-release}")
    p.add_argument("--check", action="store_true", help="check the document's integrity (CI)")
    p.add_argument(
        "--root", metavar="DIR", default=str(ROOT), help="the repository (default: this one)"
    )
    return p


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as stop:
        return 0 if stop.code == 0 else 2
    if not VERSION_RE.fullmatch(args.version):
        print(
            f"--version {args.version!r}: use letters, digits and . + ~ _ - only", file=sys.stderr
        )
        return 2
    try:
        created = sbom.created_time(args.created, dict(os.environ), datetime.now(UTC))
    except ValueError as err:
        print(err, file=sys.stderr)
        return 2
    versions: dict[str, str] | None = None
    if args.versions:
        try:
            versions = sbom_image.load_versions(args.versions)
        except (OSError, ValueError, json.JSONDecodeError) as err:
            print(f"--versions {args.versions}: {err}", file=sys.stderr)
            return 2
    root = Path(args.root)
    try:
        files = sbom.tracked_files(root)
    except (OSError, subprocess.CalledProcessError) as err:
        print(f"cannot list files with git ls-files in {root}: {err}", file=sys.stderr)
        return 2
    doc, problems = build(root, files, args.version, created, versions)
    for problem in problems:
        print(problem, file=sys.stderr)
    errors = sum(not p.warning for p in problems)
    components = 1 + len(doc.get("components", []))
    if errors:
        print(
            f"SBOM not written: {errors} errors, {len(problems) - errors} warnings", file=sys.stderr
        )
        return 1
    if args.out:
        try:
            Path(args.out).write_text(render(doc), encoding="utf-8", newline="\n")
        except OSError as err:
            print(f"cannot write {args.out}: {err}", file=sys.stderr)
            return 2
    elif not args.check:
        sys.stdout.write(render(doc))
    if args.check or args.out:
        gaps = missing_counts(problems)
        gap_text = ", ".join(f"{field}={count}" for field, count in gaps.items())
        print(
            f"SBOM ok: {components} components, {len(doc.get('dependencies', []))} dependencies, "
            f"{len(problems)} warnings (missing BSI: {gap_text})",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
