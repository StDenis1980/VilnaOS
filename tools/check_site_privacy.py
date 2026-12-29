#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that the pages of site/ load nothing from third-party hosts and use no cookies or trackers.

The site promises "No cookies, analytics, counters, ads, embedded videos or
social buttons" (site/public/privacy/). This check reads the HTML, CSS, SVG
and JavaScript files under site/ (site/public and the templates in site/src)
and the response headers in site/public/_headers, and reports:

- third-party-resource: the browser would load something from another host:
  <script src>, <link href> with a loading rel (stylesheet, icon, preload,
  prefetch, preconnect, dns-prefetch, modulepreload, manifest, ...),
  <img>/<source>/<input> src or srcset, <iframe>, <frame>, <video>, <audio>,
  <track>, poster, <object data>, <embed>, <image>, <use>, a CSS url() or
  @import, an SVG href/xlink:href that is not a link, an xml-stylesheet, a
  <base href> on another host, a <meta refresh> to another host, a
  protocol-relative //host address, or a URL in JavaScript (fetch,
  XMLHttpRequest, sendBeacon, WebSocket, EventSource, Worker, importScripts,
  import, .src = ...);
- third-party-form: a <form action> or formaction sends data to another host;
- third-party-ping: an <a ping> or <area ping> sends a request to another host;
- cookie: document.cookie, a cookieStore call, a Set-Cookie header in
  _headers or a deploy config, or <meta http-equiv="set-cookie">;
- client-storage: localStorage, sessionStorage, indexedDB or Cache Storage;
- tracker: a known analytics, advertising, session-recording or
  fingerprinting snippet or host (Google Analytics / Tag Manager, Plausible,
  Matomo, Meta Pixel, Clarity, Hotjar, Mixpanel, Segment, Sentry, Cloudflare
  Web Analytics, PostHog, Amplitude, Intercom, Yandex Metrica, and others);
- inline-script: a <script> that the browser runs (the site's policy allows
  no script at all; only inline <script type="application/ld+json"> data is
  accepted, and it is still searched for tracker hosts and cookies);
- inline-handler: an on* event attribute, or a javascript: URL.

Plain links (<a href>, <area href>, <link rel="canonical">, rel="alternate")
to other sites are navigation, not loads, and are not reported. The site's
own host vilnaos.com and its subdomains (for example reports.vilnaos.com,
where the feedback form is sent) are first-party; --first-party adds hosts.

Documented exceptions live in a TOML file (default:
tools/site_privacy_allow.toml, optional; --allow FILE chooses another).
Each [[allow]] entry names a host, a URL or a rule, a non-empty reason, and
optionally a file path and an expiry date:

    [[allow]]
    host = "fonts.example.org"
    reason = "why this is acceptable"
    expires = 2027-06-30

A malformed entry, an empty reason or an expired entry is an error (exit
code 1), and so is an entry that matches nothing any more.

Only regular files inside the repository are read; a symbolic link, a
folder, a FIFO or other special file, a file that is not UTF-8, a file with
NUL bytes, a file above the size limit, or HTML/SVG nested deeper than the
depth limit cannot be checked (exit code 2). Nothing is written and nothing
is read from the network.

The check is off unless VILNA_CHECK_SITE_PRIVACY=1 is set or --enable is
given; without it the exit code is 2.

Run: VILNA_CHECK_SITE_PRIVACY=1 python3 tools/check_site_privacy.py [--json]
Exit code: 0 clean, 1 privacy problem or bad exception, 2 wrong call,
switched off, or an input that cannot be checked.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import os
import re
import stat
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
ENABLE_ENV = "VILNA_CHECK_SITE_PRIVACY"

MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_ALLOW_BYTES = 256 * 1024
MAX_FILES = 5000
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_DEPTH = 100
MAX_FINDINGS = 2000
MAX_ALLOW_ENTRIES = 500
MAX_TEXT = 160
MAX_WALK_DEPTH = 40

SITE_DIR = "site"
DEFAULT_ALLOW = "tools/site_privacy_allow.toml"
DEFAULT_FIRST_PARTY = ("vilnaos.com",)

HTML_SUFFIXES = (".html", ".htm", ".xhtml")
CSS_SUFFIXES = (".css",)
SVG_SUFFIXES = (".svg",)
JS_SUFFIXES = (".js", ".mjs")
HEADER_NAMES = ("_headers",)
CONFIG_SUFFIXES = (".caddy", ".conf", ".yml", ".yaml", ".toml", ".json", ".nginx")

RULES = (
    "third-party-resource",
    "third-party-form",
    "third-party-ping",
    "cookie",
    "client-storage",
    "tracker",
    "inline-script",
    "inline-handler",
)


class InputError(Exception):
    """The input cannot be checked (exit code 2)."""


class UsageError(Exception):
    """The call is wrong (exit code 2)."""


