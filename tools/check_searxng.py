#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lint the templates of the Vilna search server in ``infra/searxng``.

Two deployments are described in that folder, and each is checked as a whole:

* the private instance behind nginx: ``core-config/settings.yml``,
  ``core-config/limiter.toml``, ``compose.yaml``, ``env.example``,
  ``nginx/http-rate-limit.conf``, ``nginx/searxng-site.conf`` and the compose unit
  ``systemd/vilna-searxng.service`` (only read);
* the testers' instance behind Caddy: ``vps/searxng-testers.caddy``,
  ``vps/install.sh``, the unit ``vps/vilna-searxng-testers.service`` (only read)
  and the global log filter of ``reports/deploy/Caddyfile`` when the repository
  around the folder has it.

For every deployment the linter checks that:

* query logs are off: nginx ``access_log off`` in every ``server`` and
  ``location`` and no other ``access_log``; the Granian access log off and debug
  off in ``compose.yaml``, ``env.example``, ``settings.yml`` and the container
  command lines of the units; no Caddy ``log`` directive in the site; the global
  Caddy log drops the query (``request>uri query { delete q }``);
* a rate limit is in force: ``server.limiter: true`` and a Valkey address in
  ``settings.yml``, ``SEARXNG_LIMITER`` not ``false``, every proxied nginx
  ``location`` has ``limit_req`` for a zone defined by ``limit_req_zone`` with a
  key and a rate, and the Caddy site has a rate limit or the SearXNG limiter is
  not turned off by ``install.sh``;
* the limiter trusts only the local proxy (``trusted_proxies`` loopback only,
  ``pass_searxng_org`` off) and the proxies do not pass a client-supplied
  ``X-Forwarded-For`` on;
* security and privacy headers: nginx ``server_tokens off``, Caddy ``-Server``,
  ``Strict-Transport-Security`` with a long ``max-age`` on the TLS site,
  ``Referrer-Policy: no-referrer`` and ``X-Content-Type-Options: nosniff`` (a
  warning when only SearXNG sends them through ``server.default_http_headers``),
  ``autocomplete`` and ``favicon_resolver`` empty, the ``self_info`` plugin off;
  a missing ``Content-Security-Policy`` is a warning;
* no secrets in the repository: ``secret_key`` and ``SEARXNG_SECRET`` are
  placeholders or empty, no password hash (bcrypt, Apache ``$apr1$``,
  sha512-crypt), no password inside a Valkey/Redis address, no private key
  block, no inline Caddy basic-auth credentials or ``Authorization`` values, and
  no tracked ``.env``, key or tester-list file in the folder;
* exposure: the core port is published on the loopback address only, Valkey
  publishes no port, metrics stay off or closed, and the nginx site refuses
  untrusted clients or asks for a password; the testers' Caddy site asks for one
  (``basicauth``, or a header matcher that imports the list from the host, guards
  every ``reverse_proxy`` and answers the rest with 401).

Errors (``path:line: error: rule: message``) make the exit code 1. Warnings
(``path:line: warning: rule: message``) are listed but do not fail the check
unless ``--strict`` is given. Messages are English and go through gettext.
Secret values are never printed: only their length is.

The systemd units are read, never changed. Only ``git ls-files`` is run (to see
whether a ``.env`` or key file is tracked). Nothing is written and nothing is
read from the network. YAML is read by a small reader for the subset the
templates use (block mappings, block sequences, plain and quoted scalars,
comments); anchors, aliases, tags, flow collections other than ``[]`` and
``{}``, block scalars and duplicate keys are refused.

The check is off unless ``VILNA_CHECK_SEARXNG=1`` is set or ``--enable`` is
given; without it the exit code is 2.

Run: VILNA_CHECK_SEARXNG=1 python3 tools/check_searxng.py [DIR]
Without DIR, ``infra/searxng`` of this repository is checked.
Exit code: 0 all good (warnings allowed), 1 problems found, 2 wrong call,
switched off, or an input that cannot be checked.
"""

from __future__ import annotations

import gettext
import ipaddress
import os
import re
import stat
import subprocess
import sys
import tomllib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = "infra/searxng"
ENABLE_ENV = "VILNA_CHECK_SEARXNG"

MAX_FILE_BYTES = 256 * 1024
MAX_FILES = 200
MAX_DEPTH = 16
MAX_LINES = 20_000

_translation = gettext.translation("vilna-check-searxng", fallback=True)


def _(message: str) -> str:
    """Translate a message for people (English source strings, gettext)."""
    return _translation.gettext(message)


class InputError(Exception):
    """The input cannot be checked (exit code 2)."""


class SyntaxProblem(Exception):
    """A template cannot be parsed; reported as an error finding."""

    def __init__(self, line: int, message: str) -> None:
        super().__init__(message)
        self.line = line
        self.message = message


@dataclass
class Finding:
    path: str
    line: int
    rule: str
    message: str
    warning: bool = False

    def __str__(self) -> str:
        kind = _("warning") if self.warning else _("error")
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: {kind}: {self.rule}: {self.message}"


# ---------------------------------------------------------------- file access


@dataclass
class Source:
    rel: str
    text: str

    def lines(self) -> list[str]:
        return self.text.splitlines()


class Folder:
    """Reads the files of one searxng folder within the input limits."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.findings: list[Finding] = []
        self.files_read = 0

    def error(self, path: str, line: int, rule: str, message: str) -> None:
        self.findings.append(Finding(path, line, rule, message))

    def warn(self, path: str, line: int, rule: str, message: str) -> None:
        self.findings.append(Finding(path, line, rule, message, warning=True))

    def list_files(self) -> list[str]:
        found: list[str] = []
        count = 0
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            base = Path(dirpath)
            dirnames.sort()
            for name in list(dirnames):
                if name == "__pycache__":
                    dirnames.remove(name)
                    continue
                count += 1
                if (base / name).is_symlink():
                    rel = (base / name).relative_to(self.root).as_posix()
                    self.error(rel, 0, "symlink", _("a symbolic link is not followed"))
                    dirnames.remove(name)
            for name in sorted(filenames):
                if name.endswith((".pyc", ".pyo")):
                    continue
                count += 1
                if count > MAX_FILES:
                    raise InputError(_("more than {n} entries in the folder").format(n=MAX_FILES))
                full = base / name
                rel = full.relative_to(self.root).as_posix()
                try:
                    mode = full.lstat().st_mode
                except OSError as err:
                    raise InputError(f"{rel}: {err.strerror}") from err
                if stat.S_ISLNK(mode):
                    self.error(rel, 0, "symlink", _("a symbolic link is not followed"))
                    continue
                if not stat.S_ISREG(mode):
                    self.error(rel, 0, "not-a-file", _("not a regular file"))
                    continue
                found.append(rel)
        return sorted(found)

    def read(self, rel: str) -> Source | None:
        full = self.root / rel
        try:
            size = full.lstat().st_size
        except OSError as err:
            raise InputError(f"{rel}: {err.strerror}") from err
        if size > MAX_FILE_BYTES:
            raise InputError(_("{path}: larger than {n} bytes").format(path=rel, n=MAX_FILE_BYTES))
        try:
            data = full.read_bytes()
        except OSError as err:
            raise InputError(f"{rel}: {err.strerror}") from err
        self.files_read += 1
        if b"\0" in data:
            self.error(rel, 0, "binary", _("a NUL byte: not a text template"))
            return None
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            self.error(rel, 0, "encoding", _("not valid UTF-8"))
            return None
        if len(text.splitlines()) > MAX_LINES:
            raise InputError(_("{path}: more than {n} lines").format(path=rel, n=MAX_LINES))
        return Source(rel, text)


