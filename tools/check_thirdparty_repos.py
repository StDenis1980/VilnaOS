#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check third-party package repositories, closed drivers and Flatpak extra-data.

A static check with the standard library only. It reads:

* ``image/packages.yaml`` — package names, and an optional
  ``allowed_closed_drivers`` list;
* ``obs/images/*/*.kiwi`` — ``<repository>`` and ``<package>`` entries
  (package names also come from ``check_kiwi.parse_image``);
* ``obs/packages/patterns-vilna/patterns-vilna.spec`` — ``Requires`` and
  ``Recommends`` of the image pattern (``check_kiwi.parse_spec``);
* ``obs/packages/**/*.repo`` — zypp repository files (https, ``gpgcheck=1``,
  ``gpgkey`` / ``signed-by``, and the key or its fingerprint in the repo);
* ``thirdparty/**/*.yml`` (and ``.yaml`` / ``.json`` manifests) — every
  ``extra-data`` source must have a sha256 and a size
  (``check_flatpak_defaults.parse_yaml_manifest`` / ``parse_json_manifest``);
* ``tools/cursor_apps.py``, ``tools/devin_desktop.py``,
  ``tools/claude_desktop.py`` — vendor apt repository URL, key URL and
  pinned fingerprint.

For every third-party (network) repository the checker verifies:

* the address is ``https://``, with no user name or password
  (``check_flatpak_defaults.check_https``);
* a signature check is set (``gpgcheck=1`` or ``signed-by`` / ``gpgkey`` on a
  zypp file; ``gpgkey`` / ``signed-by`` on a KIWI ``<repository>``; a
  ``KEY_FINGERPRINT`` or ``APT_KEY_FINGERPRINT`` in a pin script);
* the signing key or its fingerprint is in the repository (a key file next to
  a ``.repo``, a fingerprint constant, or a 40-hex fingerprint in a nearby
  spec or comment).

``obsrepositories:/``, ``obs://`` and other non-network KIWI sources are the
build project's own repositories; they are not treated as third-party.

Packages whose names match the closed-driver patterns (``libfprint-2-tod*``
and other proprietary driver names listed in ``CLOSED_DRIVER_PATTERNS``) are
an error unless they appear on the documented allow-list: the
``allowed_closed_drivers`` key of ``image/packages.yaml``, or a heading
«Closed drivers» / «Закриті драйвери» in ``image/docs/composition.md``. There
is no such list in the tree today, so any match is an error.

Known old findings go in ``LEGACY`` (path, rule) and are printed as warnings.
New findings are errors. Errors make the exit code 1. Only ``git ls-files`` is
run. Nothing else is executed, nothing is read from the network and nothing
is written.

Run: python3 tools/check_thirdparty_repos.py [FILE ...]
Without arguments every tracked file in the paths above is checked; with
arguments, those files (any path).
Exit code: 0 all good (warnings allowed), 1 problems found, 2 wrong call.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlparse

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_flatpak_defaults as cf  # noqa: E402
import check_kiwi as ck  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

PACKAGES_YAML = "image/packages.yaml"
COMPOSITION = "image/docs/composition.md"
IMAGES = "obs/images"
PATTERNS_SPEC = "obs/packages/patterns-vilna/patterns-vilna.spec"
THIRDPARTY = "thirdparty"
PIN_FILES = (
    "tools/cursor_apps.py",
    "tools/devin_desktop.py",
    "tools/claude_desktop.py",
)
MAX_FILE_BYTES = cf.MAX_FILE_BYTES

# Package name patterns for closed (proprietary) hardware drivers. The open
# libfprint / fprintd packages and nvidia-open-* modules do not match.
CLOSED_DRIVER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"libfprint-2-tod.*"),
    re.compile(r"libfprint-tod.*"),
    re.compile(r"nvidia-(?:video|gl-G|compute|drivers?|gfxG|settings|uvm|frontend).+"),
    re.compile(r"x11-video-nvidia.*"),
    re.compile(r"broadcom-wl.*"),
    re.compile(r"intel-ipu6-proprietary.*"),
    re.compile(r"ipu6-camera-bins.*"),
)