@dataclass
class Finding:
    path: str
    line: int
    rule: str
    message: str
    host: str = ""
    url: str = ""

    def render(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: {self.rule}: {self.message}"


@dataclass
class Allowance:
    index: int
    host: str = ""
    url: str = ""
    rule: str = ""
    path: str = ""
    reason: str = ""
    expires: datetime.date | None = None
    used: bool = False

    def label(self) -> str:
        return f"allow entry {self.index}"


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    truncated: bool = False

    def add(
        self, path: str, line: int, rule: str, message: str, host: str = "", url: str = ""
    ) -> None:
        if len(self.findings) >= MAX_FINDINGS:
            self.truncated = True
            return
        self.findings.append(Finding(path, line, rule, message, host, url))


def short(text: str) -> str:
    text = "".join(ch if ch.isprintable() else "?" for ch in text)
    text = " ".join(text.split())
    if len(text) > MAX_TEXT:
        text = text[: MAX_TEXT - 3] + "..."
    return text


# ------------------------------------------------------------------------------ reading


def check_rel(rel: str) -> None:
    if not rel or "\x00" in rel or os.path.isabs(rel) or rel.startswith(("/", "\\")):
        raise UsageError(f"{short(rel)!r}: path must be relative and inside the repository")
    parts = rel.replace("\\", "/").split("/")
    if ".." in parts or (len(rel) > 1 and rel[1] == ":"):
        raise UsageError(f"{short(rel)!r}: path must be relative and inside the repository")


def lstat_inside(root: Path, rel: str, missing_ok: bool = False) -> os.stat_result | None:
    """lstat root/rel without following symbolic links on the way."""
    parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
    current = root
    info: os.stat_result | None = None
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            if missing_ok:
                return None
            raise InputError(f"{rel}: missing") from None
        except OSError as err:
            raise InputError(f"{rel}: cannot read ({err.strerror or err})") from None
        if stat.S_ISLNK(info.st_mode):
            raise InputError(f"{rel}: symbolic link, not followed")
        if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise InputError(f"{rel}: a parent is not a folder")
    if info is None:
        try:
            info = os.lstat(root)
        except OSError as err:
            raise InputError(f"{rel}: cannot read ({err.strerror or err})") from None
    return info


def decode_text(rel: str, data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if b"\x00" in data:
        raise InputError(f"{rel}: NUL byte in the file")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        line = data[: err.start].count(b"\n") + 1
        raise InputError(f"{rel}:{line}: not valid UTF-8") from None


def read_regular(root: Path, rel: str, limit: int = MAX_FILE_BYTES) -> str:
    """Read root/rel as UTF-8; refuse links, folders, FIFOs, big and non-UTF-8 files."""
    info = lstat_inside(root, rel)
    assert info is not None
    if not stat.S_ISREG(info.st_mode):
        raise InputError(f"{rel}: not a regular file")
    if info.st_size > limit:
        raise InputError(f"{rel}: larger than {limit} bytes")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(root / rel, flags)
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
    return decode_text(rel, b"".join(chunks))


def kind_of(rel: str) -> str:
    name = rel.rsplit("/", 1)[-1].lower()
    if name in HEADER_NAMES:
        return "headers"
    if name.endswith(HTML_SUFFIXES):
        return "html"
    if name.endswith(CSS_SUFFIXES):
        return "css"
    if name.endswith(SVG_SUFFIXES):
        return "svg"
    if name.endswith(JS_SUFFIXES):
        return "js"
    if rel.startswith(SITE_DIR + "/deploy/") and name.endswith(CONFIG_SUFFIXES):
        return "headers"
    if name == "caddyfile":
        return "headers"
    return ""


def walk_site(root: Path) -> list[str]:
    """Every file under site/ that the check reads, as sorted relative paths."""
    info = lstat_inside(root, SITE_DIR, missing_ok=True)
    if info is None:
        raise InputError(f"{SITE_DIR}/: missing")
    if not stat.S_ISDIR(info.st_mode):
        raise InputError(f"{SITE_DIR}/: not a folder")
    found: list[str] = []
    stack: list[tuple[str, int]] = [(SITE_DIR, 0)]
    seen = 0
    while stack:
        rel_dir, depth = stack.pop()
        if depth > MAX_WALK_DEPTH:
            raise InputError(f"{rel_dir}: folders nested deeper than {MAX_WALK_DEPTH}")
        try:
            with os.scandir(root / rel_dir) as entries:
                listing = sorted(entries, key=lambda e: e.name)
        except OSError as err:
            raise InputError(f"{rel_dir}: cannot list ({err.strerror or err})") from None
        for entry in listing:
            rel = f"{rel_dir}/{entry.name}"
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as err:
                raise InputError(f"{short(rel)}: cannot read ({err.strerror or err})") from None
            if stat.S_ISLNK(st.st_mode):
                raise InputError(f"{short(rel)}: symbolic link, not followed")
            if stat.S_ISDIR(st.st_mode):
                if kind_of(rel):
                    raise InputError(f"{short(rel)}: a folder where a file is expected")
                stack.append((rel, depth + 1))
                continue
            seen += 1
            if seen > MAX_FILES:
                raise InputError(f"{SITE_DIR}/: more than {MAX_FILES} files")
            if not stat.S_ISREG(st.st_mode):
                if kind_of(rel):
                    raise InputError(f"{short(rel)}: not a regular file")
                continue
            if kind_of(rel):
                found.append(rel)
    return sorted(found)


# ------------------------------------------------------------------------------ URLs

# Characters browsers drop from URLs before reading them.
URL_NOISE = re.compile("[\x00-\x20\x7f\u00a0\u200b-\u200f\u2028\u2029\ufeff]+")
SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):")
LOCAL_SCHEMES = frozenset({"data", "blob", "about", "mailto", "tel", "sms", "callto"})


def clean_url(url: str) -> str:
    return URL_NOISE.sub("", url).replace("\\", "/")


def url_host(url: str) -> tuple[str, str]:
    """(kind, host) of a URL.

    kind is "local" (relative, fragment, data:, mailto: ...), "host" (an
    absolute or protocol-relative URL with a host), "script" (javascript:)
    or "other" (another scheme, such as ftp: or file:).
    """
    value = clean_url(url)
    if not value or value.startswith("#"):
        return "local", ""
    if value.startswith("//"):
        rest = value[2:]
    else:
        match = SCHEME_RE.match(value)
        if not match:
            return "local", ""
        scheme = match.group(1).lower()
        if scheme in LOCAL_SCHEMES:
            return "local", ""
        if scheme in ("javascript", "vbscript"):
            return "script", ""
        after = value[match.end() :]
        if scheme in ("http", "https", "ws", "wss", "ftp"):
            if not after.startswith("//"):
                # "https:example.org/x" is read as a path by browsers.
                return "local", ""
            rest = after[2:]
        else:
            return "other", scheme
    authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
    if "@" in authority:
        authority = authority.rsplit("@", 1)[1]
    if authority.startswith("["):
        host = authority.split("]", 1)[0] + "]"
    else:
        host = authority.split(":", 1)[0]
    host = host.lower().rstrip(".")
    if host and not host.startswith("["):
        with contextlib.suppress(UnicodeError):
            host = host.encode("idna").decode("ascii")
    if not host:
        return "local", ""
    return "host", host


def is_first_party(host: str, first_party: Sequence[str]) -> bool:
    return any(host == base or host.endswith("." + base) for base in first_party)


def srcset_urls(value: str) -> list[str]:
    urls: list[str] = []
    for candidate in value.split(","):
        candidate = candidate.strip()
        if candidate:
            urls.append(candidate.split()[0])
    return urls


# ------------------------------------------------------------------------------ trackers

TRACKER_HOSTS: tuple[tuple[str, str], ...] = (
    ("google-analytics.com", "Google Analytics"),
    ("googletagmanager.com", "Google Tag Manager"),
    ("googletagservices.com", "Google ads"),
    ("googleadservices.com", "Google ads"),
    ("googlesyndication.com", "Google ads"),
    ("doubleclick.net", "Google ads"),
    ("plausible.io", "Plausible"),
    ("matomo.cloud", "Matomo"),
    ("connect.facebook.net", "Meta Pixel"),
    ("facebook.com/tr", "Meta Pixel"),
    ("clarity.ms", "Microsoft Clarity"),
    ("hotjar.com", "Hotjar"),
    ("hotjar.io", "Hotjar"),
    ("mixpanel.com", "Mixpanel"),
    ("segment.com", "Segment"),
    ("segment.io", "Segment"),
    ("sentry.io", "Sentry"),
    ("sentry-cdn.com", "Sentry"),
    ("cloudflareinsights.com", "Cloudflare Web Analytics"),
    ("posthog.com", "PostHog"),
    ("amplitude.com", "Amplitude"),
    ("intercom.io", "Intercom"),
    ("intercomcdn.com", "Intercom"),
    ("mc.yandex.ru", "Yandex Metrica"),
    ("mc.yandex.com", "Yandex Metrica"),
    ("scorecardresearch.com", "Scorecard Research"),
    ("quantserve.com", "Quantcast"),
    ("newrelic.com", "New Relic"),
    ("nr-data.net", "New Relic"),
    ("hs-scripts.com", "HubSpot"),
    ("hs-analytics.net", "HubSpot"),
    ("mouseflow.com", "Mouseflow"),
    ("crazyegg.com", "Crazy Egg"),
    ("fullstory.com", "FullStory"),
    ("luckyorange.com", "Lucky Orange"),
    ("smartlook.com", "Smartlook"),
    ("statcounter.com", "StatCounter"),
    ("fonts.googleapis.com", "Google Fonts"),
    ("fonts.gstatic.com", "Google Fonts"),
    ("use.fontawesome.com", "Font Awesome CDN"),
    ("platform.twitter.com", "X/Twitter widgets"),
    ("platform.linkedin.com", "LinkedIn Insight"),
    ("snap.licdn.com", "LinkedIn Insight"),
    ("analytics.tiktok.com", "TikTok Pixel"),
)

TRACKER_SNIPPETS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bgtag\s*\("), "Google tag (gtag)"),
    (re.compile(r"\bga\s*\(\s*['\"](?:create|send|require)"), "Google Analytics (ga.js)"),
    (re.compile(r"\bGoogleAnalyticsObject\b"), "Google Analytics (ga.js)"),
    (re.compile(r"\bdataLayer\s*\.\s*push\s*\("), "Google Tag Manager (dataLayer)"),
    (re.compile(r"\bplausible\s*\("), "Plausible"),
    (re.compile(r"\b_paq\s*\.\s*push\s*\("), "Matomo"),
    (re.compile(r"\bfbq\s*\("), "Meta Pixel"),
    (re.compile(r"\bclarity\s*\(\s*['\"]"), "Microsoft Clarity"),
    (re.compile(r"\bhjq\b|\b_hjSettings\b"), "Hotjar"),
    (re.compile(r"\bmixpanel\s*\.\s*(?:init|track)\s*\("), "Mixpanel"),
    (re.compile(r"\banalytics\s*\.\s*(?:load|track|page|identify)\s*\("), "Segment"),
    (re.compile(r"\bSentry\s*\.\s*init\s*\("), "Sentry"),
    (re.compile(r"\bposthog\s*\.\s*init\s*\("), "PostHog"),
    (re.compile(r"\bamplitude\s*\.\s*(?:init|getInstance)\s*\("), "Amplitude"),
    (re.compile(r"\bIntercom\s*\(|\bintercomSettings\b"), "Intercom"),
    (re.compile(r"\bym\s*\(\s*\d+\s*,\s*['\"]init"), "Yandex Metrica"),
    (re.compile(r"\bFingerprintJS\b|\bfingerprintjs\b"), "fingerprinting (FingerprintJS)"),
    (
        re.compile(r"\bgetContext\s*\(\s*['\"](?:2d|webgl)['\"]\s*\)[\s\S]{0,200}?\btoDataURL"),
        "canvas fingerprinting",
    ),
)

COOKIE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bdocument\s*\.\s*cookie\b"), "document.cookie"),
    (re.compile(r"\bcookieStore\s*\.\s*(?:set|get|getAll|delete)\b"), "cookieStore"),
)