# ---------------------------------------------------------------- small YAML reader


@dataclass
class Node:
    """A value of the YAML subset with the line it starts on."""

    value: object
    line: int
    lines: dict[str, int] = field(default_factory=dict)


def _strip_comment(text: str) -> str:
    out: list[str] = []
    quote = ""
    for i, ch in enumerate(text):
        if quote:
            out.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
            out.append(ch)
            continue
        if ch == "#" and (i == 0 or text[i - 1] in " \t"):
            break
        out.append(ch)
    return "".join(out).rstrip()


def _scalar(raw: str, line: int) -> object:
    raw = raw.strip()
    if raw[:1] in ("&", "*", "!", "|", ">"):
        raise SyntaxProblem(line, _("anchors, aliases, tags and block scalars are not supported"))
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        return raw[1:-1]
    if raw.startswith(("[", "{")):
        if raw in ("[]", "{}"):
            return [] if raw == "[]" else {}
        raise SyntaxProblem(line, _("flow collections are not supported"))
    low = raw.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "~", ""):
        return None
    return raw


_KEY = re.compile(r"""^("[^"]*"|'[^']*'|[^\s:][^:]*?)\s*:(?:\s+(.*))?$""")


def _split_key(body: str) -> tuple[str, str] | None:
    if body.endswith(":") and " #" not in body:
        return body[:-1].strip().strip("\"'"), ""
    match = _KEY.match(body)
    if not match:
        return None
    return match.group(1).strip().strip("\"'"), match.group(2) or ""


def parse_yaml(text: str) -> Node:
    """Parse the YAML subset; raise SyntaxProblem with a line number."""
    rows: list[tuple[int, int, str]] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise SyntaxProblem(number, _("a tab in the indentation"))
        body = _strip_comment(raw)
        if not body.strip() or body.strip() in ("---", "..."):
            continue
        indent = len(body) - len(body.lstrip(" "))
        rows.append((number, indent, body.strip()))
    pos = 0

    def is_item(body: str) -> bool:
        return body == "-" or body.startswith("- ")

    def block(depth: int) -> Node:
        nonlocal pos
        if depth > MAX_DEPTH:
            raise SyntaxProblem(
                rows[pos][0], _("nested deeper than {n} levels").format(n=MAX_DEPTH)
            )
        indent = rows[pos][1]
        if is_item(rows[pos][2]):
            items: list[Node] = []
            first = rows[pos][0]
            while pos < len(rows) and rows[pos][1] == indent and is_item(rows[pos][2]):
                number, _indent, body = rows[pos]
                rest = body[1:].strip()
                pos += 1
                if not rest:
                    if pos < len(rows) and rows[pos][1] > indent:
                        items.append(block(depth + 1))
                    else:
                        items.append(Node(None, number))
                elif _split_key(rest) is not None:
                    # "- key: value" starts a mapping whose other keys line up with "key".
                    sub_indent = indent + (len(body) - len(body[1:].lstrip()))
                    rows.insert(pos, (number, sub_indent, rest))
                    items.append(mapping(depth + 1))
                else:
                    items.append(Node(_scalar(rest, number), number))
            return Node(items, first)
        return mapping(depth)

    def mapping(depth: int) -> Node:
        nonlocal pos
        if depth > MAX_DEPTH:
            raise SyntaxProblem(
                rows[pos][0], _("nested deeper than {n} levels").format(n=MAX_DEPTH)
            )
        result: dict[str, Node] = {}
        lines: dict[str, int] = {}
        first = rows[pos][0]
        indent = rows[pos][1]
        while pos < len(rows) and rows[pos][1] == indent:
            number, _indent, body = rows[pos]
            if is_item(body):
                break
            split = _split_key(body)
            if split is None:
                raise SyntaxProblem(number, _("not a 'key: value' line"))
            key, rest = split
            if key in result:
                raise SyntaxProblem(number, _("duplicate key {key}").format(key=key))
            pos += 1
            rest = rest.strip()
            if rest:
                result[key] = Node(_scalar(rest, number), number)
            elif pos < len(rows) and (
                rows[pos][1] > indent or (rows[pos][1] == indent and is_item(rows[pos][2]))
            ):
                result[key] = block(depth + 1)
            else:
                result[key] = Node(None, number)
            lines[key] = number
        if pos < len(rows) and rows[pos][1] > indent:
            raise SyntaxProblem(rows[pos][0], _("unexpected indentation"))
        return Node(result, first, lines)

    if not rows:
        return Node({}, 0)
    if rows[0][1] != 0:
        raise SyntaxProblem(rows[0][0], _("unexpected indentation"))
    top = block(1)
    if pos != len(rows):
        raise SyntaxProblem(rows[pos][0], _("unexpected indentation"))
    return top


def yget(node: Node | None, *keys: str) -> Node | None:
    current = node
    for key in keys:
        if current is None or not isinstance(current.value, dict):
            return None
        current = current.value.get(key)
    return current


def yval(node: Node | None, *keys: str) -> object:
    found = yget(node, *keys)
    return None if found is None else found.value


def yline(node: Node | None, *keys: str) -> int:
    current = node
    line = 0
    for key in keys:
        if current is None or not isinstance(current.value, dict):
            return line
        line = current.lines.get(key, line)
        current = current.value.get(key)
    return line


# ---------------------------------------------------------------- nginx reader


@dataclass
class Directive:
    name: str
    args: list[str]
    line: int


