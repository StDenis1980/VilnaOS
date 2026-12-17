#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the release SBOM of Vilna OS as CycloneDX 1.6 JSON (CRA Annex I II(1), BSI TR-03183-2).

    python3 tools/sbom_cdx.py --check                          # build every part and check it (CI)
    python3 tools/sbom_cdx.py --part all --version 0.1.0 --out vilna-0.1.0.cdx.json
    python3 tools/sbom_cdx.py --part gloxi --version 0.2.0a1 \\
        --artifact Gloxi=gloxi.flatpak --out gloxi-0.2.0a1.cdx.json
    python3 tools/sbom_cdx.py --part image --version 0.1.0 \\
        --image-packages Vilna-Live=Vilna-Live.x86_64-0.1.0-Build7.2.packages \\
        --artifact Vilna-Live=Vilna-Live-0.1.0-x86_64.iso --out vilna-image-0.1.0.cdx.json

docs/sbom.md says which document goes with which release and what each field means.

What goes in. The two SPDX 2.3 builders stay the source of the inventory, so the lists
are read in one place only:

* ``code``: our own components (pyproject, Cargo and RPM specs), their locked
  dependencies (uv.lock, Cargo.lock) and the Tinta Office bundles, from ``tools/sbom.py``;
* ``image``: the KIWI images and the openSUSE packages they install, from
  ``tools/sbom_image.py``. With ``--image-packages IMAGE=FILE`` the list of installed
  RPMs that KIWI writes next to a built image (``<image>.packages``, one
  ``name|epoch|version|release|arch|disturl|license`` line per RPM) fills in versions,
  architectures, file names and licences, and adds the packages the solver pulled in.
  The image's dependency list is then marked complete;
* ``models``: the weights Gloxi uses (every ``ModelFile(...)`` in ``gloxi/src``: language
  models, speech and voice packs) with their URL, SHA-256, size and licence. A model a
  spec of ``obs/packages`` ships (the default model) is ``required`` and the package
  depends on it; the others are ``optional``: Gloxi downloads them only after a yes;
* ``gloxi``: what the Gloxi Flatpak release carries: the ``gloxi`` project, its locked
  dependencies and the models it can download;
* ``all`` (the default): code, image and models under one root, "Vilna OS".

BSI TR-03183-2 (2.1.0) asks for fields the sources do not have everywhere. The tool
writes what it knows and never invents a value; ``--check`` counts each missing field
(SHA-512, file name, licence, creator, version) and prints it as a warning, so the gaps
are visible in every release. The flags ``executable``, ``archive`` and ``structured`` are
written as properties of the BSI taxonomy (``bsi:component:*``), worked out from the
file type. SHA-512 can only come from the delivered file: ``--artifact [NAME=]PATH``
hashes a file (SHA-256 and SHA-512) and adds it to the component with that name, or,
without ``NAME=``, to the component whose file name is the file's name. A SHA-256 that
does not match the one already known is an error.

Dependencies: every component gets an entry in ``dependencies``. ``compositions`` says
how complete each list is: ``complete`` for our own components (the whole lock closure),
the models and the root; ``unknown`` for third-party packages, whose own dependencies the
lock files flatten away, and for the openSUSE packages; an image without
``--image-packages`` is ``incomplete`` (the solver adds packages nobody names).

The output is deterministic: the same files and arguments give the same bytes.
``timestamp`` comes from SOURCE_DATE_EPOCH, else ``--created``, else the clock; the
serial number is a UUID made from the content without the timestamp.

Only ``git ls-files`` is run; nothing is read from the network. Only ASCII is written.
Nothing is written when a source or a file given on the command line cannot be read.

Exit code: 0 all good (warnings allowed), 1 problems found (nothing is written), 2 wrong call.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import sbom  # noqa: E402  (after sys.path.insert above)
import sbom_image  # noqa: E402

Problem = sbom.Problem