STORAGE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:window\s*\.\s*)?localStorage\b"), "localStorage"),
    (re.compile(r"\b(?:window\s*\.\s*)?sessionStorage\b"), "sessionStorage"),
    (re.compile(r"\bindexedDB\s*\.\s*open\b|\bwindow\s*\.\s*indexedDB\b"), "indexedDB"),
    (re.compile(r"\bcaches\s*\.\s*open\s*\("), "Cache Storage"),
)

JS_CALL_URL_RE = re.compile(
    r"(?:\bfetch|\bsendBeacon|\bimportScripts|\bWebSocket|\bEventSource|\bWorker|"
    r"\bSharedWorker|\bimport|\.\s*open|\.\s*src|\.\s*href|\bserviceWorker\s*\.\s*register)"
    r"\s*(?:=|\()\s*(['\"\x60])([^'\"\x60\n]{0,2000})\1"
)
JS_ANY_URL_RE = re.compile(r"(['\"\x60])\s*((?:https?:)?//[^'\"\x60\s]{1,2000})\1", re.IGNORECASE)
BARE_HOST_RE = re.compile(r"(?:https?:)?//([a-z0-9.\-]+\.[a-z]{2,})", re.IGNORECASE)


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def tracker_name(host: str, value: str) -> str:
    target = host
    cleaned = clean_url(value)
    if "//" in cleaned:
        target = host + urlsplit(cleaned if "://" in cleaned else "https:" + cleaned).path
    for needle, name in TRACKER_HOSTS:
        if "/" in needle:
            if needle in target.lower():
                return name
        elif host == needle or host.endswith("." + needle):
            return name
    return ""