# (path from the repo root, rule) of findings that already exist on main.
# They are warnings so that the check can run in CI; fix the file, then delete
# the entry. Empty until a run on main finds a genuine legacy issue.
LEGACY: frozenset[tuple[str, str]] = frozenset()

RPM_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9+._-]*")
YAML_NAME = re.compile(r"\bname:\s*[" + r"\"']?(" + RPM_NAME.pattern + r")")
YAML_ALLOW_HEADER = re.compile(r"^allowed_closed_drivers:\s*(.*)$")
YAML_LIST_ITEM = re.compile(r"^-\s+[" + r"\"']?(" + RPM_NAME.pattern + r")[" + r"\"']?\s*$")
YAML_INLINE_LIST = re.compile(r"\[(.*)\]")
ALLOW_HEADING = re.compile(
    r"^#{1,4}\s+.*(closed drivers|закриті драйвери|allowed closed).*$",
    re.IGNORECASE,
)
HEADING = re.compile(r"^#{1,4}\s+")
PIN_ASSIGN = re.compile(
    r"^(?:(?:[A-Za-z_][\w]*)\.)?(?P<name>"
    r"REPO|APT_REPO|KEY_URL|APT_KEY_URL|KEY_FINGERPRINT|APT_KEY_FINGERPRINT)"
    r"\s*=\s*(?P<quote>['\"])(?P<value>.*?)(?P=quote)",
    re.MULTILINE,
)
REPO_CONSTANTS = frozenset({"REPO", "APT_REPO"})
KEY_URL_CONSTANTS = frozenset({"KEY_URL", "APT_KEY_URL"})
FINGERPRINT_CONSTANTS = frozenset({"KEY_FINGERPRINT", "APT_KEY_FINGERPRINT"})
SPACED_FINGERPRINT = re.compile(r"\b(?:[0-9A-Fa-f]{4}\s+){9}[0-9A-Fa-f]{4}\b")
ZYPP_KEY = re.compile(r"[A-Za-z0-9_-]+")
INTERNAL_KIWI = ("obsrepositories:", "obs://", "dir://", "iso://")
NETWORK_SCHEMES = frozenset({"http", "https", "ftp", "ftps"})
GPGCHECK_TRUE = frozenset({"1", "true", "yes", "on"})
GPGCHECK_FALSE = frozenset({"0", "false", "no", "off"})
KEY_SUFFIXES = (".asc", ".gpg", ".pub", ".key")
MANIFEST_NAME = cf.MANIFEST_NAME


@dataclass(frozen=True)
class Problem:
    path: str
    message: str
    warning: bool = False
    rule: str = ""

    def __str__(self) -> str:
        kind = "warning: " if self.warning else ""
        return f"{self.path}: {kind}{self.message}"


@dataclass
class KeyIndex:
    """Key files, fingerprints and install paths found in the tree being checked."""

    files: list[str] = field(default_factory=list)
    fingerprints: set[str] = field(default_factory=set)
    by_name: dict[str, str] = field(default_factory=dict)
    install_to: dict[str, str] = field(default_factory=dict)
    by_dir: dict[str, set[str]] = field(default_factory=dict)


def adopt(problems: Iterable[cf.Problem]) -> list[Problem]:
    """Copy problems from check_flatpak_defaults into this checker's type."""
    return [Problem(p.path, p.message, warning=p.warning, rule=p.rule) for p in problems]


def adopt_kiwi(problems: Iterable[ck.Problem]) -> list[Problem]:
    return [Problem(p.path, p.message, warning=p.warning, rule="kiwi") for p in problems]


def downgrade(problem: Problem) -> Problem:
    if problem.warning or (problem.path, problem.rule) not in LEGACY:
        return problem
    return Problem(problem.path, problem.message, warning=True, rule=problem.rule)


def stale_legacy(found: Iterable[Problem]) -> list[Problem]:
    seen = {(p.path, p.rule) for p in found if p.rule}
    return [
        Problem(
            path,
            f"LEGACY entry ({path}, {rule}) matches nothing; delete it",
            warning=True,
            rule="legacy-stale",
        )
        for path, rule in sorted(LEGACY)
        if (path, rule) not in seen
    ]


def is_closed_driver(name: str) -> bool:
    return any(pattern.fullmatch(name) for pattern in CLOSED_DRIVER_PATTERNS)