SPEC_VERSION = "1.6"
SCHEMA = "http://cyclonedx.org/schema/bom-1.6.schema.json"
PARTS = ("all", "code", "image", "models", "gloxi")
DEFAULT_VERSION = "0.0.0-dev"
SITE = "https://vilnaos.com"
REPO_URL = sbom.REPO_URL
MANUFACTURER = {"name": "Vilna OS project", "url": [SITE]}
TOOL_NAME = "vilna-tools-sbom-cdx"
MODEL_ROOT = "gloxi/src/"
GLOXI_PROJECT = "gloxi/pyproject.toml"
SPECS = "obs/packages/"
BSI = "bsi:component:"
EFFECTIVE = f"{BSI}effectiveLicence"  # British spelling, as in BSI's taxonomy
FILE_PROPS = frozenset(f"{BSI}{n}" for n in ("filename", "executable", "archive", "structured"))
HASH_ALGS = {"SHA-256": 64, "SHA-512": 128}
NOASSERTION = sbom.NOASSERTION
VERSION_RE = sbom.VERSION_RE
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._+()-]*$")
SERIAL_RE = re.compile(r"^urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
COMPONENT_TYPES = frozenset(
    {"application", "library", "operating-system", "machine-learning-model", "data", "file"}
)
AGGREGATES = frozenset({"complete", "incomplete", "unknown"})
CHUNK = 1 << 20

# File types: (executable, archive, structured). BSI's taxonomy (v0.1.2) calls a file
# structured when "metadata of the contents is still present": a package format (RPM,
# wheel, crate, Flatpak, an image) is structured, a plain compressed archive or a bare
# weights file is not. docs/sbom.md notes this reading.
FILE_KINDS: tuple[tuple[str, tuple[bool, bool, bool]], ...] = (
    (".rpm", (True, True, True)),
    (".whl", (True, True, True)),
    (".crate", (True, True, True)),
    (".flatpak", (True, True, True)),
    (".tar.gz", (True, True, False)),
    (".tgz", (True, True, False)),
    (".zip", (True, True, False)),
    (".iso", (True, True, True)),
    (".qcow2", (True, True, True)),
    (".raw", (True, True, True)),
    (".tar.bz2", (False, True, False)),
    (".gguf", (False, False, False)),
    (".onnx", (False, False, False)),
)
MODEL_KINDS = frozenset({".gguf", ".onnx", ".tar.bz2"})


# ---------------------------------------------------------------- models


@dataclass
class Model:
    name: str
    filename: str
    url: str
    sha256: str
    size: int
    source: str
    licence: str
    where: str  # the file and line of the ModelFile(...) call
    shipped_by: list[str] = field(default_factory=list)  # specs that install it


class Unresolved(Exception):
    pass


def const_value(node: ast.AST, env: dict[str, object]) -> object:
    """A literal, a module constant, an f-string or + of them, or N_("...")."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant):
                parts.append(str(value.value))
            elif isinstance(value, ast.FormattedValue) and value.format_spec is None:
                parts.append(str(const_value(value.value, env)))
            else:
                raise Unresolved(ast.dump(value))
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = const_value(node.left, env), const_value(node.right, env)
        if isinstance(left, str) and isinstance(right, str):
            return left + right
        if isinstance(left, int) and isinstance(right, int):
            return left + right
        raise Unresolved("mixed +")
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"N_", "_"}
        and len(node.args) == 1
    ):
        return const_value(node.args[0], env)
    raise Unresolved(type(node).__name__)


def module_constants(tree: ast.Module) -> dict[str, object]:
    env: dict[str, object] = {}
    for stmt in tree.body:
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(stmt, ast.Assign):
            targets, value = list(stmt.targets), stmt.value
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            targets, value = [stmt.target], stmt.value
        if value is None:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                try:
                    found = const_value(value, env)
                except Unresolved:
                    continue
                if isinstance(found, (str, int)):
                    env[target.id] = found
    return env


MODEL_FIELDS = ("name", "filename", "url", "sha256", "size", "source", "licence")


def parse_models(path: str, text: str, problems: list[Problem]) -> list[Model]:
    try:
        tree = ast.parse(text, filename=path)
    except SyntaxError as err:
        problems.append(Problem(path, f"cannot parse: {err}"))
        return []
    env = module_constants(tree)
    models: list[Model] = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "ModelFile"
        ):
            continue
        where = f"{path}:{node.lineno}"
        values: dict[str, object] = {}
        for kw in node.keywords:
            if kw.arg in MODEL_FIELDS:
                try:
                    values[kw.arg] = const_value(kw.value, env)
                except Unresolved:
                    problems.append(Problem(where, f"ModelFile {kw.arg}= is not a constant"))
        missing = [k for k in MODEL_FIELDS if k not in values]
        if missing:
            if not any(p.path == where for p in problems):
                problems.append(Problem(where, f"ModelFile without {', '.join(missing)}"))
            continue
        sha = str(values["sha256"]).lower()
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            problems.append(Problem(where, "ModelFile sha256 is not 64 hex digits"))
            continue
        if not isinstance(values["size"], int) or values["size"] <= 0:
            problems.append(Problem(where, "ModelFile size is not a positive number"))
            continue
        models.append(
            Model(
                name=str(values["name"]),
                filename=str(values["filename"]),
                url=str(values["url"]),
                sha256=sha,
                size=int(values["size"]),
                source=str(values["source"]),
                licence=str(values["licence"]),
                where=where,
            )
        )
    return models


def collect_models(root: Path, tracked: Sequence[str], problems: list[Problem]) -> list[Model]:
    models: dict[str, Model] = {}
    for path in tracked:
        if not (path.startswith(MODEL_ROOT) and path.endswith(".py")):
            continue
        text = sbom.read_text(root, path, problems)
        if text is None or "ModelFile(" not in text:
            continue
        for model in parse_models(path, text, problems):
            seen = models.get(model.filename)
            if seen is not None:
                if seen.sha256 != model.sha256:
                    problems.append(
                        Problem(
                            model.where,
                            f"{model.filename} has another SHA-256 than at {seen.where}",
                        )
                    )
                continue
            models[model.filename] = model
    for path in tracked:
        if not path.startswith(SPECS) or not path.endswith((".spec", "/_service")):
            continue
        text = sbom.read_text(root, path, problems)
        if text is None:
            continue
        for model in models.values():
            if model.filename in text and model.sha256 in text:
                spec = path if path.endswith(".spec") else None
                folder = PurePosixPath(path).parent.name
                model.shipped_by.append(spec or f"{SPECS}{folder}/{folder}.spec")
    for model in models.values():
        model.shipped_by = sorted(set(model.shipped_by))
    return sorted(models.values(), key=lambda m: m.filename)


# ---------------------------------------------------------------- KIWI .packages


@dataclass
class InstalledRpm:
    name: str
    version: str  # [epoch:]version-release
    arch: str
    licence: str
    disturl: str

    @property
    def filename(self) -> str:
        bare = self.version.split(":", 1)[-1]
        return f"{self.name}-{bare}.{self.arch}.rpm"

    @property
    def purl(self) -> str:
        bare = self.version.split(":", 1)[-1]
        qualifiers = [f"arch={quote(self.arch, safe='')}"]
        if ":" in self.version:
            qualifiers.append(f"epoch={self.version.split(':', 1)[0]}")
        return f"pkg:rpm/opensuse/{quote(self.name, safe='')}@{quote(bare, safe='')}?" + "&".join(
            qualifiers
        )


def parse_kiwi_packages(path: str, text: str, problems: list[Problem]) -> dict[str, InstalledRpm]:
    """KIWI's list of installed RPMs: ``name|epoch|version|release|arch|disturl|license``."""
    rpms: dict[str, InstalledRpm] = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        cells = line.split("|")
        if len(cells) < 5:
            problems.append(Problem(f"{path}:{number}", "expected name|epoch|version|release|arch"))
            continue
        name, epoch, version, release, arch = (c.strip() for c in cells[:5])
        disturl = cells[5].strip() if len(cells) > 5 else ""
        licence = "|".join(cells[6:]).strip() if len(cells) > 6 else ""
        if not sbom_image.RPM_NAME_RE.fullmatch(name) or not version or not release:
            problems.append(Problem(f"{path}:{number}", f"not an RPM entry: {line[:80]!r}"))
            continue
        if name == "gpg-pubkey":
            continue  # imported keys, not packages
        full = f"{version}-{release}"
        if epoch and epoch not in {"(none)", "0"}:
            full = f"{epoch}:{full}"
        if not sbom_image.RPM_VERSION_RE.fullmatch(full) or not re.fullmatch(r"[\w.-]+", arch):
            problems.append(Problem(f"{path}:{number}", f"unusable version or arch: {line[:80]!r}"))
            continue
        if name in rpms and rpms[name].version != full:
            problems.append(
                Problem(f"{path}:{number}", f"{name} twice, {rpms[name].version} and {full}", True)
            )
        rpms[name] = InstalledRpm(name, full, arch, licence, disturl)
    return rpms


# ---------------------------------------------------------------- components


def file_flags(filename: str) -> tuple[bool, bool, bool] | None:
    lower = filename.lower()
    for suffix, flags in FILE_KINDS:
        if lower.endswith(suffix):
            return flags
    return None


def bsi_properties(filename: str | None, default_executable: bool) -> list[dict]:
    props: list[dict] = []
    flags = file_flags(filename) if filename else None
    if filename:
        props.append({"name": f"{BSI}filename", "value": filename})
    if flags is None:
        # Without a known file type only "executable" is said, from what the component is.
        if default_executable or filename is not None:
            value = "executable" if default_executable else "non-executable"
            props.append({"name": f"{BSI}executable", "value": value})
        return props
    executable, archive, structured = flags
    props.append(
        {"name": f"{BSI}executable", "value": "executable" if executable else "non-executable"}
    )
    props.append({"name": f"{BSI}archive", "value": "archive" if archive else "no archive"})
    props.append(
        {"name": f"{BSI}structured", "value": "structured" if structured else "unstructured"}
    )
    return props


def file_props(props: list[dict]) -> list[dict]:
    """``props`` without the properties that describe the file (they are written again)."""
    return [p for p in props if p["name"] not in FILE_PROPS]


def add_effective_licence(comp: dict) -> None:
    """BSI's effective licence: the concluded one if given, else the declared expression."""
    props = comp.setdefault("properties", [])
    if any(p["name"] == EFFECTIVE for p in props):
        return
    for item in comp.get("licenses", []):
        props.append({"name": EFFECTIVE, "value": item["expression"]})


def url_filename(url: str) -> str | None:
    if not url.startswith(("https://", "http://")):
        return None
    try:
        name = PurePosixPath(urlsplit(url).path).name
    except ValueError:  # urlsplit refuses some addresses (a bad bracket, for one)
        return None
    return name or None


def spdx_purl(pkg: dict) -> str | None:
    for ref in pkg.get("externalRefs", []):
        if ref.get("referenceType") == "purl":
            return ref.get("referenceLocator")
    return None


def spdx_sha256(pkg: dict) -> str | None:
    for checksum in pkg.get("checksums", []):
        if checksum.get("algorithm") == "SHA256":
            return checksum.get("checksumValue")
    return None


def licence_choice(expression: str | None) -> list[dict]:
    if not expression or expression in (NOASSERTION, "NONE"):
        return []
    return [{"expression": expression, "acknowledgement": "declared"}]


def bom_ref(prefix: str, spdx_id: str) -> str:
    return f"{prefix}:{spdx_id.removeprefix('SPDXRef-')}"


def own_source(pkg: dict) -> str | None:
    """``obs/packages/x/x.spec`` for ``rpm component, from obs/packages/x/x.spec``."""
    info = pkg.get("sourceInfo", "")
    match = re.fullmatch(r"(\w+) component, from (\S+)", info)
    return match.group(2) if match else None


def component_from_spdx(pkg: dict, prefix: str) -> dict:
    source = own_source(pkg)
    purl = spdx_purl(pkg)
    purpose = pkg.get("primaryPackagePurpose")
    if purpose == "OPERATING-SYSTEM":
        kind = "operating-system"
    elif purpose == "APPLICATION" or source is not None:
        kind = "application"
    else:
        kind = "library"
    download = pkg.get("downloadLocation", NOASSERTION)
    filename = url_filename(download)
    if purl and purl.startswith("pkg:cargo/"):
        filename = f"{pkg['name']}-{pkg['versionInfo']}.crate"
    comp: dict = {
        "type": kind,
        "bom-ref": bom_ref(prefix, pkg["SPDXID"]),
        "name": pkg["name"],
    }
    if pkg.get("versionInfo") not in (None, "", NOASSERTION):
        comp["version"] = pkg["versionInfo"]
    if source is not None or kind == "operating-system" and prefix == "image":
        comp["supplier"] = dict(MANUFACTURER)
    licences = licence_choice(pkg.get("licenseDeclared"))
    if licences:
        comp["licenses"] = licences
    sha = spdx_sha256(pkg)
    if sha:
        comp["hashes"] = [{"alg": "SHA-256", "content": sha}]
    if purl:
        comp["purl"] = purl
    refs: list[dict] = []
    if filename:
        refs.append({"type": "distribution", "url": download})
    if source is not None:
        refs.append({"type": "vcs", "url": f"{REPO_URL}/tree/main/{PurePosixPath(source).parent}"})
    if refs:
        comp["externalReferences"] = refs
    props = bsi_properties(filename, default_executable=kind != "operating-system")
    concluded = pkg.get("licenseConcluded")
    if concluded not in (None, NOASSERTION, pkg.get("licenseDeclared")):
        props.append({"name": EFFECTIVE, "value": concluded})
    if pkg.get("sourceInfo"):
        props.append({"name": "vilna:source", "value": pkg["sourceInfo"]})
    if pkg.get("comment"):
        props.append({"name": "vilna:comment", "value": pkg["comment"]})
    comp["properties"] = props
    return comp


def model_component(model: Model) -> dict:
    comp: dict = {
        "type": "machine-learning-model",
        "bom-ref": f"model:{model.filename}",
        "name": model.name,
        "supplier": {"name": model.source},
        "scope": "required" if model.shipped_by else "optional",
        "hashes": [{"alg": "SHA-256", "content": model.sha256}],
        "externalReferences": [{"type": "distribution", "url": model.url}],
        "properties": bsi_properties(model.filename, default_executable=False),
    }
    licences = licence_choice(sbom.license_expression(model.licence))
    if licences:
        comp["licenses"] = licences
    comp["properties"] += [
        {"name": "vilna:model:size", "value": str(model.size)},
        {
            "name": "vilna:model:delivery",
            "value": "in the image, package " + ", ".join(model.shipped_by)
            if model.shipped_by
            else "downloaded by Gloxi after the person agrees",
        },
        {"name": "vilna:source", "value": model.where.rsplit(":", 1)[0]},
    ]
    return comp


# ---------------------------------------------------------------- the document


@dataclass
class Graph:
    components: dict[str, dict] = field(default_factory=dict)
    depends: dict[str, set[str]] = field(default_factory=dict)
    aggregate: dict[str, str] = field(default_factory=dict)

    def add(self, comp: dict, aggregate: str) -> str:
        ref = comp["bom-ref"]
        self.components[ref] = comp
        self.depends.setdefault(ref, set())
        self.aggregate[ref] = aggregate
        return ref

    def link(self, source: str, target: str) -> None:
        self.depends.setdefault(source, set()).add(target)


def add_spdx(graph: Graph, doc: dict, prefix: str, root_ref: str) -> dict[str, str]:
    """Put an SPDX document's packages into ``graph``; what it DESCRIBES hangs on ``root_ref``."""
    refs: dict[str, str] = {}
    for pkg in doc["packages"]:
        if pkg["SPDXID"] == sbom.ROOT_ID:
            refs[pkg["SPDXID"]] = root_ref
            continue
        comp = component_from_spdx(pkg, prefix)
        if own_source(pkg) is not None:
            aggregate = "complete"
        elif comp["type"] == "operating-system":
            aggregate = "incomplete"
        else:
            aggregate = "unknown"
        refs[pkg["SPDXID"]] = graph.add(comp, aggregate)
    for rel in doc["relationships"]:
        source, kind, target = (
            rel["spdxElementId"],
            rel["relationshipType"],
            rel["relatedSpdxElement"],
        )
        if source == "SPDXRef-DOCUMENT":
            if kind == "DESCRIBES" and refs.get(target) not in (None, root_ref):
                graph.link(root_ref, refs[target])
            continue
        if kind in {"CONTAINS", "DEPENDS_ON"} and source in refs and target in refs:
            graph.link(refs[source], refs[target])
    return refs


def own_by_source(graph: Graph) -> dict[str, str]:
    """Spec/pyproject path -> bom-ref of our own components."""
    found: dict[str, str] = {}
    for ref, comp in graph.components.items():
        for prop in comp.get("properties", []):
            if prop["name"] == "vilna:source":
                match = re.fullmatch(r"\w+ component, from (\S+)", prop["value"])
                if match:
                    found[match.group(1)] = ref
    return found


def apply_installed(
    graph: Graph,
    image_name: str,
    installed: dict[str, InstalledRpm],
    own_rpms: dict[str, str],
    source: str,
    problems: list[Problem],
) -> None:
    image_ref = next(
        (
            ref
            for ref, comp in graph.components.items()
            if comp["type"] == "operating-system" and comp["name"] == image_name
        ),
        None,
    )
    if image_ref is None:
        problems.append(Problem(source, f"--image-packages names {image_name!r}, not an image"))
        return
    by_name = {
        comp["name"]: ref
        for ref, comp in graph.components.items()
        if ref.startswith("image:Rpm-") and image_ref in _parents(graph, ref)
    }
    for name in sorted(set(by_name) - set(installed)):
        problems.append(
            Problem(source, f"{name} is named for {image_name} but not installed in it", True)
        )
    for name, rpm in sorted(installed.items()):
        if name in own_rpms:
            graph.link(image_ref, own_rpms[name])
            comp = graph.components[own_rpms[name]]
            comp.setdefault("properties", []).append(
                {"name": f"vilna:built:{image_name}", "value": rpm.version}
            )
            continue
        ref = by_name.get(name)
        if ref is None:
            ref = graph.add(
                {
                    "type": "library",
                    "bom-ref": f"image:Rpm-{sbom.sanitize(name)}",
                    "name": name,
                    "properties": [
                        {
                            "name": "vilna:source",
                            "value": f"pulled in by the solver for {image_name}",
                        }
                    ],
                },
                "unknown",
            )
            graph.link(image_ref, ref)
        comp = graph.components[ref]
        if comp.get("version") not in (None, rpm.version):
            problems.append(
                Problem(source, f"{name}: {comp['version']} in one image, {rpm.version} in another")
            )
            continue
        comp["version"] = rpm.version
        comp["purl"] = rpm.purl
        expression = sbom.license_expression(rpm.licence) if rpm.licence else None
        props = [p for p in file_props(comp.get("properties", [])) if p["name"] != EFFECTIVE]
        props = bsi_properties(rpm.filename, default_executable=True) + props
        if expression:
            comp["licenses"] = licence_choice(expression)
        elif rpm.licence:
            props.append({"name": "vilna:rpm:license", "value": rpm.licence})
        if rpm.disturl:
            props.append({"name": "vilna:rpm:disturl", "value": rpm.disturl})
        comp["properties"] = props
    graph.aggregate[image_ref] = "complete"


def _parents(graph: Graph, ref: str) -> set[str]:
    return {source for source, targets in graph.depends.items() if ref in targets}


def keep_reachable(graph: Graph, start: str) -> None:
    seen, todo = {start}, [start]
    while todo:
        for target in graph.depends.get(todo.pop(), ()):
            if target not in seen:
                seen.add(target)
                todo.append(target)
    for ref in list(graph.components):
        if ref not in seen:
            del graph.components[ref]
            graph.depends.pop(ref, None)
            graph.aggregate.pop(ref, None)
    for ref in graph.depends:
        graph.depends[ref] &= seen


@dataclass
class Artifact:
    name: str | None
    path: str
    sha256: str = ""
    sha512: str = ""

    @property
    def filename(self) -> str:
        return Path(self.path).name


def parse_artifact(value: str) -> Artifact:
    name, sep, path = value.partition("=")
    if not sep:
        return Artifact(None, value)
    if not name.strip() or not path:
        raise ValueError(f"--artifact {value!r}: use [NAME=]PATH")
    return Artifact(name.strip(), path)


def hash_file(artifact: Artifact) -> None:
    sha256, sha512 = hashlib.sha256(), hashlib.sha512()
    with open(artifact.path, "rb") as handle:
        while chunk := handle.read(CHUNK):
            sha256.update(chunk)
            sha512.update(chunk)
    artifact.sha256, artifact.sha512 = sha256.hexdigest(), sha512.hexdigest()


def component_filename(comp: dict) -> str | None:
    for prop in comp.get("properties", []):
        if prop["name"] == f"{BSI}filename":
            return prop["value"]
    return None


def attach(root: dict, graph: Graph, artifact: Artifact, problems: list[Problem]) -> None:
    candidates = [root, *graph.components.values()]
    if artifact.name is not None:
        found = [c for c in candidates if c["name"] == artifact.name]
    else:
        found = [c for c in candidates if component_filename(c) == artifact.filename]
    label = f"--artifact {artifact.path}"
    if len(found) != 1:
        what = f"name {artifact.name!r}" if artifact.name else f"file name {artifact.filename!r}"
        problems.append(Problem(label, f"{len(found)} components have the {what}; need one"))
        return
    comp = found[0]
    hashes = {h["alg"]: h["content"] for h in comp.get("hashes", [])}
    if hashes.get("SHA-256", artifact.sha256) != artifact.sha256:
        problems.append(
            Problem(label, f"SHA-256 {artifact.sha256} is not the known {hashes['SHA-256']}")
        )
        return
    hashes["SHA-256"], hashes["SHA-512"] = artifact.sha256, artifact.sha512
    comp["hashes"] = [{"alg": alg, "content": hashes[alg]} for alg in sorted(hashes)]
    props = file_props(comp.get("properties", []))
    executable = comp["type"] not in {"machine-learning-model", "data"}
    comp["properties"] = bsi_properties(artifact.filename, executable) + props
    for ref in comp.get("externalReferences", []):
        if ref["type"] == "distribution":
            ref["hashes"] = [{"alg": "SHA-512", "content": artifact.sha512}]


ROOTS = {
    "all": ("Vilna OS", "operating-system"),
    "code": ("Vilna OS", "operating-system"),
    "image": ("Vilna OS images", "operating-system"),
    "models": ("Gloxi models", "application"),
    "gloxi": ("Gloxi", "application"),
}


def root_component(part: str, version: str) -> dict:
    name, kind = ROOTS[part]
    return {
        "type": kind,
        "bom-ref": "root",
        "name": name,
        "version": version,
        "supplier": dict(MANUFACTURER),
        "externalReferences": [{"type": "vcs", "url": REPO_URL}, {"type": "website", "url": SITE}],
    }


def serial(bom: dict) -> str:
    body = json.loads(json.dumps(bom))
    body["metadata"].pop("timestamp", None)
    body.pop("serialNumber", None)
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, f'{SITE}/sbom/{digest}')}"