# ------------------------------------------------------------------------------ CSS

CSS_URL_RE = re.compile(r"url\(\s*(?:(['\"])(.*?)\1|([^)]*?))\s*\)", re.IGNORECASE | re.DOTALL)
CSS_IMPORT_RE = re.compile(
    r"@import\s+(?:url\(\s*(?:(['\"])(.*?)\1|([^)]*?))\s*\)|(['\"])(.*?)\4)",
    re.IGNORECASE | re.DOTALL,
)
CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)


def strip_css_comments(text: str) -> str:
    # Keep the newlines so that line numbers stay right.
    return CSS_COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), text)


# ------------------------------------------------------------------------------ HTML

VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
LOADING_RELS = frozenset(
    {
        "stylesheet",
        "icon",
        "preload",
        "prefetch",
        "modulepreload",
        "manifest",
        "apple-touch-icon",
        "apple-touch-icon-precomposed",
        "mask-icon",
        "preconnect",
        "dns-prefetch",
        "prerender",
        "shortcut",
        "fluid-icon",
        "apple-touch-startup-image",
    }
)
NAV_RELS = frozenset(
    {
        "canonical",
        "alternate",
        "author",
        "license",
        "help",
        "next",
        "prev",
        "search",
        "me",
        "nofollow",
        "noopener",
        "noreferrer",
        "tag",
    }
)
RUNNABLE_SCRIPT_TYPES = frozenset(
    {
        "",
        "module",
        "text/javascript",
        "application/javascript",
        "text/ecmascript",
        "application/ecmascript",
        "text/jscript",
    }
)
SRC_TAGS = frozenset(
    {
        "img",
        "source",
        "iframe",
        "frame",
        "embed",
        "track",
        "input",
        "audio",
        "video",
        "image",
        "use",
        "body",
        "bgsound",
    }
)
SHARE_PROPS = frozenset(
    {
        "og:image",
        "og:image:url",
        "og:image:secure_url",
        "og:audio",
        "og:video",
        "twitter:image",
        "twitter:image:src",
        "twitter:player",
    }
)
URL_ATTRS = (
    "src",
    "href",
    "data",
    "action",
    "poster",
    "background",
    "formaction",
    "xlink:href",
    "srcset",
    "imagesrcset",
    "ping",
    "manifest",
)