def normalise_fingerprint(value: str) -> str:
    return re.sub(r"\s+", "", value).lower()


def fingerprints_in(text: str) -> set[str]:
    """40-hex fingerprints, skipping git SHAs that sit in a URL or path."""
    found: set[str] = set()
    for match in (*cf.FINGERPRINT.finditer(text), *SPACED_FINGERPRINT.finditer(text)):
        start, end = match.span()
        before = text[start - 1] if start else ""
        after = text[end] if end < len(text) else ""
        if before in "/\\." or after in "/\\.":
            continue
        digest = normalise_fingerprint(match.group(0))
        if len(digest) == 40:
            found.add(digest)
    return found


def is_network_url(value: str) -> bool:
    try:
        scheme = urlparse(value).scheme.lower()
    except ValueError:
        return False
    return scheme in NETWORK_SCHEMES


def is_internal_kiwi_source(value: str) -> bool:
    stripped = value.strip()
    if not stripped or stripped.startswith(INTERNAL_KIWI):
        return True
    # A bare path or file:// inside the build is the project's own content.
    return not is_network_url(stripped)


# ------------------------------------------------------------------ reading


def read_text(root: Path, rel: str) -> tuple[str | None, list[Problem]]:
    """The file as text, or problems. Symlinks, huge, binary or non-UTF-8 files are refused."""
    full = root / rel
    try:
        info = os.lstat(full)
    except OSError as err:
        return None, [Problem(rel, f"cannot read the file: {err.strerror or err}", rule="read")]
    if not stat.S_ISREG(info.st_mode):
        return None, [Problem(rel, "not a regular file (a symbolic link or a folder)", rule="read")]
    if info.st_size > MAX_FILE_BYTES:
        return None, [
            Problem(
                rel,
                f"the file is {info.st_size} bytes; the limit is {MAX_FILE_BYTES}",
                rule="read",
            )
        ]
    try:
        data = full.read_bytes()
    except OSError as err:
        return None, [Problem(rel, f"cannot read the file: {err.strerror or err}", rule="read")]
    if b"\0" in data[:8192]:
        return None, [Problem(rel, "the file is not valid UTF-8 text", rule="read")]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, [Problem(rel, "the file is not valid UTF-8", rule="read")]
    if text.startswith("\ufeff"):
        return text[1:], [
            Problem(
                rel,
                "the file starts with a byte order mark (BOM)",
                warning=True,
                rule="read",
            )
        ]
    return text, []


# ---------------------------------------------------------------- allow-list


def parse_yaml_allowlist(text: str) -> set[str]:
    """Package names listed under ``allowed_closed_drivers`` in packages.yaml."""
    names: set[str] = set()
    lines = text.splitlines()
    for index, raw in enumerate(lines):
        match = YAML_ALLOW_HEADER.match(raw.strip()) if raw[:1] not in " \t" else None
        if not match:
            continue
        rest = match.group(1).strip()
        if rest.startswith("["):
            inner = YAML_INLINE_LIST.match(rest)
            if inner:
                for item in inner.group(1).split(","):
                    token = item.strip().strip("'\"")
                    if RPM_NAME.fullmatch(token):
                        names.add(token)
            continue
        for later in lines[index + 1 :]:
            if later and later[:1] not in " \t" and not later.startswith("-"):
                break
            item = YAML_LIST_ITEM.match(later.strip())
            if item:
                names.add(item.group(1))
    return names


def parse_markdown_allowlist(text: str) -> set[str]:
    """Package names listed under a 'Closed drivers' heading in composition.md."""
    names: set[str] = set()
    in_section = False
    for raw in text.splitlines():
        if ALLOW_HEADING.match(raw):
            in_section = True
            continue
        if in_section and HEADING.match(raw):
            break
        if not in_section:
            continue
        stripped = raw.strip().lstrip("-*").strip()
        if stripped.startswith(("`", "'", '"')):
            stripped = stripped[1:]
        token = RPM_NAME.match(stripped)
        if token and is_closed_driver(token.group(0)):
            names.add(token.group(0))
    return names