def build(
    root: Path,
    files: Iterable[str],
    part: str,
    version: str,
    created: str,
    installed: dict[str, tuple[str, dict[str, InstalledRpm]]] | None = None,
    artifacts: Sequence[Artifact] = (),
) -> tuple[dict, list[Problem]]:
    """The CycloneDX document of ``part``; ``installed``: image -> (file, its RPMs)."""
    problems: list[Problem] = []
    tracked = sorted(set(files))
    graph = Graph()
    root_comp = root_component(part, version)
    graph.add(root_comp, "complete")
    if part in {"all", "code", "gloxi"}:
        code, code_problems = sbom.build(root, tracked, version, created)
        problems += code_problems
        add_spdx(graph, code, "code", "root")
    own = own_by_source(graph)
    if part in {"all", "image"}:
        versions = {
            name: rpm.version
            for _, rpms in (installed or {}).values()
            for name, rpm in rpms.items()
        }
        image, image_problems = sbom_image.build(root, tracked, version, created, versions)
        problems += image_problems
        add_spdx(graph, image, "image", "root")
    if part in {"all", "models", "gloxi"}:
        for model in collect_models(root, tracked, problems):
            ref = graph.add(model_component(model), "complete")
            owners = [own[s] for s in model.shipped_by if s in own]
            for owner in owners:
                graph.link(owner, ref)
            if part in {"models", "gloxi"} or not owners:
                graph.link("root", ref)
    if part == "gloxi":
        gloxi = own.get(GLOXI_PROJECT)
        if gloxi is None:
            problems.append(Problem(GLOXI_PROJECT, "the gloxi project is not in the SBOM"))
        else:
            graph.depends["root"] = {
                r for r in graph.depends["root"] if r == gloxi or r.startswith("model:")
            }
            graph.components[gloxi]["scope"] = "required"
    if installed:
        if not own:  # the image part alone: our packages still come from our specs
            code, _ = sbom.build(root, tracked, version, created)
            scratch = Graph()
            add_spdx(scratch, code, "code", "root")
            for path, ref in own_by_source(scratch).items():
                if path.endswith(".spec"):
                    own[path] = ref
                    graph.components.setdefault(ref, scratch.components[ref])
                    graph.depends.setdefault(ref, set())
                    graph.aggregate.setdefault(ref, "complete")
        own_rpms = {
            graph.components[ref]["name"]: ref
            for path, ref in own.items()
            if path.endswith(".spec") and ref in graph.components
        }
        for image_name, (source, rpms) in sorted(installed.items()):
            apply_installed(graph, image_name, rpms, own_rpms, source, problems)
    keep_reachable(graph, "root")
    root_comp = graph.components.pop("root")
    for artifact in artifacts:
        attach(root_comp, graph, artifact, problems)

    for comp in [root_comp, *graph.components.values()]:
        add_effective_licence(comp)
    order = sorted(graph.components)
    groups: dict[str, list[str]] = {}
    for ref in ["root", *order]:
        groups.setdefault(graph.aggregate[ref], []).append(ref)
    bom: dict = {
        "$schema": SCHEMA,
        "bomFormat": "CycloneDX",
        "specVersion": SPEC_VERSION,
        "serialNumber": "",
        "version": 1,
        "metadata": {
            "timestamp": created,
            "lifecycles": [{"phase": "build"}],
            "tools": {
                "components": [
                    {
                        "type": "application",
                        "name": TOOL_NAME,
                        "supplier": dict(MANUFACTURER),
                        "externalReferences": [
                            {"type": "vcs", "url": f"{REPO_URL}/blob/main/tools/sbom_cdx.py"}
                        ],
                    }
                ]
            },
            "manufacturer": dict(MANUFACTURER),
            "component": root_comp,
            "properties": [
                {"name": "vilna:part", "value": part},
                {
                    "name": "vilna:standards",
                    "value": "CRA Annex I part II(1); BSI TR-03183-2 2.1.0 (fields that are "
                    "missing are reported by tools/sbom_cdx.py --check)",
                },
            ],
        },
        "components": [graph.components[ref] for ref in order],
        "dependencies": [
            {"ref": ref, "dependsOn": sorted(graph.depends.get(ref, ()))}
            for ref in ["root", *order]
        ],
        "compositions": [
            {"aggregate": aggregate, "dependencies": refs}
            for aggregate, refs in sorted(groups.items())
        ],
    }
    bom["serialNumber"] = serial(bom)
    return bom, problems