@dataclass
class NgxBlock:
    name: str
    args: list[str]
    line: int
    parent: NgxBlock | None
    items: list[Directive | NgxBlock] = field(default_factory=list)

    def directives(self, name: str | None = None) -> Iterator[Directive]:
        for item in self.items:
            if isinstance(item, Directive) and (name is None or item.name == name):
                yield item

    def blocks(self, name: str | None = None) -> Iterator[NgxBlock]:
        for item in self.items:
            if isinstance(item, NgxBlock) and (name is None or item.name == name):
                yield item

    def walk(self) -> Iterator[NgxBlock]:
        yield self
        for item in self.items:
            if isinstance(item, NgxBlock):
                yield from item.walk()

    def inherited(self, name: str) -> list[Directive]:
        """Directives of this block, or of the nearest parent that has them."""
        block: NgxBlock | None = self
        while block is not None:
            found = list(block.directives(name))
            if found:
                return found
            block = block.parent
        return []


_NGX_TOKEN = re.compile(r"""\s*(?:"([^"]*)"|'([^']*)'|([^\s;"'{}]+)|([{};]))""")


def _without_comment(line: str) -> str:
    out: list[str] = []
    quote = ""
    for ch in line:
        if quote:
            out.append(ch)
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
            out.append(ch)
        elif ch == "#":
            break
        else:
            out.append(ch)
    return "".join(out)


def parse_nginx(text: str) -> NgxBlock:
    tokens: list[tuple[str, int, bool]] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = _without_comment(raw)
        pos = 0
        while pos < len(line):
            if not line[pos:].strip():
                break
            match = _NGX_TOKEN.match(line, pos)
            if not match or match.end() == pos:
                raise SyntaxProblem(number, _("cannot read the nginx syntax here"))
            pos = match.end()
            if match.group(4) is not None:
                tokens.append((match.group(4), number, True))
            else:
                word = next(g for g in match.group(1, 2, 3) if g is not None)
                tokens.append((word, number, False))
    root = NgxBlock("", [], 0, None)
    current = root
    words: list[str] = []
    start = 0
    depth = 0
    for word, number, special in tokens:
        if not special:
            if not words:
                start = number
            words.append(word)
            continue
        if word == ";":
            if not words:
                raise SyntaxProblem(number, _("an empty nginx directive"))
            current.items.append(Directive(words[0], words[1:], start))
            words = []
        elif word == "{":
            if not words:
                raise SyntaxProblem(number, _("an nginx block without a name"))
            depth += 1
            if depth > MAX_DEPTH:
                raise SyntaxProblem(number, _("nested deeper than {n} levels").format(n=MAX_DEPTH))
            new = NgxBlock(words[0], words[1:], start, current)
            current.items.append(new)
            current = new
            words = []
        else:
            if words:
                raise SyntaxProblem(number, _("missing ';' before '}'"))
            if current.parent is None:
                raise SyntaxProblem(number, _("unbalanced '}'"))
            current = current.parent
            depth -= 1
    if words:
        raise SyntaxProblem(start, _("missing ';' at the end"))
    if current is not root:
        raise SyntaxProblem(current.line, _("unbalanced '{'"))
    return root


# ---------------------------------------------------------------- Caddy reader


@dataclass
class CaddyLine:
    words: list[str]
    line: int
    depth: int
    path: tuple[str, ...]  # names of the enclosing blocks, outermost first


BACKTICK = chr(96)


def _caddy_words(line: str) -> list[str]:
    words: list[str] = []
    current = ""
    quote = ""
    started = False
    for ch in line:
        if quote:
            if ch == quote:
                quote = ""
            else:
                current += ch
            continue
        if ch == '"' or ch == BACKTICK:
            quote = ch
            started = True
            continue
        if ch.isspace():
            if started:
                words.append(current)
            current = ""
            started = False
            continue
        current += ch
        started = True
    if started:
        words.append(current)
    return words


def parse_caddy(text: str) -> list[CaddyLine]:
    """Lines of a Caddyfile with their block path; braces on their own or at line ends."""
    result: list[CaddyLine] = []
    stack: list[str] = []
    last = 0
    for number, raw in enumerate(text.splitlines(), start=1):
        last = number
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        while line.startswith("}"):
            if not stack:
                raise SyntaxProblem(number, _("unbalanced '}'"))
            stack.pop()
            line = line[1:].strip()
        if not line:
            continue
        opens = line.endswith("{") and not line.endswith("\\{")
        if opens:
            line = line[:-1].strip()
        words = _caddy_words(line)
        if words:
            result.append(CaddyLine(words, number, len(stack), tuple(stack)))
        if opens:
            stack.append(words[0] if words else "")
            if len(stack) > MAX_DEPTH:
                raise SyntaxProblem(number, _("nested deeper than {n} levels").format(n=MAX_DEPTH))
    if stack:
        raise SyntaxProblem(last, _("unbalanced '{'"))
    return result


# ---------------------------------------------------------------- helpers


def inline_authorization(words: list[str]) -> bool:
    """``header Authorization <value>``, alone or after a matcher name, with a real value."""
    if words and words[0].startswith("@"):
        words = words[1:]
    return (
        len(words) >= 3
        and words[0] == "header"
        and words[1].lower() == "authorization"
        and not is_placeholder(words[2])
    )


def header_password(body: list[CaddyLine]) -> bool:
    """A password per tester compared as a header (no bcrypt): a named matcher imports the
    list from the host, every ``reverse_proxy`` is inside ``handle @name`` and the rest of
    the requests get 401."""
    matchers = {
        c.words[0]
        for i, c in enumerate(body)
        if len(c.words) == 1
        and c.words[0].startswith("@")
        and i + 1 < len(body)
        and body[i + 1].depth > c.depth
        and body[i + 1].words[0] == "import"
        and len(body[i + 1].words) == 2
        and body[i + 1].words[1].startswith("/")
    }
    guarded: set[int] = set()
    for i, c in enumerate(body):
        if c.words[0] == "handle" and len(c.words) == 2 and c.words[1] in matchers:
            for inner in body[i + 1 :]:
                if inner.depth <= c.depth:
                    break
                guarded.add(inner.line)
    proxies = [c for c in body if c.words[0] == "reverse_proxy"]
    refuses = any(c.words[:2] == ["respond", "401"] for c in body)
    return bool(proxies) and refuses and all(c.line in guarded for c in proxies)