def load_allowlist(root: Path, paths: Sequence[str]) -> tuple[set[str], list[Problem]]:
    allowed: set[str] = set()
    problems: list[Problem] = []
    for rel in paths:
        if Path(rel).name == "packages.yaml" or rel == PACKAGES_YAML:
            text, found = read_text(root, rel)
            problems += [p for p in found if p.message.endswith("BOM)")]
            if text is None:
                # A read error is reported when the file is checked for packages.
                continue
            allowed |= parse_yaml_allowlist(text)
        if rel == COMPOSITION or rel.endswith("/docs/composition.md"):
            text, found = read_text(root, rel)
            problems += [p for p in found if p.message.endswith("BOM)")]
            if text is not None:
                allowed |= parse_markdown_allowlist(text)
    return allowed, problems


def closed_driver_problem(path: str, name: str, allowed: set[str]) -> Problem | None:
    if not is_closed_driver(name) or name in allowed:
        return None
    return Problem(
        path,
        f"package {name} is a closed driver; it is not on the documented allow-list",
        rule="closed-driver",
    )


# -------------------------------------------------------------- key index


SOURCE_TAG = re.compile(r"^Source(\d+):\s+(\S+)", re.IGNORECASE)
INSTALL_SOURCE = re.compile(r"%\{SOURCE(\d+)\}")


def _install_paths_from_spec(text: str) -> dict[str, str]:
    """Absolute install path -> source basename, from ``SourceN`` and ``install`` lines."""
    sources: dict[str, str] = {}
    found: dict[str, str] = {}
    for raw in text.splitlines():
        tag = SOURCE_TAG.match(raw.strip())
        if tag:
            sources[tag.group(1)] = Path(tag.group(2)).name
            continue
        if "install " not in raw or "%{buildroot}" not in raw:
            continue
        src = INSTALL_SOURCE.search(raw)
        source = sources.get(src.group(1), "") if src else ""
        if not source:
            for word in raw.split():
                if word.endswith(KEY_SUFFIXES) and "buildroot" not in word:
                    source = Path(word.split("}")[-1]).name
        destination = raw.split("%{buildroot}", 1)[-1].strip()
        destination = destination.replace("%{_prefix}", "/usr")
        destination = destination.replace("%{_sysconfdir}", "/etc")
        destination = destination.split()[-1] if destination.split() else destination
        if destination and not destination.startswith("/"):
            destination = "/" + destination
        if destination.endswith(KEY_SUFFIXES) or source.endswith(KEY_SUFFIXES):
            found[destination] = source
    return found


def build_key_index(root: Path, paths: Sequence[str]) -> KeyIndex:
    index = KeyIndex(files=list(paths))
    for rel in paths:
        suffix = Path(rel).suffix.lower()
        name = Path(rel).name
        if suffix in KEY_SUFFIXES or name.endswith(KEY_SUFFIXES):
            index.by_name.setdefault(name, rel)
            # Also index a gpg-pubkey-<id>.asc style alias from the file stem.
            index.by_name.setdefault(name.lower(), rel)
        text, problems = read_text(root, rel)
        unreadable = any(p.rule == "read" and not p.message.endswith("BOM)") for p in problems)
        if text is None or unreadable:
            continue
        found = fingerprints_in(text)
        index.fingerprints |= found
        index.by_dir.setdefault(str(PurePosixPath(rel).parent), set()).update(found)
        if rel.endswith(".spec"):
            for destination, source in _install_paths_from_spec(text).items():
                index.install_to[destination] = source or rel
                if source:
                    index.by_name.setdefault(source, index.by_name.get(source, rel))
    return index


def key_in_repo(value: str, path: str, index: KeyIndex) -> bool:
    """True when gpgkey=/signed-by= points at a key file or fingerprint in the tree."""
    raw = value.strip()
    if not raw:
        return False
    # Several keys can be listed, separated by whitespace or commas.
    for part in re.split(r"[\s,]+", raw):
        if not part:
            continue
        if key_part_in_repo(part, path, index):
            return True
    return False