# ---------------------------------------------------------------- the check


def check_hashes(hashes: object, label: str) -> list[Problem]:
    if not isinstance(hashes, list):
        return [Problem(label, "hashes must be a list")]
    problems: list[Problem] = []
    for item in hashes:
        alg = item.get("alg") if isinstance(item, dict) else None
        content = item.get("content") if isinstance(item, dict) else None
        size = HASH_ALGS.get(alg) if isinstance(alg, str) else None
        if (
            size is None
            or not isinstance(content, str)
            or not re.fullmatch(rf"[0-9a-f]{{{size}}}", content)
        ):
            problems.append(Problem(label, f"bad hash {item!r}"))
    return problems


def check_component(comp: object, where: str) -> list[Problem]:
    if not isinstance(comp, dict):
        return [Problem(where, "a component must be an object")]
    label = f"{where} ({comp.get('bom-ref', '?')})"
    problems: list[Problem] = []
    if comp.get("type") not in COMPONENT_TYPES:
        problems.append(Problem(label, f"type {comp.get('type')!r} is not used by this tool"))
    for key in ("bom-ref", "name"):
        if not isinstance(comp.get(key), str) or not comp[key].strip():
            problems.append(Problem(label, f"{key} is missing or empty"))
    if "version" in comp and (not isinstance(comp["version"], str) or not comp["version"]):
        problems.append(Problem(label, "version is empty"))
    if "hashes" in comp:
        problems += check_hashes(comp["hashes"], label)
    for ref in comp.get("externalReferences", []):
        if not isinstance(ref, dict) or not str(ref.get("url", "")).startswith("https://"):
            problems.append(Problem(label, f"external reference must be https: {ref!r}"))
        elif "hashes" in ref:
            problems += check_hashes(ref["hashes"], label)
    licences = comp.get("licenses", [])
    if not isinstance(licences, list) or len(licences) > 1:
        problems.append(Problem(label, "licenses must hold one expression"))
    else:
        for item in licences:
            expression = item.get("expression") if isinstance(item, dict) else None
            if not isinstance(expression, str) or sbom.license_expression(expression) is None:
                problems.append(Problem(label, f"not an SPDX expression: {item!r}"))
    names = [p.get("name") for p in comp.get("properties", []) if isinstance(p, dict)]
    for name in sorted(FILE_PROPS | {EFFECTIVE}):
        if names.count(name) > 1:
            problems.append(Problem(label, f"{name} more than once (BSI: at most once)"))
    for prop in comp.get("properties", []):
        if not (
            isinstance(prop, dict)
            and isinstance(prop.get("name"), str)
            and isinstance(prop.get("value"), str)
        ):
            problems.append(Problem(label, f"bad property {prop!r}"))
    return problems