TRUE_WORDS = {"true", "1", "yes", "on"}
FALSE_WORDS = {"false", "0", "no", "off"}
PLACEHOLDER_WORDS = re.compile(
    r"replace|change[-_ ]?me|placeholder|example|your[-_]|<[^>]*>|\$|\{\{|^\*+$|^x+$",
    re.IGNORECASE,
)
HASH_RE = re.compile(
    r"\$(?:2[abxy]\$\d\d\$|apr1|1|5\$(?:rounds=\d+\$)?|6\$(?:rounds=\d+\$)?)"
    r"[./A-Za-z0-9]{16,}"
)
PRIVATE_KEY_RE = re.compile(r"-----BEGIN (?:[A-Z0-9]+ ){0,3}PRIVATE KEY-----")
DB_URL_PASSWORD_RE = re.compile(r"\b(?:valkey|redis|rediss)://(?:[^:/@\s]*):([^@/\s]+)@", re.I)
MIN_HSTS_AGE = 15_552_000  # 180 days


def is_placeholder(value: str) -> bool:
    value = value.strip().strip("\"'")
    return value == "" or bool(PLACEHOLDER_WORDS.search(value))


def is_loopback(net: str) -> bool:
    net = net.strip().strip("\"'")
    if net.startswith("[") and net.endswith("]"):
        net = net[1:-1]
    try:
        parsed = ipaddress.ip_network(net, strict=False)
    except ValueError:
        return False
    if parsed.version == 6 and parsed.prefixlen == 128:
        mapped = parsed.network_address.ipv4_mapped  # type: ignore[union-attr]
        if mapped is not None:
            return mapped.is_loopback
    return parsed.is_loopback


_ENV = re.compile(r"""^\s*(?:-\s+)?(?:export\s+)?["']?([A-Z][A-Z0-9_]*)["']?\s*[=:]\s*(.*?)\s*$""")