def key_part_in_repo(part: str, path: str, index: KeyIndex) -> bool:
    if part.startswith("file://") or (part.startswith("/") and "://" not in part):
        dest = unquote(urlparse(part).path or "") if part.startswith("file://") else part
        if dest in index.install_to:
            source = index.install_to[dest]
            if source in index.by_name or any(
                PurePosixPath(item).name == source for item in index.files
            ):
                return True
        name = Path(dest).name
        if name in index.by_name or name.lower() in index.by_name:
            return True
        # gpg-pubkey-<id>.asc: accept a key sitting next to the .repo file.
        parent = str(PurePosixPath(path).parent)
        if any(str(PurePosixPath(rel).parent) == parent for rel in index.by_name.values()):
            return True
        ident = re.search(r"([0-9A-Fa-f]{8})", name)
        return bool(ident and any(fp.endswith(ident.group(1).lower()) for fp in index.fingerprints))
    if is_network_url(part):
        # The key is fetched at install time: a copy in the repo, or a
        # fingerprint in the same folder (pin scripts, comments, specs).
        name = Path(urlparse(part).path).name
        if name in index.by_name or name.lower() in index.by_name:
            return True
        parent = str(PurePosixPath(path).parent)
        return bool(index.by_dir.get(parent))
    if Path(part).name in index.by_name:
        return True
    digest = normalise_fingerprint(part)
    return bool(len(digest) == 40 and digest in index.fingerprints)


# ------------------------------------------------------------- zypp .repo


def parse_zypp_repo(path: str, text: str) -> tuple[dict[str, dict[str, str]], list[Problem]]:
    """Groups of key=value pairs; keys may contain underscores (``repo_gpgcheck``)."""
    groups: dict[str, dict[str, str]] = {}
    problems: list[Problem] = []
    current: dict[str, str] | None = None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("["):
            if not line.endswith("]") or len(line) < 3:
                problems.append(
                    Problem(
                        path,
                        f"line {number}: invalid group header {cf.q(line)}",
                        rule="repo-format",
                    )
                )
                current = None
                continue
            name = line[1:-1]
            if name in groups:
                problems.append(
                    Problem(path, f"line {number}: group [{name}] repeated", rule="repo-format")
                )
                current = None
                continue
            current = groups.setdefault(name, {})
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not ZYPP_KEY.fullmatch(key):
            problems.append(
                Problem(
                    path,
                    f"line {number}: not a Key=Value line: {line[:40]!r}",
                    rule="repo-format",
                )
            )
        elif current is None:
            problems.append(
                Problem(path, f"line {number}: key before the first group", rule="repo-format")
            )
        elif key in current:
            problems.append(
                Problem(path, f"line {number}: duplicate key {key}", rule="repo-format")
            )
        else:
            current[key] = value
            current[key.lower()] = value  # look-ups are case-insensitive
    return groups, problems


def check_zypp_repo(path: str, text: str, index: KeyIndex) -> list[Problem]:
    groups, problems = parse_zypp_repo(path, text)
    if not groups and not problems:
        problems.append(Problem(path, "the file has no repository group", rule="repo-format"))
        return problems
    for name, keys in groups.items():
        where = f"repository [{name}]"
        url = keys.get("baseurl") or keys.get("metalink") or keys.get("mirrorlist")
        url_key = (
            "baseurl"
            if keys.get("baseurl")
            else "metalink"
            if keys.get("metalink")
            else "mirrorlist"
        )
        if not url:
            problems.append(
                Problem(
                    path,
                    f"{where} has no baseurl, metalink or mirrorlist",
                    rule="https",
                )
            )
        else:
            problems += tag_https(
                adopt(cf.check_https(path, f"{where} {url_key}", url, strict_host=False))
            )
        gpgcheck = (keys.get("gpgcheck") or keys.get("pkg_gpgcheck") or "").lower()
        if gpgcheck in GPGCHECK_FALSE or not gpgcheck:
            problems.append(
                Problem(
                    path,
                    f"{where} has no gpgcheck=1 (signature check is not set)",
                    rule="signature",
                )
            )
        elif gpgcheck not in GPGCHECK_TRUE:
            problems.append(
                Problem(
                    path,
                    f"{where} has gpgcheck={cf.q(keys.get('gpgcheck'))}, expected 1",
                    rule="signature",
                )
            )
        key_value = keys.get("gpgkey") or keys.get("signed-by") or keys.get("signed_by")
        if not key_value:
            problems.append(
                Problem(
                    path,
                    f"{where} has no gpgkey or signed-by (the key or its fingerprint must be "
                    "in the repo)",
                    rule="key-missing",
                )
            )
        elif not key_in_repo(key_value, path, index):
            problems.append(
                Problem(
                    path,
                    f"{where}: signing key {cf.q(key_value, 80)} is not in the repository",
                    rule="key-missing",
                )
            )
    return problems