class PageParser(HTMLParser):
    """Collect every URL the browser may load, plus scripts, styles and handlers."""

    def __init__(self, label: str) -> None:
        super().__init__(convert_charrefs=True)
        self.label = label
        self.stack: list[str] = []
        self.loads: list[tuple[int, str, str]] = []  # line, what, url
        self.forms: list[tuple[int, str, str]] = []
        self.pings: list[tuple[int, str, str]] = []
        self.scripts: list[tuple[int, str]] = []  # inline executable script bodies
        self.data_scripts: list[tuple[int, str]] = []  # inline ld+json and the like
        self.styles: list[tuple[int, str]] = []
        self.cookies: list[tuple[int, str]] = []
        self.handlers: list[tuple[int, str, str]] = []
        self._script: tuple[int, bool, list[str]] | None = None
        self._style: tuple[int, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in VOID_TAGS:
            self.stack.append(tag)
            if len(self.stack) > MAX_DEPTH:
                raise InputError(
                    f"{self.label}:{self.getpos()[0]}: HTML nested deeper than {MAX_DEPTH} levels"
                )
        line = self.getpos()[0]
        a: dict[str, str] = {}
        for name, value in attrs:
            name = name.lower()
            if name not in a:
                a[name] = value or ""
            if name.startswith("on") and len(name) > 2:
                self.handlers.append((line, f"<{tag} {name}>", value or ""))
        for name in URL_ATTRS:
            if name in a and clean_url(a[name]).lower().startswith(("javascript:", "vbscript:")):
                self.handlers.append((line, f"<{tag} {name}>", a[name]))
        if tag == "script":
            if a.get("src", "").strip():
                self.loads.append((line, "<script src>", a["src"]))
            else:
                kind = a.get("type", "").strip().lower().split(";")[0].strip()
                self._script = (line, kind in RUNNABLE_SCRIPT_TYPES, [])
            return
        if tag == "style":
            self._style = (line, [])
        if tag == "link":
            rels = set(a.get("rel", "").lower().split())
            href = a.get("href", "")
            loading = bool(rels & LOADING_RELS) or (bool(rels) and not rels <= NAV_RELS)
            if href.strip() and loading:
                self.loads.append((line, f'<link rel="{" ".join(sorted(rels))}">', href))
            for url in srcset_urls(a.get("imagesrcset", "")):
                self.loads.append((line, "<link imagesrcset>", url))
        elif tag == "base":
            if a.get("href", "").strip():
                self.loads.append((line, "<base href>", a["href"]))
        elif tag == "meta":
            equiv = a.get("http-equiv", "").strip().lower()
            content = a.get("content", "")
            if equiv == "refresh":
                match = re.search(r"url\s*=\s*(.*)$", content, re.IGNORECASE)
                if match:
                    self.loads.append((line, "<meta refresh>", match.group(1).strip(" '\"")))
            elif equiv == "set-cookie":
                self.cookies.append((line, '<meta http-equiv="set-cookie">'))
            elif equiv == "link":
                match = re.search(r"<([^>]*)>", content)
                if match:
                    self.loads.append((line, '<meta http-equiv="link">', match.group(1)))
            prop = (a.get("property") or a.get("name") or "").strip().lower()
            if prop in SHARE_PROPS and a.get("content", "").strip():
                self.loads.append((line, f"<meta {prop}>", a["content"]))
        elif tag == "form":
            if a.get("action", "").strip():
                self.forms.append((line, "<form action>", a["action"]))
        elif tag == "object":
            if a.get("data", "").strip():
                self.loads.append((line, "<object data>", a["data"]))
        elif tag == "video":
            if a.get("poster", "").strip():
                self.loads.append((line, "<video poster>", a["poster"]))
        elif tag == "html" and a.get("manifest", "").strip():
            self.loads.append((line, "<html manifest>", a["manifest"]))
        if tag in SRC_TAGS and a.get("src", "").strip():
            self.loads.append((line, f"<{tag} src>", a["src"]))
        for key in ("srcset", "imagesrcset"):
            if key in a and tag != "link":
                for url in srcset_urls(a[key]):
                    self.loads.append((line, f"<{tag} {key}>", url))
        if tag in ("image", "use", "feimage") and (a.get("href") or a.get("xlink:href")):
            self.loads.append((line, f"<{tag} href>", a.get("href") or a.get("xlink:href", "")))
        if a.get("formaction", "").strip():
            self.forms.append((line, f"<{tag} formaction>", a["formaction"]))
        if "ping" in a:
            for url in a["ping"].split():
                self.pings.append((line, f"<{tag} ping>", url))
        if a.get("background", "").strip():
            self.loads.append((line, f"<{tag} background>", a["background"]))
        if a.get("style", "").strip():
            self.styles.append((line, a["style"]))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        before = len(self.stack)
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS and len(self.stack) > before and self.stack[-1] == tag:
            self.stack.pop()
        if tag == "script":
            self._finish_script()
        if tag == "style":
            self._finish_style()

    def handle_endtag(self, tag: str) -> None:
        if tag in self.stack:
            while self.stack:
                if self.stack.pop() == tag:
                    break
        if tag == "script":
            self._finish_script()
        if tag == "style":
            self._finish_style()

    def _finish_script(self) -> None:
        if self._script is None:
            return
        line, runnable, parts = self._script
        self._script = None
        (self.scripts if runnable else self.data_scripts).append((line, "".join(parts)))

    def _finish_style(self) -> None:
        if self._style is None:
            return
        line, parts = self._style
        self._style = None
        self.styles.append((line, "".join(parts)))

    def handle_data(self, data: str) -> None:
        if self._script is not None:
            self._script[2].append(data)
        elif self._style is not None:
            self._style[1].append(data)

    def close(self) -> None:
        super().close()
        self._finish_script()
        self._finish_style()


def check_nesting(label: str, text: str) -> None:
    depth = 0
    for match in re.finditer(r"<(/?)([a-zA-Z][a-zA-Z0-9:-]*)([^>]*)>", text):
        closing, name, rest = match.group(1), match.group(2).lower(), match.group(3)
        if name in VOID_TAGS or rest.rstrip().endswith("/"):
            continue
        if closing:
            depth = max(0, depth - 1)
        else:
            depth += 1
            if depth > MAX_DEPTH:
                raise InputError(f"{label}: HTML nested deeper than {MAX_DEPTH} levels")


# ------------------------------------------------------------------------------ checker


class Checker:
    def __init__(self, first_party: Sequence[str], allow: list[Allowance]) -> None:
        self.first_party = list(first_party)
        self.allow = allow
        self.report = Report()
        self.files = 0
        self.allowed = 0

    def allowed_by(self, path: str, rule: str, host: str, url: str) -> bool:
        for entry in self.allow:
            if entry.path and entry.path != path:
                continue
            if entry.rule and entry.rule != rule:
                continue
            if entry.host and not (
                host and (host == entry.host or host.endswith("." + entry.host))
            ):
                continue
            if entry.url:
                want = clean_url(entry.url)
                got = clean_url(url)
                if got != want and not got.startswith(want):
                    continue
            if not (entry.host or entry.url or entry.rule):
                continue
            entry.used = True
            self.allowed += 1
            return True
        return False

    def flag(
        self, path: str, line: int, rule: str, message: str, host: str = "", url: str = ""
    ) -> None:
        if self.allowed_by(path, rule, host, url):
            return
        self.report.add(path, line, rule, message, host, url)

    def url(
        self, path: str, line: int, what: str, value: str, rule: str = "third-party-resource"
    ) -> None:
        kind, host = url_host(value)
        if kind == "local":
            return
        if kind == "script":
            self.flag(path, line, "inline-handler", f"{what} uses a javascript: URL", url=value)
            return
        if kind == "other":
            self.flag(path, line, rule, f"{what} uses {host}: {short(value)}", url=value)
            return
        name = tracker_name(host, value)
        if name:
            self.flag(path, line, "tracker", f"{name} host {host}", host=host, url=value)
        if is_first_party(host, self.first_party):
            return
        verb = {"third-party-form": "sends data to", "third-party-ping": "pings"}.get(
            rule, "loads from"
        )
        self.flag(path, line, rule, f"{what} {verb} {host}: {short(value)}", host=host, url=value)

    def text_patterns(self, path: str, base_line: int, text: str, trackers: bool = True) -> None:
        for pattern, name in COOKIE_PATTERNS:
            for match in pattern.finditer(text):
                line = base_line + line_of(text, match.start()) - 1
                self.flag(path, line, "cookie", f"uses {name}")
        for pattern, name in STORAGE_PATTERNS:
            for match in pattern.finditer(text):
                line = base_line + line_of(text, match.start()) - 1
                self.flag(path, line, "client-storage", f"uses {name}")
        if not trackers:
            return
        for pattern, name in TRACKER_SNIPPETS:
            for match in pattern.finditer(text):
                line = base_line + line_of(text, match.start()) - 1
                self.flag(path, line, "tracker", f"{name} snippet")

    def tracker_hosts_in_text(self, path: str, base_line: int, text: str) -> None:
        for match in BARE_HOST_RE.finditer(text):
            host = match.group(1).lower().rstrip(".")
            name = tracker_name(host, match.group(0))
            if name:
                line = base_line + line_of(text, match.start()) - 1
                self.flag(path, line, "tracker", f"{name} host {host}", host=host)

    def css(self, path: str, base_line: int, text: str) -> None:
        text = strip_css_comments(text)
        for match in CSS_IMPORT_RE.finditer(text):
            groups = match.groups()
            value = groups[1] if groups[1] is not None else groups[2]
            if value is None:
                value = groups[4] or ""
            self.url(path, base_line + line_of(text, match.start()) - 1, "CSS @import", value)
        for match in CSS_URL_RE.finditer(text):
            value = match.group(2) if match.group(2) is not None else (match.group(3) or "")
            value = value.strip()
            if value.startswith("#"):
                continue
            self.url(path, base_line + line_of(text, match.start()) - 1, "CSS url()", value)
        self.text_patterns(path, base_line, text, trackers=False)
        for match in re.finditer(r"expression\s*\(|behavior\s*:", text, re.IGNORECASE):
            line = base_line + line_of(text, match.start()) - 1
            self.flag(path, line, "inline-handler", "CSS expression()/behavior")

    def js(self, path: str, base_line: int, text: str) -> None:
        seen: set[tuple[int, str]] = set()
        for regex in (JS_CALL_URL_RE, JS_ANY_URL_RE):
            for match in regex.finditer(text):
                value = match.group(2)
                line = base_line + line_of(text, match.start()) - 1
                if (line, value) in seen:
                    continue
                seen.add((line, value))
                self.url(path, line, "JavaScript", value)
        self.text_patterns(path, base_line, text)
        self.tracker_hosts_in_text(path, base_line, text)

    def parse(self, path: str, text: str) -> PageParser:
        check_nesting(path, text)
        parser = PageParser(path)
        try:
            parser.feed(text)
            parser.close()
        except InputError:
            raise
        except Exception as err:  # noqa: BLE001 - html.parser errors are input errors
            raise InputError(f"{path}: cannot parse HTML ({err})") from None
        return parser

    def html(self, path: str, text: str) -> None:
        parser = self.parse(path, text)
        for line, what, value in parser.loads:
            self.url(path, line, what, value)
        for line, what, value in parser.forms:
            self.url(path, line, what, value, "third-party-form")
        for line, what, value in parser.pings:
            self.url(path, line, what, value, "third-party-ping")
        for line, what in parser.cookies:
            self.flag(path, line, "cookie", f"{what} sets a cookie")
        for line, what, value in parser.handlers:
            self.flag(path, line, "inline-handler", f"{what} runs script")
            self.js(path, line, value)
        for line, body in parser.styles:
            self.css(path, line, body)
        for line, body in parser.scripts:
            self.flag(path, line, "inline-script", "inline <script> that the browser runs")
            self.js(path, line, body)
        for line, body in parser.data_scripts:
            # Structured data is not run, so its URLs are not loads; tracker
            # hosts and cookie code inside it are still reported.
            self.text_patterns(path, line, body)
            self.tracker_hosts_in_text(path, line, body)

    def svg(self, path: str, text: str) -> None:
        if re.search(r"<!ENTITY\b", text, re.IGNORECASE):
            raise InputError(f"{path}: SVG with entity declarations is not checked")
        self.html(path, text)
        for match in re.finditer(r"<\?xml-stylesheet\b([^>]*)\?>", text, re.IGNORECASE):
            href = re.search(r"href\s*=\s*(['\"])(.*?)\1", match.group(1))
            if href:
                self.url(path, line_of(text, match.start()), "xml-stylesheet", href.group(2))

    def headers(self, path: str, text: str) -> None:
        for number, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if re.search(r"(?:^|[\s>+-])set-cookie\b", stripped, re.IGNORECASE):
                self.flag(path, number, "cookie", "Set-Cookie header")
            match = re.match(
                r"content-security-policy(?:-report-only)?\s*:?\s*(.*)$", stripped, re.IGNORECASE
            )
            if not match:
                continue
            for token in re.split(r"[\s;]+", match.group(1)):
                token = token.strip("'\"")
                if not token or token.startswith("'") or "." not in token:
                    continue
                if "://" not in token and not token.startswith("//"):
                    token = "//" + token.lstrip("*")
                kind, host = url_host(token)
                if kind == "host" and not is_first_party(host, self.first_party):
                    self.flag(
                        path,
                        number,
                        "third-party-resource",
                        f"Content-Security-Policy allows {host}",
                        host=host,
                        url=token,
                    )
                    name = tracker_name(host, token)
                    if name:
                        self.flag(path, number, "tracker", f"{name} host {host}", host=host)


# ------------------------------------------------------------------------------ allowlist

ALLOW_KEYS = frozenset({"host", "url", "rule", "path", "reason", "expires"})
HOST_NAME_RE = re.compile(
    r"^(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)*[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?$"
)


def load_allowlist(
    root: Path, rel: str, explicit: bool, today: datetime.date
) -> tuple[list[Allowance], list[str], list[Finding]]:
    """Return (entries, first-party hosts, problems). Problems are exit code 1."""
    info = lstat_inside(root, rel, missing_ok=True)
    if info is None:
        if explicit:
            raise InputError(f"{rel}: missing")
        return [], [], []
    text = read_regular(root, rel, MAX_ALLOW_BYTES)
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError, ValueError) as err:
        return (
            [],
            [],
            [Finding(rel, 0, "allowlist-invalid", f"cannot parse TOML: {short(str(err))}")],
        )
    problems: list[Finding] = []
    first_party: list[str] = []
    for key in data:
        if key not in ("allow", "first_party"):
            problems.append(Finding(rel, 0, "allowlist-invalid", f"unknown key {short(key)}"))
    raw_first = data.get("first_party", [])
    if not isinstance(raw_first, list) or not all(isinstance(h, str) for h in raw_first):
        problems.append(Finding(rel, 0, "allowlist-invalid", "first_party must be a list of hosts"))
    else:
        for host in raw_first:
            host = host.strip().lower().rstrip(".")
            if not HOST_NAME_RE.match(host):
                problems.append(
                    Finding(rel, 0, "allowlist-invalid", f"first_party host {short(host)!r} is bad")
                )
            else:
                first_party.append(host)
    entries: list[Allowance] = []
    raw = data.get("allow", [])
    if not isinstance(raw, list):
        problems.append(
            Finding(rel, 0, "allowlist-invalid", "allow must be a list of tables ([[allow]])")
        )
        return [], first_party, problems
    if len(raw) > MAX_ALLOW_ENTRIES:
        raise InputError(f"{rel}: more than {MAX_ALLOW_ENTRIES} allow entries")
    for index, item in enumerate(raw, 1):
        label = f"allow entry {index}"
        if not isinstance(item, dict):
            problems.append(Finding(rel, 0, "allowlist-invalid", f"{label}: not a table"))
            continue
        bad = False
        for key in item:
            if key not in ALLOW_KEYS:
                problems.append(
                    Finding(rel, 0, "allowlist-invalid", f"{label}: unknown key {short(key)}")
                )
                bad = True
        entry = Allowance(index)
        for key in ("host", "url", "rule", "path", "reason"):
            if key in item:
                if not isinstance(item[key], str):
                    problems.append(
                        Finding(rel, 0, "allowlist-invalid", f"{label}: {key} must be text")
                    )
                    bad = True
                else:
                    setattr(entry, key, item[key].strip())
        if "reason" not in item or not entry.reason:
            problems.append(
                Finding(rel, 0, "allowlist-invalid", f"{label}: empty or missing reason")
            )
            bad = True
        if not (entry.host or entry.url or entry.rule):
            problems.append(
                Finding(rel, 0, "allowlist-invalid", f"{label}: needs host, url or rule")
            )
            bad = True
        if entry.host:
            entry.host = entry.host.lower().rstrip(".")
            if not HOST_NAME_RE.match(entry.host):
                problems.append(
                    Finding(rel, 0, "allowlist-invalid", f"{label}: bad host {short(entry.host)!r}")
                )
                bad = True
        if entry.rule and entry.rule not in RULES:
            problems.append(
                Finding(rel, 0, "allowlist-invalid", f"{label}: unknown rule {short(entry.rule)}")
            )
            bad = True
        if entry.path:
            try:
                check_rel(entry.path)
            except UsageError:
                problems.append(
                    Finding(rel, 0, "allowlist-invalid", f"{label}: path must be inside the repo")
                )
                bad = True
        if "expires" in item:
            value = item["expires"]
            if isinstance(value, datetime.datetime):
                value = value.date()
            if isinstance(value, str):
                try:
                    value = datetime.date.fromisoformat(value.strip())
                except ValueError:
                    value = None
            if not isinstance(value, datetime.date):
                problems.append(
                    Finding(rel, 0, "allowlist-invalid", f"{label}: expires must be a date")
                )
                bad = True
            else:
                entry.expires = value
                if value < today:
                    problems.append(
                        Finding(
                            rel, 0, "allowlist-expired", f"{label}: expired on {value.isoformat()}"
                        )
                    )
                    bad = True
        if not bad:
            entries.append(entry)
    return entries, first_party, problems


