#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check parity and references of ``docs/help-vilna{,.uk,.es}.md``.

Verifies two things without touching the network or running repo code:

1. Structural parity: ``docs/help-vilna.md`` (en), ``docs/help-vilna.uk.md``
   (uk), and ``docs/help-vilna.es.md`` (es) have the same heading structure
   (one H1 title, matching H2/H3 section counts and level sequence, non-empty
   sections, and matching backticked technical tokens).
2. Reference existence: commands (and subcommands of repo Python CLIs),
   paths, systemd units, Flatpak IDs, and app names referenced in the help
   docs exist in the repository or in the image / store specification
   (``obs/images/*.kiwi``, ``obs/packages/*/*.spec``, ``image/packages.yaml``,
   ``obs/packages/vilna-software-picks/picks.toml``,
   ``obs/packages/vilna-flatpak-defaults/flatpaks*.list``,
   ``obs/packages/vilna-store-content/*.toml``, and ``pyproject.toml``).

New blocking behaviour is off by default: without ``VILNA_CHECK_HELP_PARITY=1``
(or ``--enforce``), findings are reported in advisory mode with exit code 0.
With ``VILNA_CHECK_HELP_PARITY=1`` (or ``--enforce``), any error exits 1.
Bad CLI calls or an unusable ``--root`` always exit 2.

Run:
    VILNA_CHECK_HELP_PARITY=1 python3 tools/check_help_parity.py
    python3 tools/check_help_parity.py --enforce --root /path/to/VilnaOS
"""

from __future__ import annotations

import argparse
import ast
import gettext
import json
import os
import re
import stat
import sys
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

_ = gettext.gettext

ROOT = Path(__file__).resolve().parent.parent
ENV_FLAG = "VILNA_CHECK_HELP_PARITY"

HELP_DOCS: tuple[tuple[str, str], ...] = (
    ("en", "docs/help-vilna.md"),
    ("uk", "docs/help-vilna.uk.md"),
    ("es", "docs/help-vilna.es.md"),
)

# Defensive limits (hostile-input safe, O(n) time).
MAX_FILE_BYTES = 1_048_576  # 1 MiB per file
MAX_LINES = 20_000
MAX_SCAN_FILES = 2_000
MAX_WALK_DEPTH = 4
MAX_CODE_SPANS = 2_000

_SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "target",
        "dist",
        "build",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
    }
)

_XDG_HOME_DIRS = frozenset(
    {
        "~",
        "~/",
        "~/Desktop",
        "~/Documents",
        "~/Downloads",
        "~/Music",
        "~/Pictures",
        "~/Public",
        "~/Templates",
        "~/Videos",
    }
)

_REPO_PATH_PREFIXES = (
    "docs/",
    "tools/",
    "obs/",
    "image/",
    "gloxi/",
    "sandro/",
    "debapps/",
    "mcp/",
    "backup/",
    "reports/",
    "flatpak/",
    "installer/",
    "cloudfolders/",
    "windisk/",
    "privacy-gateway/",
    "site/",
)

_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_LINK_RE = re.compile(r"\[([^\]\n]{1,200})\]\(([^)\s\n]{1,500})\)")
_FLATPAK_ID_RE = re.compile(
    r"\b(?:org|com|net|io|app|dev|chat|ai|de|re)\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+\b"
)
_VILNA_IDENT_RE = re.compile(r"\b(?:vilna|gloxi|sandro)-(?:[a-z0-9][a-z0-9_-]*[a-z0-9]|[a-z0-9])\b")
_UNIT_RE = re.compile(r"\b[a-zA-Z0-9@_.-]+\.(?:service|timer|socket)\b")
_FILE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,12}$")
_CMD_TOKEN_RE = re.compile(r"^[a-z][a-z0-9._-]{1,63}$")
_SUBCMD_TOKEN_RE = re.compile(r"^[a-z][a-z0-9_-]{0,40}$")
_SPEC_NAME_RE = re.compile(
    r"^(?:Name|%package(?:\s+-n)?)\s*:\s*([^\s#]+)|^%package\s+(?:-n\s+)?([^\s#]+)"
)
_SPEC_REQ_RE = re.compile(r"^(?:Requires|Recommends|Suggests)\s*:\s*([^\s#<>=,(]+)")
_SPEC_BIN_RE = re.compile(r"(?:%\{_bindir\}|/usr/bin)/([a-zA-Z0-9._+-]+)")
_SPEC_UNIT_RE = re.compile(
    r"(?:%\{_(?:user)?unitdir\}|/usr/lib/systemd/(?:system|user))/([a-zA-Z0-9@_.-]+\.(?:service|timer|socket))"
)
_SPEC_ABS_PATH_RE = re.compile(r"(/(?:etc|usr|var|app|opt)/[a-zA-Z0-9._/+@-]+)")
_YAML_PKG_RE = re.compile(r"\{[^}\n]*\bname:\s*([A-Za-z0-9._+-]+)")
_CARGO_BIN_NAME_RE = re.compile(r'^\s*name\s*=\s*"([a-zA-Z0-9._-]+)"')

# Store / offered-app patterns in EN, UK, ES prose (linear, non-backtracking).
_STORE_APP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b([A-Z][A-Za-z0-9]+(?: [A-Z][A-Za-z0-9]+){0,3}) is(?: also)? in the Store\b"),
    re.compile(r"\bVilna offers ([A-Z][A-Za-z0-9]+(?: [A-Z][A-Za-z0-9]+){0,3})\b"),
    re.compile(r"\b([A-Z][A-Za-z0-9]+(?: [A-Z][A-Za-z0-9]+){0,3}) (?:є|теж є) в Крамниці\b"),
    re.compile(r"\bVilna пропонує ([A-Z][A-Za-z0-9]+(?: [A-Z][A-Za-z0-9]+){0,3})\b"),
    re.compile(
        r"\b([A-Z][A-Za-z0-9]+(?: [A-Z][A-Za-z0-9]+){0,3}) (?:está|también está) en la Tienda\b"
    ),
    re.compile(r"\bVilna ofrece ([A-Z][A-Za-z0-9]+(?: [A-Z][A-Za-z0-9]+){0,3})\b"),
)

# Multilingual topic keywords used only for diagnostic alignment when H2 counts differ.
_TOPIC_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("capabilities", ("what can gloxi do", "що вміє gloxi", "qué sabe hacer gloxi")),
    (
        "offline",
        ("without the internet", "offline", "без інтернету", "sin internet", "sin conexión"),
    ),
    ("hardware-requirements", ("graphics card", "відеокарта", "tarjeta gráfica", "gloxi check")),
    ("rollback", ("roll back", "відкотити", "vuelvo atrás", "deshago la actualización")),
    ("deb-forbidden", (".deb file by itself", "сам установити", "instalar solo", ".flatpak")),
    (
        "deb-install",
        ("from a .deb file", "з файлу .deb", "desde un archivo .deb", "vilna-deb remove"),
    ),
    (
        "flatpak-install",
        ("through gloxi", "через gloxi, звідки", "con gloxi, de dónde", "flathub"),
    ),
    (
        "action-confirmation",
        ("action confirmation", "підтвердження дій", "confirmación de acciones"),
    ),
    ("allowed-folders", ("whole disk", "увесь диск", "todo el disco")),
    ("what-is-sandro", ("what is sandro", "що таке sandro", "qué es sandro")),
    ("dark-mode", ("dark mode", "темну", "tema oscuro")),
    ("cloud-privacy", ("to the cloud", "в хмару", "a la nube")),
    ("news", ("headlines", "новини", "заголовки", "noticias", "titulares")),
    ("hardware-info", ("wi-fi", "батарея", "battery", "batería")),
    ("reminders", ("нагадування", "будильник", "reminder", "recordatorio", "18:00")),
    ("weather", ("open-meteo", "погоду", "weather", "tiempo")),
    ("games", ("steam", "epic games", "heroic", "lutris")),
)


@dataclass(frozen=True)
class Finding:
    code: str
    path: str
    message: str
    line: int = 0
    severity: str = "error"

    def format_line(self) -> str:
        loc = f"{self.path}:{self.line}" if self.line > 0 else self.path
        return f"{loc}: {self.severity} [{self.code}]: {self.message}"

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "path": self.path,
            "line": self.line,
            "severity": self.severity,
            "message": self.message,
        }


@dataclass(frozen=True)
class Heading:
    line: int
    level: int
    text: str


@dataclass(frozen=True)
class CodeSpan:
    line: int
    text: str
    section_index: int


@dataclass(frozen=True)
class LinkRef:
    line: int
    label: str
    target: str
    section_index: int


@dataclass
class Section:
    heading: Heading
    body_lines: list[str] = field(default_factory=list)


@dataclass
class HelpDoc:
    lang: str
    rel_path: str
    has_spdx: bool
    headings: list[Heading]
    sections: list[Section]
    code_spans: list[CodeSpan]
    links: list[LinkRef]
    raw_text: str


@dataclass
class RepoInventory:
    commands: set[str] = field(default_factory=set)
    subcommands: dict[str, set[str]] = field(default_factory=dict)
    packages: set[str] = field(default_factory=set)
    flatpak_ids: set[str] = field(default_factory=set)
    app_names: set[str] = field(default_factory=set)
    units: set[str] = field(default_factory=set)
    system_paths: set[str] = field(default_factory=set)
    home_paths: set[str] = field(default_factory=set)


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Return True when VILNA_CHECK_HELP_PARITY is set to a truthy value."""
    env = os.environ if environ is None else environ
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def _check_no_internal_symlinks(root: Path, rel: Path) -> str | None:
    """Verify no path component inside ``root`` is a symlink or escapes ``root``."""
    if rel.is_absolute():
        return _("absolute path is not allowed inside repository")
    parts = rel.parts
    if not parts or any(p in ("", ".", "..") or "\x00" in p for p in parts):
        return _("unsafe relative path")
    cur = root
    for part in parts:
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return _("file does not exist")
        except OSError as exc:
            return _("cannot stat path: {err}").format(err=exc.strerror or str(exc))
        if stat.S_ISLNK(st.st_mode):
            return _("symbolic link is not allowed")
    try:
        root_real = root.resolve(strict=True)
        cur_real = cur.resolve(strict=True)
    except OSError as exc:
        return _("cannot resolve path: {err}").format(err=exc.strerror or str(exc))
    if not cur_real.is_relative_to(root_real):
        return _("path escapes repository root")
    return None


def _safe_read_text(
    root: Path, rel_path: str | Path, *, max_bytes: int = MAX_FILE_BYTES
) -> tuple[str | None, str | None]:
    """Read a regular UTF-8 file inside ``root`` with size and symlink guards.

    Returns ``(text, None)`` on success or ``(None, error_message)`` on failure.
    Never opens symlinks or files outside ``root``.
    """
    try:
        rel = Path(rel_path)
    except ValueError:
        return None, _("invalid path")

    err = _check_no_internal_symlinks(root, rel)
    if err is not None:
        return None, err

    target = root / rel
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags)
    except OSError as exc:
        return None, _("cannot open file: {err}").format(err=exc.strerror or str(exc))

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, _("not a regular file")
        if st.st_size > max_bytes:
            return None, _("file exceeds size limit ({size} > {limit} bytes)").format(
                size=st.st_size, limit=max_bytes
            )
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(65_536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
    except OSError as exc:
        return None, _("cannot read file: {err}").format(err=exc.strerror or str(exc))
    finally:
        os.close(fd)

    if len(raw) > max_bytes:
        return None, _("file exceeds size limit ({limit} bytes)").format(limit=max_bytes)
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return None, _("UTF-16 encoded file is not valid UTF-8")
    if b"\x00" in raw:
        return None, _("binary data (NUL byte) in text file")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return None, _("invalid UTF-8: {err}").format(err=exc.reason)

    if text.startswith("\ufeff"):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text, None


def _extract_inline_code_spans(line: str) -> list[str]:
    """Extract inline backtick code spans in O(n) time."""
    spans: list[str] = []
    n = len(line)
    i = 0
    while i < n:
        if line[i] == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            ticks = j - i
            close = line.find("`" * ticks, j)
            if close == -1:
                break
            content = line[j:close].strip()
            if content:
                spans.append(content)
            i = close + ticks
        else:
            i += 1
    return spans


def parse_help_doc(lang: str, rel_path: str, text: str) -> tuple[HelpDoc, list[Finding]]:
    """Parse a Markdown help document in O(n) time."""
    findings: list[Finding] = []
    lines = text.split("\n")
    if len(lines) > MAX_LINES:
        findings.append(
            Finding(
                code="doc-too-long",
                path=rel_path,
                message=_("file has {count} lines (limit {limit})").format(
                    count=len(lines), limit=MAX_LINES
                ),
            )
        )
        lines = lines[:MAX_LINES]

    has_spdx = any("SPDX-License-Identifier:" in ln for ln in lines[:5])
    headings: list[Heading] = []
    sections: list[Section] = []
    code_spans: list[CodeSpan] = []
    links: list[LinkRef] = []

    in_fence = False
    fence_char = ""
    fence_len = 0
    current_section: Section | None = None

    for idx, line in enumerate(lines, start=1):
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            if current_section is not None:
                current_section.body_lines.append(line)
            continue

        if in_fence:
            if current_section is not None:
                current_section.body_lines.append(line)
            continue

        h_match = _HEADING_RE.match(line)
        if h_match:
            level = len(h_match.group(1))
            title = h_match.group(2).strip()
            heading = Heading(line=idx, level=level, text=title)
            headings.append(heading)
            current_section = Section(heading=heading)
            sections.append(current_section)
        elif current_section is not None:
            current_section.body_lines.append(line)

        sec_idx = len(sections) - 1
        if len(code_spans) < MAX_CODE_SPANS:
            for span in _extract_inline_code_spans(line):
                code_spans.append(CodeSpan(line=idx, text=span, section_index=sec_idx))
                if len(code_spans) >= MAX_CODE_SPANS:
                    break
        for m in _LINK_RE.finditer(line):
            links.append(
                LinkRef(line=idx, label=m.group(1), target=m.group(2), section_index=sec_idx)
            )

    doc = HelpDoc(
        lang=lang,
        rel_path=rel_path,
        has_spdx=has_spdx,
        headings=headings,
        sections=sections,
        code_spans=code_spans,
        links=links,
        raw_text=text,
    )
    return doc, findings


def _walk_files(
    root: Path,
    base_rel: Path,
    *,
    max_depth: int = MAX_WALK_DEPTH,
    budget: list[int],
) -> list[Path]:
    """Safely walk files under ``root / base_rel`` without following symlinks."""
    found: list[Path] = []
    start = root / base_rel if str(base_rel) != "." else root
    try:
        st = os.lstat(start)
    except OSError:
        return found
    if stat.S_ISLNK(st.st_mode) and str(base_rel) != ".":
        return found
    if not stat.S_ISDIR(st.st_mode):
        return found

    stack: list[tuple[Path, int]] = [(base_rel, 0)]
    while stack and budget[0] > 0:
        rel_dir, depth = stack.pop()
        abs_dir = root if str(rel_dir) == "." else root / rel_dir
        try:
            with os.scandir(abs_dir) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if budget[0] <= 0:
                break
            name = entry.name
            if name in _SKIP_DIRS:
                continue
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if depth < max_depth:
                        child_rel = Path(name) if str(rel_dir) == "." else rel_dir / name
                        stack.append((child_rel, depth + 1))
                elif entry.is_file(follow_symlinks=False):
                    budget[0] -= 1
                    child_rel = Path(name) if str(rel_dir) == "." else rel_dir / name
                    found.append(child_rel)
            except OSError:
                continue
    return found


def _extract_subcommands_from_python(text: str) -> set[str]:
    """Statically extract ``add_parser('subcmd')`` literals using AST."""
    subs: set[str] = set()
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return subs
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_parser"
            and node.args
        ):
            arg0 = node.args[0]
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                name = arg0.value.strip()
                if _SUBCMD_TOKEN_RE.match(name):
                    subs.add(name)
    return subs


def _add_flatpak_id(inv: RepoInventory, app_id: str) -> None:
    app_id = app_id.strip()
    if not app_id or "." not in app_id:
        return
    inv.flatpak_ids.add(app_id)
    last = app_id.rsplit(".", 1)[-1]
    if last:
        inv.app_names.add(last.lower())


def _parse_pyproject(root: Path, rel: Path, inv: RepoInventory) -> None:
    text, err = _safe_read_text(root, rel)
    if err is not None or text is None:
        return
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return
    project = data.get("project")
    if not isinstance(project, dict):
        return
    proj_name = project.get("name")
    if isinstance(proj_name, str) and proj_name.strip():
        low = proj_name.strip().lower()
        inv.packages.add(low)
        inv.app_names.add(low)
    scripts = project.get("scripts")
    if not isinstance(scripts, dict):
        return
    pkg_dir = rel.parent
    for cmd_name, target in scripts.items():
        if not isinstance(cmd_name, str) or not cmd_name.strip():
            continue
        cmd = cmd_name.strip()
        inv.commands.add(cmd)
        inv.app_names.add(cmd.lower())
        if isinstance(target, str) and ":" in target:
            mod_name = target.split(":", 1)[0].strip()
            mod_rel = Path(*mod_name.split(".")).with_suffix(".py")
            for candidate in (pkg_dir / "src" / mod_rel, pkg_dir / mod_rel):
                src_text, src_err = _safe_read_text(root, candidate)
                if src_err is None and src_text is not None:
                    subs = _extract_subcommands_from_python(src_text)
                    if subs:
                        inv.subcommands.setdefault(cmd, set()).update(subs)
                    break


def _parse_spec(root: Path, rel: Path, inv: RepoInventory) -> None:
    text, err = _safe_read_text(root, rel)
    if err is not None or text is None:
        return
    for line in text.split("\n"):
        m = _SPEC_NAME_RE.match(line)
        if m:
            pkg = (m.group(1) or m.group(2) or "").strip()
            if pkg and "%" not in pkg:
                inv.packages.add(pkg)
                inv.commands.add(pkg)
                inv.app_names.add(pkg.lower())
        rm = _SPEC_REQ_RE.match(line)
        if rm:
            req = rm.group(1).strip()
            if req and "%" not in req:
                inv.packages.add(req)
                inv.commands.add(req)
                inv.app_names.add(req.lower())
        for bm in _SPEC_BIN_RE.finditer(line):
            inv.commands.add(bm.group(1))
            inv.system_paths.add(f"/usr/bin/{bm.group(1)}")
        for um in _SPEC_UNIT_RE.finditer(line):
            inv.units.add(um.group(1))
        for pm in _SPEC_ABS_PATH_RE.finditer(line):
            inv.system_paths.add(pm.group(1))


def _parse_kiwi(root: Path, rel: Path, inv: RepoInventory) -> None:
    text, err = _safe_read_text(root, rel)
    if err is not None or text is None:
        return
    try:
        tree = ET.fromstring(text)
    except ET.ParseError:
        return
    for elem in tree.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag in ("package", "namedCollection"):
            name = (elem.attrib.get("name") or "").strip()
            if name:
                inv.packages.add(name)
                inv.commands.add(name)
                inv.app_names.add(name.lower())


def _parse_packages_yaml(root: Path, rel: Path, inv: RepoInventory) -> None:
    text, err = _safe_read_text(root, rel)
    if err is not None or text is None:
        return
    for line in text.split("\n"):
        if line.lstrip().startswith("#"):
            continue
        m = _YAML_PKG_RE.search(line)
        if m:
            pkg = m.group(1).strip()
            if pkg:
                inv.packages.add(pkg)
                inv.commands.add(pkg)
                inv.app_names.add(pkg.lower())


def _parse_picks_toml(root: Path, rel: Path, inv: RepoInventory) -> None:
    text, err = _safe_read_text(root, rel)
    if err is not None or text is None:
        return
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return
    apps = data.get("app")
    if isinstance(apps, list):
        for entry in apps:
            if isinstance(entry, dict):
                app_id = entry.get("id")
                if isinstance(app_id, str):
                    _add_flatpak_id(inv, app_id)


def _parse_store_content_toml(root: Path, rel: Path, inv: RepoInventory) -> None:
    text, err = _safe_read_text(root, rel)
    if err is not None or text is None:
        return
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return

    def _visit(obj: object) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ("app", "id") and isinstance(v, str) and "." in v:
                    _add_flatpak_id(inv, v)
                    if v == "com.heroicgameslauncher.hgl":
                        inv.app_names.add("heroic games launcher")
                        inv.app_names.add("heroic")
                elif k in ("name", "title") and isinstance(v, str) and v.strip():
                    inv.app_names.add(v.strip().lower())
                else:
                    _visit(v)
        elif isinstance(obj, list):
            for item in obj:
                _visit(item)

    _visit(data)


def _parse_flatpak_list(root: Path, rel: Path, inv: RepoInventory) -> None:
    text, err = _safe_read_text(root, rel)
    if err is not None or text is None:
        return
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        _add_flatpak_id(inv, stripped)


def _parse_cargo_toml(root: Path, rel: Path, inv: RepoInventory) -> None:
    text, err = _safe_read_text(root, rel)
    if err is not None or text is None:
        return
    in_pkg_or_bin = False
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("["):
            in_pkg_or_bin = stripped in ("[package]", "[[bin]]")
            continue
        if in_pkg_or_bin:
            m = _CARGO_BIN_NAME_RE.match(line)
            if m:
                name = m.group(1)
                inv.commands.add(name)
                inv.packages.add(name)
                inv.app_names.add(name.lower())


def _parse_desktop(root: Path, rel: Path, inv: RepoInventory) -> None:
    text, err = _safe_read_text(root, rel)
    if err is not None or text is None:
        return
    for line in text.split("\n"):
        if line.startswith("Name="):
            name = line[5:].strip()
            if name:
                inv.app_names.add(name.lower())
        elif line.startswith("Exec="):
            exe = line[5:].strip().split(None, 1)[0] if line[5:].strip() else ""
            if exe:
                inv.commands.add(Path(exe).name)


def build_inventory(root: Path) -> RepoInventory:
    """Build the inventory of commands, packages, apps, units, and paths."""
    inv = RepoInventory()
    budget = [MAX_SCAN_FILES]
    files: list[Path] = []
    # Scan targeted spec/project directories first so large repos never starve key specs.
    targeted_dirs = (
        Path("obs/packages"),
        Path("obs/images"),
        Path("image"),
        Path("flatpak"),
    )
    for rel_dir in targeted_dirs:
        files.extend(_walk_files(root, rel_dir, max_depth=3, budget=budget))
    # Scan top-level and 2nd-level project roots for pyproject.toml / Cargo.toml / desktop / units.
    files.extend(_walk_files(root, Path("."), max_depth=2, budget=budget))
    seen: set[Path] = set()
    unique_files: list[Path] = []
    for f in files:
        if f not in seen:
            seen.add(f)
            unique_files.append(f)
    files = unique_files

    for rel in files:
        name = rel.name
        rel_posix = rel.as_posix()
        if name == "pyproject.toml":
            _parse_pyproject(root, rel, inv)
        elif name == "Cargo.toml":
            _parse_cargo_toml(root, rel, inv)
        elif name.endswith(".spec") and rel_posix.startswith("obs/packages/"):
            _parse_spec(root, rel, inv)
        elif name.endswith(".kiwi") and rel_posix.startswith("obs/images/"):
            _parse_kiwi(root, rel, inv)
        elif rel_posix == "image/packages.yaml":
            _parse_packages_yaml(root, rel, inv)
        elif rel_posix == "obs/packages/vilna-software-picks/picks.toml":
            _parse_picks_toml(root, rel, inv)
        elif rel_posix.startswith("obs/packages/vilna-store-content/") and name.endswith(".toml"):
            _parse_store_content_toml(root, rel, inv)
        elif rel_posix.startswith("obs/packages/vilna-flatpak-defaults/flatpaks") and name.endswith(
            ".list"
        ):
            _parse_flatpak_list(root, rel, inv)
        elif name.endswith(".desktop"):
            _parse_desktop(root, rel, inv)
        elif name.endswith((".service", ".timer", ".socket")):
            inv.units.add(name)

    if "xdg-user-dirs-gtk" in inv.packages or (root / "mcp" / "files").is_dir():
        inv.home_paths.update(_XDG_HOME_DIRS)

    for core in ("gloxi", "sandro", "flatpak", "vilna"):
        if core in inv.packages or core in inv.commands:
            inv.app_names.add(core)

    return inv


def _guess_topic(section: Section) -> str | None:
    heading = section.heading.text.lower()
    for topic, needles in _TOPIC_HINTS:
        if any(needle in heading for needle in needles):
            return topic
    body = "\n".join(section.body_lines).lower()
    for topic, needles in _TOPIC_HINTS:
        if any(needle in body for needle in needles):
            return topic
    return None


def _check_structural_parity(docs: dict[str, HelpDoc]) -> list[Finding]:
    findings: list[Finding] = []
    if len(docs) < 2:
        return findings

    for doc in docs.values():
        if not doc.has_spdx:
            findings.append(
                Finding(
                    code="missing-spdx",
                    path=doc.rel_path,
                    line=1,
                    message=_("missing SPDX-License-Identifier header"),
                )
            )
        h1s = [h for h in doc.headings if h.level == 1]
        if len(h1s) != 1:
            findings.append(
                Finding(
                    code="title-count",
                    path=doc.rel_path,
                    line=h1s[0].line if h1s else 1,
                    message=_("expected exactly 1 H1 title heading, found {count}").format(
                        count=len(h1s)
                    ),
                )
            )
        for sec in doc.sections:
            if not any(ln.strip() for ln in sec.body_lines):
                findings.append(
                    Finding(
                        code="empty-section",
                        path=doc.rel_path,
                        line=sec.heading.line,
                        message=_("section has no body text: {title}").format(
                            title=sec.heading.text
                        ),
                    )
                )

    canonical = docs.get("en") or next(iter(docs.values()))
    canon_levels = [h.level for h in canonical.headings]
    canon_h2 = [s for s in canonical.sections if s.heading.level == 2]
    canon_topics = {_guess_topic(s) for s in canon_h2} - {None}

    for lang, doc in docs.items():
        if lang == canonical.lang:
            continue
        levels = [h.level for h in doc.headings]
        h2s = [s for s in doc.sections if s.heading.level == 2]
        if len(h2s) != len(canon_h2):
            findings.append(
                Finding(
                    code="section-count-mismatch",
                    path=doc.rel_path,
                    message=_(
                        "H2 section count mismatch vs {ref}: found {got}, expected {want}"
                    ).format(ref=canonical.rel_path, got=len(h2s), want=len(canon_h2)),
                )
            )
            doc_topics = {_guess_topic(s) for s in h2s} - {None}
            for sec in h2s:
                t = _guess_topic(sec)
                if t is not None and t not in canon_topics:
                    findings.append(
                        Finding(
                            code="extra-section",
                            path=doc.rel_path,
                            line=sec.heading.line,
                            message=_(
                                "section topic '{topic}' is missing from {ref}: {title}"
                            ).format(topic=t, ref=canonical.rel_path, title=sec.heading.text),
                        )
                    )
            for sec in canon_h2:
                t = _guess_topic(sec)
                if t is not None and t not in doc_topics:
                    findings.append(
                        Finding(
                            code="missing-section",
                            path=doc.rel_path,
                            message=_(
                                "section topic '{topic}' from {ref}:{line} is missing"
                            ).format(topic=t, ref=canonical.rel_path, line=sec.heading.line),
                        )
                    )
        elif levels != canon_levels:
            findings.append(
                Finding(
                    code="heading-level-mismatch",
                    path=doc.rel_path,
                    message=_("heading level sequence differs from {ref}").format(
                        ref=canonical.rel_path
                    ),
                )
            )

        canon_tokens = {c.text for c in canonical.code_spans}
        doc_tokens = {c.text for c in doc.code_spans}
        for tok in sorted(canon_tokens - doc_tokens):
            findings.append(
                Finding(
                    code="missing-code-token",
                    path=doc.rel_path,
                    message=_("code token `{tok}` from {ref} is missing").format(
                        tok=tok, ref=canonical.rel_path
                    ),
                )
            )
        for tok in sorted(doc_tokens - canon_tokens):
            findings.append(
                Finding(
                    code="extra-code-token",
                    path=doc.rel_path,
                    message=_("code token `{tok}` is not present in {ref}").format(
                        tok=tok, ref=canonical.rel_path
                    ),
                )
            )

    return findings


def _check_code_span(root: Path, doc: HelpDoc, span: CodeSpan, inv: RepoInventory) -> list[Finding]:
    findings: list[Finding] = []
    tok = span.text.strip()
    if not tok or _FILE_EXT_RE.match(tok):
        return findings

    if tok.startswith("~/") or tok == "~":
        norm = tok.rstrip("/") or "~"
        if norm not in inv.home_paths:
            findings.append(
                Finding(
                    code="unknown-home-path",
                    path=doc.rel_path,
                    line=span.line,
                    message=_("home path `{tok}` is not a known Vilna/XDG user directory").format(
                        tok=tok
                    ),
                )
            )
        return findings

    if tok.startswith("/"):
        if tok not in inv.system_paths:
            findings.append(
                Finding(
                    code="unknown-system-path",
                    path=doc.rel_path,
                    line=span.line,
                    message=_("system path `{tok}` not found in repo or image spec").format(
                        tok=tok
                    ),
                )
            )
        return findings

    if any(tok.startswith(prefix) for prefix in _REPO_PATH_PREFIXES):
        rel = Path(tok.rstrip("/"))
        err = _check_no_internal_symlinks(root, rel)
        if err is not None:
            findings.append(
                Finding(
                    code="missing-repo-path",
                    path=doc.rel_path,
                    line=span.line,
                    message=_("repo path `{tok}` not found ({err})").format(tok=tok, err=err),
                )
            )
        return findings

    if _FLATPAK_ID_RE.fullmatch(tok):
        if tok not in inv.flatpak_ids:
            findings.append(
                Finding(
                    code="unknown-flatpak-id",
                    path=doc.rel_path,
                    line=span.line,
                    message=_(
                        "Flatpak ID `{tok}` not found in picks, defaults, or store content"
                    ).format(tok=tok),
                )
            )
        return findings

    if _UNIT_RE.fullmatch(tok):
        if tok not in inv.units:
            findings.append(
                Finding(
                    code="unknown-unit",
                    path=doc.rel_path,
                    line=span.line,
                    message=_("systemd unit `{tok}` not found in repo or image spec").format(
                        tok=tok
                    ),
                )
            )
        return findings

    parts = tok.split()
    if parts and _CMD_TOKEN_RE.match(parts[0]):
        cmd = parts[0]
        if cmd not in inv.commands:
            findings.append(
                Finding(
                    code="unknown-command",
                    path=doc.rel_path,
                    line=span.line,
                    message=_("command `{cmd}` not found in repo or image spec").format(cmd=cmd),
                )
            )
            return findings
        if len(parts) >= 2 and not parts[1].startswith("-") and _SUBCMD_TOKEN_RE.match(parts[1]):
            sub = parts[1]
            known_subs = inv.subcommands.get(cmd)
            if known_subs is not None and sub not in known_subs:
                findings.append(
                    Finding(
                        code="unknown-subcommand",
                        path=doc.rel_path,
                        line=span.line,
                        message=_("subcommand `{cmd} {sub}` not found in CLI definition").format(
                            cmd=cmd, sub=sub
                        ),
                    )
                )

    return findings


def _check_references(root: Path, doc: HelpDoc, inv: RepoInventory) -> list[Finding]:
    findings: list[Finding] = []

    for span in doc.code_spans:
        findings.extend(_check_code_span(root, doc, span, inv))

    doc_dir = Path(doc.rel_path).parent
    for link in doc.links:
        target = link.target.split("#", 1)[0].split("?", 1)[0]
        if not target or target.startswith(("http://", "https://", "mailto:")):
            continue
        rel = Path(os.path.normpath((doc_dir / target).as_posix()))
        err = _check_no_internal_symlinks(root, rel)
        if err is not None:
            findings.append(
                Finding(
                    code="broken-link",
                    path=doc.rel_path,
                    line=link.line,
                    message=_("link target `{target}` not found ({err})").format(
                        target=link.target, err=err
                    ),
                )
            )

    seen_prose: set[tuple[str, str]] = set()
    for line_no, line in enumerate(doc.raw_text.split("\n"), start=1):
        for m in _FLATPAK_ID_RE.finditer(line):
            app_id = m.group(0)
            if ("fp", app_id) in seen_prose:
                continue
            seen_prose.add(("fp", app_id))
            if app_id not in inv.flatpak_ids:
                findings.append(
                    Finding(
                        code="unknown-flatpak-id",
                        path=doc.rel_path,
                        line=line_no,
                        message=_(
                            "Flatpak ID `{id}` not found in picks, defaults, or store content"
                        ).format(id=app_id),
                    )
                )

        for m in _VILNA_IDENT_RE.finditer(line):
            if line[m.end() :].startswith((".service", ".timer", ".socket")):
                continue
            ident = m.group(0)
            if ("vi", ident) in seen_prose:
                continue
            seen_prose.add(("vi", ident))
            if (
                ident not in inv.commands
                and ident not in inv.packages
                and ident.lower() not in inv.app_names
            ):
                findings.append(
                    Finding(
                        code="unknown-vilna-component",
                        path=doc.rel_path,
                        line=line_no,
                        message=_("component `{name}` not found in repo or image spec").format(
                            name=ident
                        ),
                    )
                )

        for m in _UNIT_RE.finditer(line):
            unit = m.group(0)
            if ("un", unit) in seen_prose:
                continue
            seen_prose.add(("un", unit))
            if unit not in inv.units:
                findings.append(
                    Finding(
                        code="unknown-unit",
                        path=doc.rel_path,
                        line=line_no,
                        message=_("systemd unit `{unit}` not found in repo or image spec").format(
                            unit=unit
                        ),
                    )
                )

        for pat in _STORE_APP_PATTERNS:
            for m in pat.finditer(line):
                app_name = m.group(1).strip()
                key = app_name.lower()
                if ("app", key) in seen_prose:
                    continue
                seen_prose.add(("app", key))
                if key not in inv.app_names:
                    findings.append(
                        Finding(
                            code="unknown-app-name",
                            path=doc.rel_path,
                            line=line_no,
                            message=_(
                                "app `{app}` not found in store picks, defaults, or image spec"
                            ).format(app=app_name),
                        )
                    )

    return findings


def check_repo(root: Path) -> list[Finding]:
    """Run all help parity and reference checks against ``root``."""
    findings: list[Finding] = []
    inv = build_inventory(root)
    docs: dict[str, HelpDoc] = {}

    for lang, rel_path in HELP_DOCS:
        text, err = _safe_read_text(root, rel_path)
        if err is not None or text is None:
            findings.append(
                Finding(
                    code="unreadable-help-doc",
                    path=rel_path,
                    message=_("cannot read help document: {err}").format(
                        err=err or "unknown error"
                    ),
                )
            )
            continue
        doc, parse_findings = parse_help_doc(lang, rel_path, text)
        findings.extend(parse_findings)
        docs[lang] = doc

    findings.extend(_check_structural_parity(docs))
    for doc in docs.values():
        findings.extend(_check_references(root, doc, inv))

    return findings


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="check_help_parity.py",
        description=_(
            "Check structural parity and repo/image-spec references "
            "in docs/help-vilna{,.uk,.es}.md."
        ),
    )
    p.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help=_("repository root (default: checkout containing this script)"),
    )
    p.add_argument(
        "--enforce",
        action="store_true",
        help=_("exit 1 when findings exist (also enabled by VILNA_CHECK_HELP_PARITY=1)"),
    )
    p.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help=_("print findings as JSON"),
    )
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return 0 if stop.code == 0 else 2

    root: Path = args.root
    try:
        if "\x00" in str(root):
            print(_("error: invalid --root path"), file=sys.stderr)
            return 2
        if not root.is_dir():
            print(
                _("error: --root is not a directory: {path}").format(path=root),
                file=sys.stderr,
            )
            return 2
    except OSError as exc:
        print(
            _("error: cannot access --root {path}: {err}").format(
                path=root, err=exc.strerror or str(exc)
            ),
            file=sys.stderr,
        )
        return 2

    enforced = bool(args.enforce or enabled())
    findings = check_repo(root)

    if args.as_json:
        payload = {
            "enforced": enforced,
            "flag": ENV_FLAG,
            "count": len(findings),
            "findings": [f.to_dict() for f in findings],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for f in findings:
            print(f.format_line())
        if findings and not enforced:
            print(
                _(
                    "check_help_parity: {count} finding(s) reported in advisory mode "
                    "(set {flag}=1 or pass --enforce to fail with exit code 1)"
                ).format(count=len(findings), flag=ENV_FLAG)
            )
        elif not findings:
            print(_("check_help_parity: ok (all help docs aligned and references verified)"))

    if findings and enforced:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