def tag_https(problems: list[Problem]) -> list[Problem]:
    """Fill in the 'https' rule on problems adopted from check_https."""
    tagged: list[Problem] = []
    for item in problems:
        if item.rule:
            tagged.append(item)
            continue
        if any(
            word in item.message
            for word in ("https://", "address", "user name or password", "control character")
        ):
            tagged.append(Problem(item.path, item.message, item.warning, rule="https"))
        else:
            tagged.append(item)
    return tagged


# ------------------------------------------------------------------- KIWI


def kiwi_signature_value(element: ET.Element) -> str:
    """gpgkey / signed-by on the <repository> or <source>, as an attribute or child."""
    parts: list[str] = []
    for node in (element, *list(element)):
        for key in ("gpgkey", "gpg-key", "signed-by", "signed_by", "key"):
            value = (node.get(key) or "").strip()
            if value:
                parts.append(value)
        if node is element:
            continue
        tag = node.tag.split("}", 1)[-1].lower()
        if (
            tag in {"gpgkey", "gpg-key", "signed-by", "key", "signing"}
            and (node.text or "").strip()
        ):
            parts.append((node.text or "").strip())
    return " ".join(parts)


def rpm_check_signatures_off(root: ET.Element) -> bool:
    for node in root.iter("rpm-check-signatures"):
        value = (node.text or "").strip().lower()
        if value in GPGCHECK_FALSE:
            return True
    return False


def check_kiwi_file(path: str, text: str, allowed: set[str], index: KeyIndex) -> list[Problem]:
    image, kiwi_problems = ck.parse_image(path, text)
    problems = adopt_kiwi(kiwi_problems)
    if image is not None:
        for name in image.packages:
            if not name:
                continue
            found = closed_driver_problem(path, name, allowed)
            if found:
                problems.append(found)
    try:
        xml_root = ET.fromstring(text)
    except ET.ParseError:
        return problems
    signatures_off = rpm_check_signatures_off(xml_root)
    externals = 0
    for repo in xml_root.findall("repository"):
        sources = repo.findall("source")
        if not sources:
            problems.append(Problem(path, "a <repository> has no <source path>", rule="kiwi-repo"))
            continue
        for source in sources:
            location = (source.get("path") or "").strip()
            if not location:
                problems.append(
                    Problem(path, "a <repository> <source> has no path", rule="kiwi-repo")
                )
                continue
            if is_internal_kiwi_source(location):
                continue
            externals += 1
            where = f"repository {cf.q(location, 80)}"
            problems = tag_https(
                problems + adopt(cf.check_https(path, where, location, strict_host=False))
            )
            signing = kiwi_signature_value(repo) or kiwi_signature_value(source)
            gpgcheck = (repo.get("gpgcheck") or source.get("gpgcheck") or "").strip().lower()
            if gpgcheck in GPGCHECK_FALSE:
                problems.append(
                    Problem(
                        path, f"{where} has gpgcheck=0 (signature check is off)", rule="signature"
                    )
                )
            elif not signing and gpgcheck not in GPGCHECK_TRUE:
                problems.append(
                    Problem(
                        path,
                        f"{where} has no gpgkey or signed-by (the key or its fingerprint must be "
                        "in the repo)",
                        rule="signature",
                    )
                )
            elif signing and not key_in_repo(signing, path, index):
                problems.append(
                    Problem(
                        path,
                        f"{where}: signing key {cf.q(signing, 80)} is not in the repository",
                        rule="key-missing",
                    )
                )
            if signatures_off:
                problems.append(
                    Problem(
                        path,
                        f"{where}: <rpm-check-signatures> is false, so the third-party "
                        "repository would be used without a signature check",
                        rule="signature",
                    )
                )
    return problems


# --------------------------------------------------------------- packages.yaml


def package_names_in_yaml(text: str) -> list[str]:
    return [match.group(1) for match in YAML_NAME.finditer(text)]