def env_assignments(text: str) -> Iterator[tuple[int, str, str, bool]]:
    """Yield (line, NAME, value, commented) for NAME=value and NAME: value lines."""
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        commented = stripped.startswith("#")
        if commented:
            stripped = stripped.lstrip("#").strip()
        match = _ENV.match(stripped)
        if not match:
            continue
        value = match.group(2)
        if not (len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'"):
            value = value.split(" #", 1)[0].strip()
        yield number, match.group(1), value.strip().strip("\"'"), commented


# ---------------------------------------------------------------- checks

SETTINGS = "core-config/settings.yml"
LIMITER = "core-config/limiter.toml"
COMPOSE = "compose.yaml"
ENV_EXAMPLE = "env.example"
NGINX_HTTP = "nginx/http-rate-limit.conf"
INSTALL = "vps/install.sh"
GLOBAL_CADDY = "reports/deploy/Caddyfile"
REQUIRED = (SETTINGS, LIMITER, COMPOSE, ENV_EXAMPLE, NGINX_HTTP, "nginx/searxng-site.conf")
SECRET_FILES = re.compile(r"(^|/)(\.env(\..+)?|.*\.(key|pem|p12|pfx)|searxng-users|searxng-testers|.*htpasswd.*)$")
UNIT_SUFFIXES = (".service", ".socket", ".timer")


class Linter:
    def __init__(self, folder: Folder) -> None:
        self.f = folder
        self.sources: dict[str, Source] = {}
        self.settings: Node | None = None
        self.settings_headers: dict[str, str] = {}
        self.nginx_zones: dict[str, int] = {}
        self.testers_limiter_off: int = 0  # line in install.sh that turns the limiter off

    # -- secrets in any text file
    def scan_secrets(self, src: Source) -> None:
        for number, line in enumerate(src.lines(), start=1):
            if HASH_RE.search(line):
                self.f.error(src.rel, number, "secret", _("a password hash is in the repository"))
            if PRIVATE_KEY_RE.search(line):
                self.f.error(
                    src.rel, number, "secret", _("a private key block is in the repository")
                )
            match = DB_URL_PASSWORD_RE.search(line)
            if match and not is_placeholder(match.group(1)):
                self.f.error(
                    src.rel,
                    number,
                    "secret",
                    _("a password ({n} characters) is inside a Valkey/Redis address").format(
                        n=len(match.group(1))
                    ),
                )

    # -- settings.yml
    def check_settings(self, src: Source) -> None:
        try:
            doc = parse_yaml(src.text)
        except SyntaxProblem as err:
            self.f.error(src.rel, err.line, "syntax", err.message)
            return
        if not isinstance(doc.value, dict):
            self.f.error(src.rel, 1, "syntax", _("the top level is not a mapping"))
            return
        self.settings = doc
        if yval(doc, "general", "debug") is True:
            self.f.error(
                src.rel, yline(doc, "general", "debug"), "query-log", _("general.debug is on")
            )
        if yval(doc, "server", "public_instance") is True:
            self.f.warn(
                src.rel,
                yline(doc, "server", "public_instance"),
                "exposure",
                _("server.public_instance is on"),
            )
        secret = yget(doc, "server", "secret_key")
        if secret is None:
            self.f.warn(
                src.rel, 0, "secret", _("server.secret_key is not set; it must come from the host")
            )
        elif secret.value is not None and not is_placeholder(str(secret.value)):
            self.f.error(
                src.rel,
                secret.line,
                "secret",
                _("server.secret_key is not a placeholder ({n} characters)").format(
                    n=len(str(secret.value))
                ),
            )
        for key in ("autocomplete", "favicon_resolver"):
            value = yval(doc, "search", key)
            if value not in (None, ""):
                self.f.error(
                    src.rel,
                    yline(doc, "search", key),
                    "privacy",
                    _("search.{key} sends what people type to a third party").format(key=key),
                )
        headers = yget(doc, "server", "default_http_headers")
        if headers is not None and isinstance(headers.value, dict):
            for name, node in headers.value.items():
                self.settings_headers[name.lower()] = str(node.value or "").lower()
        plugins = yget(doc, "plugins")
        if plugins is not None and isinstance(plugins.value, dict):
            for name, node in plugins.value.items():
                if "self_info" in name and yval(node, "active") is True:
                    self.f.error(
                        src.rel,
                        yline(node, "active") or node.line,
                        "privacy",
                        _("the self_info plugin shows the visitor address"),
                    )
        if yval(doc, "general", "enable_metrics") is True:
            self.f.error(
                src.rel,
                yline(doc, "general", "enable_metrics"),
                "exposure",
                _("general.enable_metrics is on"),
            )
        if yval(doc, "general", "open_metrics") not in (None, ""):
            self.f.warn(
                src.rel,
                yline(doc, "general", "open_metrics"),
                "exposure",
                _("general.open_metrics has a value; /metrics needs a password check"),
            )
        limiter = yget(doc, "server", "limiter")
        if limiter is None or limiter.value is not True:
            self.f.error(
                src.rel,
                limiter.line if limiter else 0,
                "rate-limit",
                _("server.limiter is not true"),
            )
        url = yval(doc, "valkey", "url")
        if url in (None, False, ""):
            self.f.error(
                src.rel,
                yline(doc, "valkey", "url"),
                "rate-limit",
                _("valkey.url is not set; the limiter needs Valkey"),
            )

    def searxng_header(self, name: str, expected: str) -> bool:
        value = self.settings_headers.get(name)
        return value is not None and expected in value

    # -- limiter.toml
    def check_limiter_toml(self, src: Source) -> None:
        try:
            data = tomllib.loads(src.text)
        except (tomllib.TOMLDecodeError, RecursionError) as err:
            self.f.error(src.rel, 0, "syntax", _("cannot read TOML: {err}").format(err=err))
            return
        lines = src.lines()

        def line_of(key: str) -> int:
            for n, line in enumerate(lines, start=1):
                if re.match(rf"\s*{re.escape(key)}\s*=", line):
                    return n
            return 0

        bot = data.get("botdetection", {})
        if not isinstance(bot, dict):
            self.f.error(src.rel, 0, "syntax", _("[botdetection] is not a table"))
            return
        proxies = bot.get("trusted_proxies", [])
        if not isinstance(proxies, list):
            self.f.error(
                src.rel, line_of("trusted_proxies"), "syntax", _("trusted_proxies is not a list")
            )
        else:
            for proxy in proxies:
                if not isinstance(proxy, str) or not is_loopback(proxy):
                    self.f.error(
                        src.rel,
                        line_of("trusted_proxies"),
                        "rate-limit",
                        _(
                            "trusted_proxies has {net}: a client there could choose its "
                            "address with X-Forwarded-For"
                        ).format(net=repr(proxy)),
                    )
        lists = bot.get("ip_lists", {})
        if isinstance(lists, dict) and lists.get("pass_searxng_org") is True:
            self.f.warn(
                src.rel,
                line_of("pass_searxng_org"),
                "rate-limit",
                _("pass_searxng_org lets outside scanners skip the limiter"),
            )

    # -- compose and env
    def check_env_like(self, src: Source, *, compose: bool) -> None:
        seen: set[str] = set()
        for number, name, value, commented in env_assignments(src.text):
            low = value.lower()
            if name == "GRANIAN_LOG_ACCESS_ENABLED" and low in TRUE_WORDS:
                self.f.error(
                    src.rel,
                    number,
                    "query-log",
                    _("GRANIAN_LOG_ACCESS_ENABLED turns the access log on"),
                )
            if name == "SEARXNG_DEBUG" and low in TRUE_WORDS:
                self.f.error(src.rel, number, "query-log", _("SEARXNG_DEBUG is on"))
            if name == "SEARXNG_LIMITER" and low in FALSE_WORDS and not commented:
                self.f.error(
                    src.rel, number, "rate-limit", _("SEARXNG_LIMITER turns the limiter off")
                )
            if name == "SEARXNG_SECRET" and not is_placeholder(value):
                self.f.error(
                    src.rel,
                    number,
                    "secret",
                    _("SEARXNG_SECRET has a value ({n} characters) in the repository").format(
                        n=len(value)
                    ),
                )
            if name == "SEARXNG_PUBLIC_INSTANCE" and low in TRUE_WORDS:
                self.f.warn(src.rel, number, "exposure", _("SEARXNG_PUBLIC_INSTANCE is on"))
            if not commented:
                seen.add(name)
        if compose:
            if "GRANIAN_LOG_ACCESS_ENABLED" not in seen:
                self.f.warn(
                    src.rel,
                    0,
                    "query-log",
                    _("GRANIAN_LOG_ACCESS_ENABLED is not set explicitly to false"),
                )
            self.check_compose_ports(src)

    def check_compose_ports(self, src: Source) -> None:
        try:
            doc = parse_yaml(src.text)
        except SyntaxProblem as err:
            self.f.error(src.rel, err.line, "syntax", err.message)
            return
        services = yget(doc, "services")
        if services is None or not isinstance(services.value, dict):
            return
        for name, service in services.value.items():
            ports = yget(service, "ports")
            if ports is None or not isinstance(ports.value, list):
                continue
            for item in ports.value:
                if isinstance(item.value, dict):
                    host = item.value.get("host_ip")
                    published = item.value.get("published")
                    text = f"{host.value if host else ''}:{published.value if published else ''}"
                else:
                    text = str(item.value)
                parts = text.split(":")
                host_ip = parts[0].strip("[]") if len(parts) == 3 else ""
                if "valkey" in name.lower() or "redis" in name.lower():
                    self.f.error(
                        src.rel,
                        item.line,
                        "exposure",
                        _("the Valkey/Redis service publishes a port"),
                    )
                elif not host_ip or not is_loopback(host_ip):
                    self.f.error(
                        src.rel,
                        item.line,
                        "exposure",
                        _("port {port} is published outside the loopback address").format(
                            port=text
                        ),
                    )

    # -- nginx
    def add_zone(self, src: Source, d: Directive) -> None:
        zone = ""
        rate = ""
        for arg in d.args:
            if arg.startswith("zone="):
                zone = arg[5:].split(":", 1)[0]
            if arg.startswith("rate="):
                rate = arg[5:]
        key = d.args[0] if d.args else ""
        if not zone or not rate or not key.startswith("$"):
            self.f.error(
                src.rel, d.line, "rate-limit", _("limit_req_zone needs a key, zone= and rate=")
            )
            return
        if not re.fullmatch(r"\d+r/[sm]", rate):
            self.f.error(
                src.rel,
                d.line,
                "rate-limit",
                _("limit_req_zone rate {rate} is not Nr/s or Nr/m").format(rate=rate),
            )
            return
        self.nginx_zones[zone] = d.line

    def check_nginx_http(self, src: Source) -> None:
        try:
            root = parse_nginx(src.text)
        except SyntaxProblem as err:
            self.f.error(src.rel, err.line, "syntax", err.message)
            return
        zones = 0
        for block in root.walk():
            for d in block.directives("limit_req_zone"):
                self.add_zone(src, d)
                zones += 1
            for d in block.directives("access_log"):
                if d.args[:1] != ["off"]:
                    self.f.error(src.rel, d.line, "query-log", _("access_log is not off"))
        if not zones:
            self.f.error(src.rel, 0, "rate-limit", _("no limit_req_zone is defined"))

    @staticmethod
    def _returns(block: NgxBlock) -> list[Directive]:
        found = list(block.directives("return"))
        for item in block.items:
            if isinstance(item, NgxBlock) and item.name == "if":
                found.extend(item.directives("return"))
        return found

    def check_nginx_site(self, src: Source) -> None:
        try:
            root = parse_nginx(src.text)
        except SyntaxProblem as err:
            self.f.error(src.rel, err.line, "syntax", err.message)
            return
        for block in root.walk():
            for d in block.directives("limit_req_zone"):
                self.add_zone(src, d)
        servers = [b for b in root.walk() if b.name == "server"]
        if not servers:
            self.f.error(src.rel, 0, "syntax", _("no server block"))
            return
        for server in servers:
            listens = [a for d in server.directives("listen") for a in d.args]
            tls = "ssl" in listens or any(a.split(":")[-1] == "443" for a in listens)
            # logs: every access_log in the server must be "off", and the server
            # itself must say so (a location inherits from its server).
            server_logs_off = any(d.args[:1] == ["off"] for d in server.directives("access_log"))
            for block in server.walk():
                for d in block.directives("access_log"):
                    if d.args[:1] != ["off"]:
                        self.f.error(
                            src.rel,
                            d.line,
                            "query-log",
                            _("access_log is not off: it writes requests"),
                        )
                if block is not server and block.name == "location" and server_logs_off:
                    logs = block.inherited("access_log")
                    if not logs or logs[0].args[:1] != ["off"]:
                        self.f.error(
                            src.rel,
                            block.line,
                            "query-log",
                            _("this location has no access_log off"),
                        )
            if not server_logs_off:
                self.f.error(
                    src.rel,
                    server.line,
                    "query-log",
                    _(
                        "the server block has no "
                        "access_log off; nginx logs every request by default"
                    ),
                )
            tokens = server.inherited("server_tokens")
            if not tokens or tokens[0].args[:1] != ["off"]:
                self.f.error(src.rel, server.line, "headers", _("server_tokens off is missing"))
            proxied = [b for b in server.walk() if list(b.directives("proxy_pass"))]
            refused = any(d.args[:1] == ["403"] for d in self._returns(server))
            auth = [d for d in server.inherited("auth_basic") if d.args[:1] != ["off"]]
            if proxied and not refused and not auth:
                self.f.warn(
                    src.rel,
                    server.line,
                    "exposure",
                    _("the site neither refuses untrusted clients nor asks for a password"),
                )
            for loc in proxied:
                zones = [
                    arg[5:]
                    for d in loc.inherited("limit_req")
                    for arg in d.args
                    if arg.startswith("zone=")
                ]
                if not zones:
                    self.f.error(
                        src.rel, loc.line, "rate-limit", _("the proxied location has no limit_req")
                    )
                for zone in zones:
                    if zone not in self.nginx_zones:
                        self.f.error(
                            src.rel,
                            loc.line,
                            "rate-limit",
                            _("limit_req uses zone {zone}, which no limit_req_zone defines").format(
                                zone=zone
                            ),
                        )
                for d in loc.directives("proxy_set_header"):
                    if (
                        len(d.args) >= 2
                        and d.args[0].lower() == "x-forwarded-for"
                        and "$proxy_add_x_forwarded_for" in d.args[1]
                    ):
                        self.f.error(
                            src.rel,
                            d.line,
                            "rate-limit",
                            _("a client-supplied X-Forwarded-For is passed on"),
                        )
                hidden = [d.args[0].lower() for d in loc.directives("proxy_hide_header") if d.args]
                if "server" not in hidden:
                    self.f.warn(
                        src.rel, loc.line, "headers", _("proxy_hide_header Server is missing")
                    )
                if tls:
                    added: dict[str, str] = {}
                    removed: list[str] = []
                    block: NgxBlock | None = loc
                    while block is not None:
                        for d in block.directives("add_header"):
                            if d.args:
                                added.setdefault(d.args[0].lower(), " ".join(d.args[1:]).lower())
                        for d in block.directives("proxy_hide_header"):
                            if d.args:
                                removed.append(d.args[0].lower())
                        block = block.parent
                    self.header_rules(src.rel, loc.line, added, removed, proxy="nginx")
            # metrics endpoints closed
            closed = {
                " ".join(b.args)
                for b in server.blocks("location")
                if any(d.args[:1] == ["404"] for d in b.directives("return"))
            }
            for path in ("/metrics", "/stats"):
                if proxied and not any(path in c for c in closed):
                    self.f.warn(
                        src.rel,
                        server.line,
                        "exposure",
                        _("{path} is not closed with 404 in this server").format(path=path),
                    )

    def header_rules(
        self, rel: str, line: int, added: dict[str, str], removed: list[str], *, proxy: str
    ) -> None:
        hsts = added.get("strict-transport-security")
        if hsts is None or "strict-transport-security" in removed:
            self.f.error(
                rel, line, "headers", _("Strict-Transport-Security is not set on the TLS site")
            )
        else:
            match = re.search(r"max-age\s*=\s*(\d+)", hsts)
            if not match or int(match.group(1)) < MIN_HSTS_AGE:
                self.f.error(
                    rel,
                    line,
                    "headers",
                    _("Strict-Transport-Security max-age is shorter than 180 days"),
                )
        for name, expected in (
            ("referrer-policy", "no-referrer"),
            ("x-content-type-options", "nosniff"),
        ):
            value = added.get(name)
            if name in removed or value is None or expected not in value:
                if self.searxng_header(name, expected) and name not in removed:
                    self.f.warn(
                        rel,
                        line,
                        "headers",
                        _("{name} is not set by {proxy}; only SearXNG sends it").format(
                            name=name, proxy=proxy
                        ),
                    )
                else:
                    self.f.error(
                        rel,
                        line,
                        "headers",
                        _("{name}: {expected} is not set").format(name=name, expected=expected),
                    )
        if "content-security-policy" not in added:
            self.f.warn(rel, line, "headers", _("Content-Security-Policy is not set"))

    # -- install.sh (testers): read before the Caddy site
    def check_install(self, src: Source) -> None:
        for number, line in enumerate(src.lines(), start=1):
            if line.lstrip().startswith("#"):
                continue
            if re.search(r"limiter:.*\bfalse\b", line) or re.search(
                r"SEARXNG_LIMITER\s*[=:]\s*[\"']?(false|0|off)\b", line, re.IGNORECASE
            ):
                self.testers_limiter_off = number
        for number, name, value, commented in env_assignments(src.text):
            if (
                name == "SEARXNG_SECRET"
                and not commented
                and not is_placeholder(value)
                and "$(" not in value
                and BACKTICK not in value
            ):
                self.f.error(
                    src.rel,
                    number,
                    "secret",
                    _("SEARXNG_SECRET is a literal ({n} characters)").format(n=len(value)),
                )

    # -- Caddy (testers)
    def check_caddy(self, src: Source) -> None:
        try:
            lines = parse_caddy(src.text)
        except SyntaxProblem as err:
            self.f.error(src.rel, err.line, "syntax", err.message)
            return
        site_starts = [
            i
            for i, c in enumerate(lines)
            if c.depth == 0 and i + 1 < len(lines) and lines[i + 1].depth >= 1
        ]
        if not site_starts:
            self.f.error(src.rel, 0, "syntax", _("no site block"))
            return
        for c in lines:
            if c.path == ("",) and c.words[:1] == ["log"]:
                self.f.warn(src.rel, c.line, "query-log", _("a global log block in the site file"))
        for n, start in enumerate(site_starts):
            site = lines[start]
            end = site_starts[n + 1] if n + 1 < len(site_starts) else len(lines)
            body = [c for c in lines[start + 1 : end] if c.depth >= 1]
            address = site.words[0] if site.words else ""
            tls = not address.startswith("http://") and not address.startswith(":80")
            for c in body:
                if c.words[:1] == ["log"]:
                    self.f.error(
                        src.rel,
                        c.line,
                        "query-log",
                        _("a log directive turns the Caddy access log on"),
                    )
            header_blocks = [c for c in body if c.depth == 1 and c.words[:1] == ["header"]]
            added: dict[str, str] = {}
            removed: list[str] = []
            for hb in header_blocks:
                if len(hb.words) >= 2 and not hb.words[1].startswith("/"):
                    self.header_word(hb.words[1:], added, removed)
            for c in body:
                if len(c.path) >= 2 and c.path[1] == "header" and c.words:
                    self.header_word(c.words, added, removed)
            if "server" not in removed:
                self.f.error(
                    src.rel, site.line, "headers", _("-Server is missing: Caddy may show Server")
                )
            if tls:
                self.header_rules(src.rel, site.line, added, removed, proxy="Caddy")
            auth = [c for c in body if c.words and c.words[0] in ("basicauth", "basic_auth")]
            for c in body:
                if inline_authorization(c.words):
                    self.f.error(
                        src.rel,
                        c.line,
                        "secret",
                        _("basic-auth credentials are written inline; import them from the host"),
                    )
            for c in body:
                if (
                    c.path
                    and c.path[-1] in ("basicauth", "basic_auth")
                    and len(c.words) >= 2
                    and c.words[0] != "import"
                ):
                    self.f.error(
                        src.rel,
                        c.line,
                        "secret",
                        _("basic-auth credentials are written inline; import them from the host"),
                    )
            if not auth and not header_password(body):
                self.f.warn(
                    src.rel, site.line, "exposure", _("the testers' site asks for no password")
                )
            for c in body:
                if (
                    len(c.words) >= 3
                    and c.words[0] == "header_up"
                    and c.words[1].lower() in ("x-forwarded-for", "x-real-ip")
                    and not is_loopback(c.words[2])
                ):
                    self.f.error(
                        src.rel,
                        c.line,
                        "privacy",
                        _("{name} passes the client address to SearXNG").format(name=c.words[1]),
                    )
            limited = any(
                c.words and c.words[0] in ("rate_limit", "rate_limit_custom") for c in body
            )
            if not limited:
                if self.testers_limiter_off:
                    self.f.error(
                        src.rel,
                        site.line,
                        "rate-limit",
                        _(
                            "no rate limit: the site has none and {install}:{line} turns the "
                            "SearXNG limiter off"
                        ).format(install=INSTALL, line=self.testers_limiter_off),
                    )
                else:
                    self.f.warn(
                        src.rel,
                        site.line,
                        "rate-limit",
                        _("the site has no rate limit; it relies on the SearXNG limiter"),
                    )

    @staticmethod
    def header_word(words: list[str], added: dict[str, str], removed: list[str]) -> None:
        first = words[0]
        if len(words) == 1 and first.startswith("-") and len(first) > 1:
            removed.append(first[1:].lower())
        elif len(words) >= 2 and first[:1] in ("+", "-", "?"):
            if first[0] == "-":
                removed.append(first[1:].lower())
            else:
                added[first[1:].lower()] = " ".join(words[1:]).lower()
        elif len(words) >= 2 and not first.startswith(">"):
            added[first.lower()] = " ".join(words[1:]).lower()

    # -- systemd units: read only
    def check_unit(self, src: Source) -> None:
        testers = src.rel.startswith("vps/")
        granian_off = False
        joined: list[tuple[int, str]] = []
        pending = ""
        start_line = 0
        for number, raw in enumerate(src.lines(), start=1):
            piece = raw.strip()
            if not pending:
                start_line = number
            if piece.endswith("\\"):
                pending += piece[:-1] + " "
                continue
            joined.append((start_line, pending + piece))
            pending = ""
        if pending:
            joined.append((start_line, pending))
        for number, line in joined:
            if not line.startswith(("ExecStart", "Environment")):
                continue
            if re.search(r"GRANIAN_LOG_ACCESS_ENABLED\s*=\s*[\"']?(true|1|yes|on)\b", line, re.I):
                self.f.error(
                    src.rel,
                    number,
                    "query-log",
                    _("GRANIAN_LOG_ACCESS_ENABLED turns the access log on"),
                )
            if re.search(r"GRANIAN_LOG_ACCESS_ENABLED\s*=\s*[\"']?(false|0|no|off)\b", line, re.I):
                granian_off = True
            if re.search(r"SEARXNG_DEBUG\s*=\s*[\"']?(true|1|yes|on)\b", line, re.I):
                self.f.error(src.rel, number, "query-log", _("SEARXNG_DEBUG is on"))
            if re.search(r"SEARXNG_LIMITER\s*=\s*[\"']?(false|0|no|off)\b", line, re.I):
                self.f.error(
                    src.rel, number, "rate-limit", _("SEARXNG_LIMITER turns the limiter off")
                )
            match = re.search(r"SEARXNG_SECRET=([^\s\"']+)", line)
            if match and not is_placeholder(match.group(1)):
                self.f.error(
                    src.rel,
                    number,
                    "secret",
                    _("SEARXNG_SECRET is written in the unit ({n} characters)").format(
                        n=len(match.group(1))
                    ),
                )
            for port in re.findall(r"(?:^|\s)-p\s+(\S+)", line):
                parts = port.split(":")
                if len(parts) < 3 or not is_loopback(parts[0]):
                    self.f.error(
                        src.rel,
                        number,
                        "exposure",
                        _("port {port} is published outside the loopback address").format(
                            port=port
                        ),
                    )
        if testers and "podman run" in src.text and not granian_off:
            self.f.error(
                src.rel,
                0,
                "query-log",
                _("the container is started without GRANIAN_LOG_ACCESS_ENABLED=false"),
            )

    # -- global Caddy log filter (reports/deploy/Caddyfile)
    def check_global_caddy(self, path: Path, rel: str) -> None:
        try:
            if path.is_symlink():
                self.f.error(rel, 0, "symlink", _("a symbolic link is not followed"))
                return
            if path.stat().st_size > MAX_FILE_BYTES:
                raise InputError(
                    _("{path}: larger than {n} bytes").format(path=rel, n=MAX_FILE_BYTES)
                )
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as err:
            raise InputError(f"{rel}: {err}") from err
        try:
            lines = parse_caddy(text)
        except SyntaxProblem as err:
            self.f.error(rel, err.line, "syntax", err.message)
            return
        drops = False
        for c in lines:
            if not c.path or c.path[0] != "":
                continue  # only the global options block
            if c.words[:2] == ["delete", "q"] and any(
                p == "query" or p.endswith(">uri") for p in c.path
            ):
                drops = True
            if c.words[:1] == ["delete"] and "query" in c.words[1:]:
                drops = True
            if "query" in c.path and c.words[:1] == ["delete"] and len(c.words) == 1:
                drops = True
        if not drops:
            self.f.error(
                rel,
                0,
                "query-log",
                _(
                    "the global Caddy log does not drop the search query "
                    "(request>uri query delete q)"
                ),
            )


def tracked_files(root: Path) -> set[str] | None:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            errors="surrogateescape",
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return {p for p in out.split("\0") if p}


def check_folder(root: Path) -> tuple[list[Finding], int]:
    folder = Folder(root)
    files = folder.list_files()
    linter = Linter(folder)
    present = set(files)
    for rel in REQUIRED:
        if rel not in present:
            folder.error(rel, 0, "missing", _("a required template is missing"))
    git_root: Path | None = None
    for parent in (root, *root.parents):
        if (parent / ".git").exists():
            git_root = parent
            break
    # The global Caddyfile sits next to infra/ in the repository layout, also in
    # a copy that is not a git checkout.
    layout_root: Path | None = git_root
    if root.parent.name == "infra" and (root.parent.parent / "reports").is_dir():
        layout_root = root.parent.parent
    tracked = tracked_files(git_root) if git_root is not None else None
    for rel in files:
        if SECRET_FILES.search(rel):
            repo_rel = ""
            if git_root is not None:
                try:
                    repo_rel = (root.resolve().relative_to(git_root.resolve()) / rel).as_posix()
                except ValueError:
                    repo_rel = ""
            if tracked is not None and repo_rel and repo_rel in tracked:
                folder.error(rel, 0, "secret", _("a secret or key file is tracked by git"))
            else:
                folder.warn(rel, 0, "secret", _("a secret or key file lies in the folder"))
            continue
        src = folder.read(rel)
        if src is None:
            continue
        linter.sources[rel] = src
        linter.scan_secrets(src)
    s = linter.sources
    if SETTINGS in s:
        linter.check_settings(s[SETTINGS])
    if LIMITER in s:
        linter.check_limiter_toml(s[LIMITER])
    if COMPOSE in s:
        linter.check_env_like(s[COMPOSE], compose=True)
    if ENV_EXAMPLE in s:
        linter.check_env_like(s[ENV_EXAMPLE], compose=False)
    if NGINX_HTTP in s:
        linter.check_nginx_http(s[NGINX_HTTP])
    for rel in sorted(s):
        if rel.startswith("nginx/") and rel.endswith(".conf") and rel != NGINX_HTTP:
            linter.check_nginx_site(s[rel])
    for rel in sorted(s):
        if rel.endswith(UNIT_SUFFIXES) and rel.split("/", 1)[0] in ("systemd", "vps"):
            linter.check_unit(s[rel])
    if INSTALL in s:
        linter.check_install(s[INSTALL])
    caddy_sites = [rel for rel in sorted(s) if rel.endswith(".caddy")]
    for rel in caddy_sites:
        linter.check_caddy(s[rel])
    if caddy_sites and layout_root is not None:
        caddyfile = layout_root / GLOBAL_CADDY
        if caddyfile.exists():
            linter.check_global_caddy(caddyfile, GLOBAL_CADDY)
        else:
            folder.warn(
                GLOBAL_CADDY,
                0,
                "query-log",
                _("not found: the global Caddy log filter cannot be checked"),
            )
    return folder.findings, folder.files_read


USAGE = "usage: VILNA_CHECK_SEARXNG=1 python3 tools/check_searxng.py [--enable] [--strict] [DIR]"


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["-h"], ["--help"]):
        print(__doc__.strip().splitlines()[0] if __doc__ else "")
        print(USAGE)
        return 0
    enable = os.environ.get(ENABLE_ENV) == "1"
    strict = False
    rest: list[str] = []
    for arg in args:
        if arg == "--enable":
            enable = True
        elif arg == "--strict":
            strict = True
        elif arg.startswith("-"):
            print(USAGE, file=sys.stderr)
            return 2
        else:
            rest.append(arg)
    if len(rest) > 1:
        print(USAGE, file=sys.stderr)
        return 2
    if not enable:
        print(
            _("check_searxng is off: set {env}=1 or pass --enable").format(env=ENABLE_ENV),
            file=sys.stderr,
        )
        return 2
    if rest:
        given = rest[0]
        if "\0" in given:
            print(_("a folder name cannot hold a NUL byte"), file=sys.stderr)
            return 2
        if ".." in Path(given).parts:
            print(_("the folder path must not contain '..'"), file=sys.stderr)
            return 2
        root = Path(given)
    else:
        root = ROOT / DEFAULT_DIR
    try:
        linked, folder = root.is_symlink(), root.is_dir()
    except OSError as err:
        print(f"{_('cannot check')}: {err.strerror}", file=sys.stderr)
        return 2
    if linked:
        print(_("{path}: the folder is a symbolic link").format(path=root), file=sys.stderr)
        return 2
    if not folder:
        print(_("{path}: not a folder").format(path=root), file=sys.stderr)
        return 2
    try:
        findings, count = check_folder(root)
    except InputError as err:
        print(f"{_('cannot check')}: {err}", file=sys.stderr)
        return 2
    except RecursionError:
        print(f"{_('cannot check')}: {_('input nested too deeply')}", file=sys.stderr)
        return 2
    findings.sort(key=lambda f: (f.path, f.line, f.rule, f.message))
    for finding in findings:
        print(finding, file=sys.stderr)
    errors = sum(not f.warning for f in findings)
    warnings = len(findings) - errors
    print(
        _("{n} files checked in {path}: {e} errors, {w} warnings").format(
            n=count, path=root.as_posix(), e=errors, w=warnings
        )
    )
    if errors or (strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