# ------------------------------------------------------------------------------ CLI


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise UsageError(message)


def build_parser() -> Parser:
    parser = Parser(
        prog="check_site_privacy.py",
        description="Check that site/ loads nothing from third-party hosts and uses no cookies.",
    )
    parser.add_argument("--enable", action="store_true", help=f"run the check (or {ENABLE_ENV}=1)")
    parser.add_argument("--root", metavar="DIR", help="repository root (default: parent of tools/)")
    parser.add_argument(
        "--allow",
        metavar="FILE",
        help=f"exceptions file relative to the root (default {DEFAULT_ALLOW})",
    )
    parser.add_argument(
        "--first-party", metavar="HOST", action="append", help="another host counted as first-party"
    )
    parser.add_argument(
        "--today", metavar="YYYY-MM-DD", help="date used for expiry (default: today)"
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    return parser


def emit(code: int, findings: list[Finding], summary: str, as_json: bool, error: str = "") -> int:
    if as_json:
        print(
            json.dumps(
                {
                    "ok": code == 0,
                    "exit_code": code,
                    "error": error,
                    "summary": summary,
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
        for finding in findings:
            print(finding.render(), file=sys.stderr)
        if error:
            print(f"cannot check: {error}", file=sys.stderr)
        if summary:
            print(summary)
    return code


def run(args: argparse.Namespace) -> int:
    root = Path(args.root) if args.root else ROOT
    try:
        if not root.is_dir():
            raise UsageError(f"--root {short(str(root))}: not a folder")
    except (OSError, ValueError) as err:
        raise UsageError(f"--root: cannot use ({err})") from None
    today = datetime.date.today()
    if args.today:
        try:
            today = datetime.date.fromisoformat(args.today)
        except ValueError:
            raise UsageError("--today must be YYYY-MM-DD") from None
    allow_rel = args.allow if args.allow else DEFAULT_ALLOW
    check_rel(allow_rel)
    entries, extra_first, problems = load_allowlist(root, allow_rel, bool(args.allow), today)
    first_party = list(DEFAULT_FIRST_PARTY) + extra_first
    for host in args.first_party or []:
        host = host.strip().lower().rstrip(".")
        if not HOST_NAME_RE.match(host):
            raise UsageError(f"--first-party {short(host)!r}: not a host name")
        first_party.append(host)
    files = walk_site(root)
    checker = Checker(first_party, entries)
    total = 0
    pages = 0
    for rel in files:
        text = read_regular(root, rel)
        total += len(text)
        if total > MAX_TOTAL_BYTES:
            raise InputError(f"{SITE_DIR}/: more than {MAX_TOTAL_BYTES} bytes of text")
        kind = kind_of(rel)
        if kind == "html":
            pages += 1
            checker.html(rel, text)
        elif kind == "css":
            checker.css(rel, 1, text)
        elif kind == "svg":
            checker.svg(rel, text)
        elif kind == "js":
            checker.js(rel, 1, text)
        elif kind == "headers":
            checker.headers(rel, text)
        checker.files += 1
    findings = list(problems)
    if not pages:
        findings.append(Finding(SITE_DIR, 0, "no-pages", "no HTML page found under site/"))
    for entry in entries:
        if not entry.used:
            findings.append(
                Finding(
                    allow_rel,
                    0,
                    "allowlist-unused",
                    f"{entry.label()} matches nothing; remove it or check its host/url",
                )
            )
    findings.extend(checker.report.findings)
    findings.sort(key=lambda f: (f.path, f.line, f.rule, f.message))
    code = 1 if findings else 0
    summary = (
        f"{checker.files} site files checked ({pages} HTML): {len(findings)} problems, "
        f"{checker.allowed} allowed by exceptions"
    )
    if checker.report.truncated:
        summary += f" (findings cut at {MAX_FINDINGS})"
    return emit(code, findings, summary, args.json)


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
            2, [], "", as_json, f"check_site_privacy is off: set {ENABLE_ENV}=1 or pass --enable"
        )
    try:
        return run(args)
    except (InputError, UsageError) as err:
        return emit(2, [], "", as_json, str(err))
    except RecursionError:
        return emit(2, [], "", as_json, "input nested too deeply")
    except (MemoryError, OSError, ValueError) as err:
        return emit(2, [], "", as_json, f"cannot check ({err.__class__.__name__})")
    except BrokenPipeError:
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