def check_packages_yaml(path: str, text: str, allowed: set[str]) -> list[Problem]:
    problems: list[Problem] = []
    seen: set[str] = set()
    for name in package_names_in_yaml(text):
        if name in seen:
            continue
        seen.add(name)
        found = closed_driver_problem(path, name, allowed)
        if found:
            problems.append(found)
    return problems


# ------------------------------------------------------------- pattern spec


def check_pattern_spec(path: str, text: str, allowed: set[str]) -> list[Problem]:
    problems: list[Problem] = []
    seen: set[str] = set()
    for rpm in ck.parse_spec(path, text):
        for value in rpm.requires:
            for name in ck.capabilities(value):
                if name in seen:
                    continue
                seen.add(name)
                found = closed_driver_problem(path, name, allowed)
                if found:
                    problems.append(found)
    return problems


# ---------------------------------------------------------- pin scripts


def check_pin_file(path: str, text: str) -> list[Problem]:
    assignments: dict[str, str] = {}
    for match in PIN_ASSIGN.finditer(text):
        assignments[match.group("name")] = match.group("value")
    problems: list[Problem] = []
    for name, value in assignments.items():
        if name in REPO_CONSTANTS or name in KEY_URL_CONSTANTS:
            problems = tag_https(
                problems + adopt(cf.check_https(path, name, value, strict_host=False))
            )
    repo_names = [name for name in assignments if name in REPO_CONSTANTS]
    if not repo_names:
        return problems
    fingerprints = [assignments[name] for name in assignments if name in FINGERPRINT_CONSTANTS]
    if not fingerprints:
        problems.append(
            Problem(
                path,
                "the third-party repository has no KEY_FINGERPRINT or APT_KEY_FINGERPRINT "
                "(the key or its fingerprint must be in the repo)",
                rule="key-missing",
            )
        )
        return problems
    for value in fingerprints:
        digest = normalise_fingerprint(value)
        if not cf.FINGERPRINT.fullmatch(value) and not (
            len(digest) == 40 and re.fullmatch(r"[0-9a-f]{40}", digest)
        ):
            problems.append(
                Problem(
                    path,
                    f"fingerprint {cf.q(value)} is not 40 hexadecimal characters",
                    rule="fingerprint",
                )
            )
    return problems


# -------------------------------------------------------------- extra-data


def check_extra_data(path: str, source: dict, number: int) -> list[Problem]:
    kind = source.get("type", "")
    if kind != "extra-data":
        return []
    where = f"source #{number}"
    problems: list[Problem] = []
    url = source.get("url")
    if url:
        problems = tag_https(
            problems + adopt(cf.check_https(path, f"{where} url", url, strict_host=False))
        )
    if "md5" in source or "sha1" in source:
        problems.append(
            Problem(
                path,
                f"{where}: md5 and sha1 are not accepted as a checksum",
                rule="extra-data",
            )
        )
    digest = source.get("sha256")
    if digest is None:
        problems.append(Problem(path, f"{where}: extra-data has no sha256", rule="extra-data"))
    elif not cf.HEX_SHA256.fullmatch(digest):
        problems.append(
            Problem(
                path,
                f"{where}: sha256 is not 64 lowercase hex digits",
                rule="extra-data",
            )
        )
    size = source.get("size", "")
    if not str(size).isdigit() or int(size) <= 0:
        problems.append(
            Problem(path, f"{where}: extra-data needs a size in bytes", rule="extra-data")
        )
    return problems


def check_manifest(path: str, text: str) -> list[Problem]:
    parsed = (
        cf.parse_json_manifest(text) if path.endswith(".json") else cf.parse_yaml_manifest(text)
    )
    if isinstance(parsed, str):
        return [Problem(path, parsed, rule="manifest")]
    problems: list[Problem] = []
    for number, source in enumerate(parsed.sources, start=1):
        problems += check_extra_data(path, source, number)
    return problems


# -------------------------------------------------------------- classify