def bsi_gaps(components: list[dict]) -> list[Problem]:
    """Count the fields BSI TR-03183-2 2.1.0 asks for (tables 2-3) that are missing."""
    gaps = {
        "SHA-512 of the delivered file": 0,
        "file name": 0,
        "licence": 0,
        "creator (supplier)": 0,
        "version": 0,
        "archive/structured flag (unknown file type)": 0,
    }
    for comp in components:
        props = {p["name"] for p in comp.get("properties", [])}
        if not any(h.get("alg") == "SHA-512" for h in comp.get("hashes", [])):
            gaps["SHA-512 of the delivered file"] += 1
        if f"{BSI}filename" not in props:
            gaps["file name"] += 1
        if not comp.get("licenses"):
            gaps["licence"] += 1
        if not comp.get("supplier"):
            gaps["creator (supplier)"] += 1
        if not comp.get("version"):
            gaps["version"] += 1
        if not {f"{BSI}archive", f"{BSI}structured"} <= props:
            gaps["archive/structured flag (unknown file type)"] += 1
    total = len(components)
    return [
        Problem("BSI TR-03183-2", f"{count} of {total} components have no {what}", True)
        for what, count in gaps.items()
        if count
    ]


def check_bom(bom: object) -> list[Problem]:
    where = "document"
    if not isinstance(bom, dict):
        return [Problem(where, "the document must be an object")]
    problems: list[Problem] = []
    if bom.get("bomFormat") != "CycloneDX" or bom.get("specVersion") != SPEC_VERSION:
        problems.append(Problem(where, f"not CycloneDX {SPEC_VERSION}"))
    if not SERIAL_RE.fullmatch(str(bom.get("serialNumber", ""))):
        problems.append(Problem(where, "serialNumber must be urn:uuid:<uuid>"))
    meta = bom.get("metadata")
    if not isinstance(meta, dict) or not sbom.CREATED_RE.fullmatch(str(meta.get("timestamp"))):
        problems.append(Problem(where, "metadata.timestamp must be UTC like 2026-12-01T09:00:00Z"))
        return problems
    if not (meta.get("manufacturer") or {}).get("url"):
        problems.append(Problem(where, "metadata.manufacturer.url (the SBOM's creator) is missing"))
    root = meta.get("component")
    problems += check_component(root, "metadata.component")
    components = bom.get("components")
    if not isinstance(components, list):
        return [*problems, Problem(where, "components must be a list")]
    refs: set[str] = {root.get("bom-ref")} if isinstance(root, dict) else set()
    purls: set[str] = set()
    for number, comp in enumerate(components):
        problems += check_component(comp, f"components[{number}]")
        if not isinstance(comp, dict):
            continue
        ref = comp.get("bom-ref")
        if ref in refs:
            problems.append(Problem(f"components[{number}]", f"bom-ref {ref!r} twice"))
        refs.add(ref)
        if "purl" in comp:
            if comp["purl"] in purls:
                problems.append(Problem(f"components[{number}]", f"purl {comp['purl']} twice"))
            purls.add(comp["purl"])
    listed: set[str] = set()
    reached: set[str] = set()
    for entry in bom.get("dependencies", []):
        ref = entry.get("ref") if isinstance(entry, dict) else None
        if ref not in refs:
            problems.append(Problem("dependencies", f"{ref!r} is not a component"))
            continue
        if ref in listed:
            problems.append(Problem("dependencies", f"{ref!r} listed twice"))
        listed.add(ref)
        for target in entry.get("dependsOn", []):
            if target not in refs:
                problems.append(Problem("dependencies", f"{ref} depends on unknown {target!r}"))
            reached.add(target)
    for ref in sorted(refs - listed, key=str):
        problems.append(Problem("dependencies", f"{ref!r} has no entry (completeness unknown)"))
    root_ref = root.get("bom-ref") if isinstance(root, dict) else None
    for ref in sorted(refs - reached - {root_ref}, key=str):
        problems.append(Problem("dependencies", f"{ref!r} is reached from nothing"))
    composed: set[str] = set()
    for entry in bom.get("compositions", []):
        if not isinstance(entry, dict) or entry.get("aggregate") not in AGGREGATES:
            problems.append(Problem("compositions", f"bad entry {entry!r}"))
            continue
        for ref in entry.get("dependencies", []):
            if ref not in refs or ref in composed:
                problems.append(Problem("compositions", f"{ref!r} unknown or listed twice"))
            composed.add(ref)
    for ref in sorted(refs - composed, key=str):
        problems.append(Problem("compositions", f"{ref!r} has no completeness"))
    problems += bsi_gaps([c for c in components if isinstance(c, dict)])
    return problems