def classify(rel: str) -> str | None:
    name = Path(rel).name
    posix = rel.replace("\\", "/")
    if name == "packages.yaml":
        return "packages"
    if name.endswith(".kiwi") and posix.startswith(f"{IMAGES}/"):
        return "kiwi"
    if name.endswith(".repo"):
        return "zypp"
    if posix == PATTERNS_SPEC or (
        name.endswith(".spec") and "patterns-vilna" in posix.replace("\\", "/")
    ):
        return "pattern"
    if (posix in PIN_FILES or name in {Path(p).name for p in PIN_FILES}) and (
        posix.startswith("tools/") or name.endswith(".py")
    ):
        return "pins"
    if MANIFEST_NAME.fullmatch(name) and posix.startswith(f"{THIRDPARTY}/"):
        return "manifest"
    if posix == COMPOSITION or posix.endswith("image/docs/composition.md"):
        return "allowlist"
    if Path(name).suffix.lower() in KEY_SUFFIXES:
        return "key"
    # Specs next to a .repo install the key file; they are indexed, not checked.
    if name.endswith(".spec") and posix.startswith("obs/packages/"):
        return "key"
    return None


def check_one(root: Path, rel: str, allowed: set[str], index: KeyIndex, kind: str) -> list[Problem]:
    if kind in {"key", "allowlist"}:
        text, problems = read_text(root, rel)
        # Allow-list and key files are inputs to other checks; only read errors count.
        return (
            [p for p in problems if not p.message.endswith("BOM)")]
            if text is None
            else ([p for p in problems if p.message.endswith("BOM)")])
        )
    text, problems = read_text(root, rel)
    if text is None:
        return problems
    if kind == "packages":
        return problems + check_packages_yaml(rel, text, allowed)
    if kind == "kiwi":
        return problems + check_kiwi_file(rel, text, allowed, index)
    if kind == "zypp":
        return problems + tag_https(check_zypp_repo(rel, text, index))
    if kind == "pattern":
        return problems + check_pattern_spec(rel, text, allowed)
    if kind == "pins":
        return problems + check_pin_file(rel, text)
    if kind == "manifest":
        return problems + check_manifest(rel, text)
    return problems


def check_files(root: Path, paths: Sequence[str]) -> tuple[list[Problem], int]:
    """Check every classified file. Returns (problems, number of files checked)."""
    classified = [(rel, classify(rel)) for rel in paths]
    relevant = [(rel, kind) for rel, kind in classified if kind]
    allow_paths = [rel for rel, kind in relevant if kind in {"packages", "allowlist"}]
    allowed, problems = load_allowlist(root, allow_paths or [p for p, _ in relevant])
    index = build_key_index(root, [rel for rel, _ in relevant] or list(paths))
    checked = 0
    for rel, kind in relevant:
        if kind is None:
            continue
        # Key and allow-list files support other checks; they still count as seen
        # when they are the only input, but the summary counts "checked" work files.
        found = check_one(root, rel, allowed, index, kind)
        problems += found
        if kind not in {"key", "allowlist"} or found:
            checked += 1
    problems = [downgrade(p) for p in problems]
    problems += stale_legacy(problems)
    # Stable order: path, then message.
    problems.sort(key=lambda p: (p.path, p.message))
    return problems, checked


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(
        [
            "git",
            "ls-files",
            "-z",
            "--",
            PACKAGES_YAML,
            COMPOSITION,
            f"{IMAGES}/",
            "obs/packages/",
            THIRDPARTY,
            *PIN_FILES,
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        errors="surrogateescape",
    ).stdout
    return sorted(p for p in out.split("\0") if p and classify(p))


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(a.startswith("-") for a in args):
        print("usage: python3 tools/check_thirdparty_repos.py [FILE ...]", file=sys.stderr)
        return 0 if args in (["-h"], ["--help"]) else 2
    try:
        if args:
            paths, root = args, Path.cwd()
        else:
            try:
                paths, root = tracked_files(ROOT), ROOT
            except (OSError, subprocess.CalledProcessError) as err:
                print(f"cannot list files with git ls-files: {err}", file=sys.stderr)
                return 2
        problems, checked = check_files(root, paths)
        if not checked:
            print("no third-party repository or driver files found", file=sys.stderr)
            return 2
        for problem in problems:
            print(problem, file=sys.stderr)
        errors = sum(not p.warning for p in problems)
        print(f"{checked} files checked: {errors} errors, {len(problems) - errors} warnings")
        return 1 if errors else 0
    except (OSError, ValueError) as err:
        print(f"{os.path.basename(__file__)}: cannot check: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