# ---------------------------------------------------------------- the command


def render(bom: dict) -> str:
    return json.dumps(bom, indent=2) + "\n"


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sbom_cdx.py",
        description="Build the CycloneDX 1.6 JSON SBOM of a Vilna OS release.",
    )
    p.add_argument(
        "--part", choices=PARTS, help="what the release carries (default: all; --check: every part)"
    )
    p.add_argument("--version", default=DEFAULT_VERSION, help="version of the release")
    p.add_argument("--out", metavar="FILE", help="write the document here, not to stdout")
    p.add_argument("--created", metavar="TIME", help="created time, like 2026-12-01T09:00:00Z")
    p.add_argument(
        "--image-packages",
        metavar="IMAGE=FILE",
        action="append",
        default=[],
        help="KIWI's list of installed RPMs of a built image (repeatable)",
    )
    p.add_argument(
        "--artifact",
        metavar="[NAME=]PATH",
        action="append",
        default=[],
        help="a delivered file: its SHA-256 and SHA-512 go to that component (repeatable)",
    )
    p.add_argument(
        "--check", action="store_true", help="build every part (or --part) and check it (CI)"
    )
    p.add_argument(
        "--root", metavar="DIR", default=str(ROOT), help="the repository (default: this one)"
    )
    return p


def read_installed(
    values: Sequence[str],
) -> tuple[dict[str, tuple[str, dict[str, InstalledRpm]]], list[Problem]]:
    problems: list[Problem] = []
    installed: dict[str, tuple[str, dict[str, InstalledRpm]]] = {}
    for value in values:
        image, sep, path = value.partition("=")
        if not sep or not image or not path:
            raise ValueError(f"--image-packages {value!r}: use IMAGE=FILE")
        if image in installed:
            raise ValueError(f"--image-packages: {image} given twice")
        try:
            text = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as err:
            raise ValueError(f"--image-packages {path}: cannot read: {err}") from err
        installed[image] = (path, parse_kiwi_packages(path, text, problems))
    return installed, problems


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as stop:
        return 0 if stop.code == 0 else 2
    if not VERSION_RE.match(args.version):
        print(
            f"--version {args.version!r}: use letters, digits and . + ~ _ - only", file=sys.stderr
        )
        return 2
    try:
        created = sbom.created_time(args.created, dict(os.environ), datetime.now(UTC))
        installed, problems = read_installed(args.image_packages)
        artifacts = [parse_artifact(a) for a in args.artifact]
        for artifact in artifacts:
            try:
                hash_file(artifact)
            except OSError as err:
                raise ValueError(f"--artifact {artifact.path}: cannot read: {err}") from err
    except ValueError as err:
        print(err, file=sys.stderr)
        return 2
    root = Path(args.root)
    try:
        files = sbom.tracked_files(root)
    except (OSError, subprocess.CalledProcessError) as err:
        print(f"cannot list files with git ls-files in {root}: {err}", file=sys.stderr)
        return 2
    if args.part is not None:
        parts = [args.part]
    else:
        parts = list(PARTS) if args.check else ["all"]
    result: dict | None = None
    errors = 0
    for part in parts:
        bom, built = build(root, files, part, args.version, created, installed, artifacts)
        found = problems + built + check_bom(bom)
        for problem in found:
            print(f"[{part}] {problem}", file=sys.stderr)
        part_errors = sum(not p.warning for p in found)
        errors += part_errors
        if not part_errors:
            print(
                f"[{part}] SBOM ok: {len(bom['components'])} components, "
                f"{sum(1 for p in found if p.warning)} warnings",
                file=sys.stderr,
            )
        result = bom
    if errors or result is None:
        print(f"SBOM not written: {errors} errors", file=sys.stderr)
        return 1
    if args.out:
        try:
            Path(args.out).write_text(render(result), encoding="utf-8", newline="\n")
        except OSError as err:
            print(f"cannot write {args.out}: {err}", file=sys.stderr)
            return 2
    elif not args.check:
        sys.stdout.write(render(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
