#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the security advisory pages (uk, en, es) and an Atom feed from OSV records.

    python3 tools/advisory_page.py --enable --input osv/ --output advisories/
    python3 tools/advisory_page.py --enable --input osv/ --check --json
    VILNA_ADVISORY_PAGE=1 python3 tools/advisory_page.py --input osv/ --output out/ \
        --base-url https://vilnaos.com/security/advisories/

The tool is off unless ``VILNA_ADVISORY_PAGE=1`` is set or ``--enable`` is given.

Input: a directory written by ``tools/osv_export.py --out-dir``: one
``<id>.json`` file per OSV record (schema 1.6.0). A file may also hold the JSON
array that ``osv_export.py`` prints on stdout, or a single record. Files whose
name does not end in ``.json`` and subdirectories are ignored. An empty
directory means no advisories. Every record is checked with the validator of
``tools/osv_export.py``, so the accepted schema is exactly the one that tool
writes and checks.

Output, written into ``--output`` (created if it does not exist):

* ``uk/index.html``, ``en/index.html``, ``es/index.html``: static pages with
  inline CSS, no script, no external font, image, stylesheet or tracker;
* ``feed.xml``: an Atom 1.0 feed (RFC 4287) with one entry per advisory.

Every advisory is shown newest first (``published``, or ``modified`` when the
record has no ``published``), with the id as the tie-break. Every field of a
record is escaped for HTML or XML. A reference becomes a link only when it is
an absolute ``http`` or ``https`` URL; any other URL is an error.

With no records the pages say, honestly, that no security advisories have been
published yet and where to report a vulnerability. They never say that the
software has no vulnerabilities, and the feed is a valid feed with no entries.

``--check`` (or ``--dry-run``) builds everything in memory and writes nothing.
``--json`` prints a summary on stdout. The same input gives the same bytes: the
feed ``<updated>`` is the newest ``modified`` of the records; with no records it
comes from ``--updated`` or ``SOURCE_DATE_EPOCH``, else it is
``1970-01-01T00:00:00Z``.

Nothing is read from the network, no subprocess is started, no root is needed.
Inputs are untrusted: only regular files are read (no symbolic links, FIFOs,
sockets or devices), with limits on file size, total size, number of files,
number of records and JSON nesting.

Exit code: 0 pages built (warnings allowed), 1 a record breaks the OSV schema,
an id is repeated, or a reference URL is not http or https (nothing is
written), 2 the tool is off, a wrong call, or an input or output path that
cannot be used safely (missing directory, symbolic link, FIFO, socket, device,
file over the size limit, invalid UTF-8, NUL byte, duplicate JSON keys, NaN or
Infinity, JSON nested too deeply, broken JSON).
"""

from __future__ import annotations

import argparse
import errno
import html
import json
import os
import stat
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from gettext import gettext as _
from urllib.parse import quote, urlsplit
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr as xml_quoteattr

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import osv_export  # noqa: E402  (the OSV schema validator of tools/osv_export.py)

ENABLE_ENV = "VILNA_ADVISORY_PAGE"
TRUE_VALUES = ("1", "true", "yes", "on")
LANGUAGES = ("uk", "en", "es")
FEED_NAME = "feed.xml"
GENERATOR = "tools/advisory_page.py"
ATOM_NS = "http://www.w3.org/2005/Atom"
DEFAULT_FEED_ID = "https://vilnaos.com/security/advisories/feed.xml"
EPOCH = "1970-01-01T00:00:00Z"
REPORT_URL = "https://github.com/StDenis1980/VilnaOS/security/advisories/new"
REPORT_EMAIL = "security@vilnaos.com"

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_FILES = 10_000
MAX_RECORDS = 10_000
MAX_JSON_DEPTH = 64
MAX_JSON_NODES = 2_000_000
MAX_ENTRIES = 100_000


class InputError(Exception):
    """An input or output path that cannot be used safely (exit code 2)."""


class UsageError(Exception):
    """A wrong call (exit code 2)."""


@dataclass
class Loaded:
    records: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    files: int = 0


# ------------------------------------------------------------------ text


BIDI_AND_INVISIBLE = frozenset(
    [chr(c) for c in range(0x202A, 0x202F)]
    + [chr(c) for c in range(0x2066, 0x206A)]
    + ["\u200b", "\u200c", "\u200d", "\u200e", "\u200f", "\u2060", "\ufeff"]
)


def clean(text: str) -> str:
    """Text from a file, without control, BiDi or invisible characters."""
    out = []
    for ch in text:
        if ch == " ":
            out.append(ch)
        elif ch.isspace() or not ch.isprintable() or ch in BIDI_AND_INVISIBLE:
            out.append("?")
        else:
            out.append(ch)
    return "".join(out)


def label(value: object, limit: int = 80) -> str:
    """A short printable form of an untrusted value for messages."""
    text = clean(str(value))
    if len(text) > limit:
        text = text[:limit] + " (cut)"
    return repr(text)


def xml_ok(ch: str) -> bool:
    code = ord(ch)
    return (
        code in (0x9, 0xA, 0xD)
        or 0x20 <= code <= 0xD7FF
        or 0xE000 <= code <= 0xFFFD
        or 0x10000 <= code <= 0x10FFFF
    )


def display(value: object) -> str:
    """Record text made safe to show: no control, BiDi, invisible or non-XML characters."""
    out = []
    for ch in str(value):
        if ch in ("\n", "\t"):
            out.append(ch)
        elif ch == "\r":
            continue
        elif not ch.isprintable() or ch in BIDI_AND_INVISIBLE or not xml_ok(ch):
            out.append("\ufffd")
        else:
            out.append(ch)
    return "".join(out)


def h(value: object) -> str:
    """Escape a record value for HTML text or a quoted attribute."""
    return html.escape(display(value), quote=True)


def x(value: object) -> str:
    """Escape a record value for XML text."""
    return xml_escape(display(value))


def xa(value: object) -> str:
    """Escape a record value for a quoted XML attribute."""
    return xml_quoteattr(display(value))


# ------------------------------------------------------------------ safe reading


def read_regular(path: str, limit: int) -> bytes:
    """Read a regular file without following a symlink or blocking on a FIFO."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InputError(_("{path} is a symbolic link").format(path=label(path))) from exc
        raise InputError(
            _("cannot read {path}: {reason}").format(path=label(path), reason=exc.strerror or exc)
        ) from exc
    try:
        info = os.fstat(fd)
        if stat.S_ISDIR(info.st_mode):
            raise InputError(_("{path} is a directory").format(path=label(path)))
        if not stat.S_ISREG(info.st_mode):
            raise InputError(_("{path} is not a regular file").format(path=label(path)))
        if info.st_size > limit:
            raise InputError(
                _("{path} is larger than {limit} bytes").format(path=label(path), limit=limit)
            )
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise InputError(
                    _("{path} is larger than {limit} bytes").format(path=label(path), limit=limit)
                )
            chunks.append(chunk)
    except OSError as exc:
        raise InputError(
            _("cannot read {path}: {reason}").format(path=label(path), reason=exc.strerror or exc)
        ) from exc
    finally:
        os.close(fd)
    return b"".join(chunks)


def decode(data: bytes, path: str) -> str:
    if b"\x00" in data:
        raise InputError(_("{path} contains a NUL byte").format(path=label(path)))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(
            _("{path} is not UTF-8 (byte {pos})").format(path=label(path), pos=exc.start)
        ) from exc
    if text.startswith("\ufeff"):
        text = text[1:]
    return text


def json_depth(text: str) -> int:
    """The deepest bracket nesting in JSON text, counted without recursion."""
    depth = deepest = 0
    in_string = escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif ch in "]}":
            depth -= 1
    return deepest


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise InputError(_("duplicate JSON key {key}").format(key=label(key)))
        result[key] = value
    return result


def _no_constants(name: str) -> object:
    raise InputError(_("JSON contains {name}, which is not allowed").format(name=name))


def count_nodes(data: object) -> int:
    count = 0
    stack = [data]
    while stack:
        item = stack.pop()
        count += 1
        if count > MAX_JSON_NODES:
            return count
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return count


def parse_json(text: str, path: str) -> object:
    if json_depth(text) > MAX_JSON_DEPTH:
        raise InputError(
            _("{path}: JSON is nested deeper than {n} levels").format(
                path=label(path), n=MAX_JSON_DEPTH
            )
        )
    try:
        data = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constants)
    except InputError:
        raise
    except json.JSONDecodeError as exc:
        raise InputError(
            _("{path}: not valid JSON (line {line}, column {col})").format(
                path=label(path), line=exc.lineno, col=exc.colno
            )
        ) from exc
    except RecursionError as exc:
        raise InputError(_("{path}: JSON is nested too deeply").format(path=label(path))) from exc
    except ValueError as exc:
        raise InputError(_("{path}: JSON number is too long").format(path=label(path))) from exc
    if count_nodes(data) > MAX_JSON_NODES:
        raise InputError(
            _("{path}: JSON has more than {n} values").format(path=label(path), n=MAX_JSON_NODES)
        )
    return data


def open_input_dir(path: str) -> list[str]:
    """Names of the *.json files in the input directory, sorted; refuse unsafe entries."""
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise InputError(
            _("cannot use input {path}: {reason}").format(path=label(path), reason=exc.strerror)
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("input {path} is a symbolic link").format(path=label(path)))
    if not stat.S_ISDIR(info.st_mode):
        raise InputError(_("input {path} is not a directory").format(path=label(path)))
    try:
        names = sorted(os.listdir(path))
    except OSError as exc:
        raise InputError(
            _("cannot list input {path}: {reason}").format(path=label(path), reason=exc.strerror)
        ) from exc
    if len(names) > MAX_ENTRIES:
        raise InputError(
            _("input {path} has more than {n} entries").format(path=label(path), n=MAX_ENTRIES)
        )
    files: list[str] = []
    for name in names:
        full = os.path.join(path, name)
        try:
            entry = os.lstat(full)
        except OSError as exc:
            raise InputError(
                _("cannot use {path}: {reason}").format(path=label(full), reason=exc.strerror)
            ) from exc
        if stat.S_ISLNK(entry.st_mode):
            raise InputError(_("{path} is a symbolic link").format(path=label(full)))
        if stat.S_ISDIR(entry.st_mode):
            continue
        if not stat.S_ISREG(entry.st_mode):
            raise InputError(_("{path} is not a regular file").format(path=label(full)))
        if name.endswith(".json"):
            files.append(name)
    if len(files) > MAX_FILES:
        raise InputError(
            _("input {path} has more than {n} JSON files").format(path=label(path), n=MAX_FILES)
        )
    return files


def load_records(input_dir: str) -> Loaded:
    loaded = Loaded()
    names = open_input_dir(input_dir)
    total = 0
    seen: dict[str, str] = {}
    for name in names:
        full = os.path.join(input_dir, name)
        data = read_regular(full, MAX_FILE_BYTES)
        total += len(data)
        if total > MAX_TOTAL_BYTES:
            raise InputError(
                _("input {path} is larger than {limit} bytes in total").format(
                    path=label(input_dir), limit=MAX_TOTAL_BYTES
                )
            )
        loaded.files += 1
        parsed = parse_json(decode(data, full), full)
        items = parsed if isinstance(parsed, list) else [parsed]
        if len(loaded.records) + len(items) > MAX_RECORDS:
            raise InputError(
                _("input {path} has more than {n} records").format(
                    path=label(input_dir), n=MAX_RECORDS
                )
            )
        errors, warnings, _count = osv_export.validate_osv(parsed, name)
        loaded.errors.extend(errors)
        loaded.warnings.extend(warnings)
        for index, item in enumerate(items):
            where = f"{name}[{index}]" if isinstance(parsed, list) else name
            if not isinstance(item, dict):
                continue
            ident = item.get("id")
            if isinstance(ident, str):
                if ident in seen:
                    loaded.errors.append(
                        f"{where} ({label(ident)}): id is repeated (first in {seen[ident]})"
                    )
                else:
                    seen[ident] = where
            loaded.errors.extend(unsafe_urls(item, where))
            loaded.records.append(item)
    return loaded


def unsafe_urls(record: Mapping, where: str) -> list[str]:
    """References whose URL is not an absolute http or https URL (also caught by the validator)."""
    problems: list[str] = []
    refs = record.get("references")
    if isinstance(refs, list):
        for index, ref in enumerate(refs):
            if isinstance(ref, dict) and "url" in ref and not safe_url(ref["url"]):
                problems.append(
                    f"{where}: references[{index}].url: {label(ref['url'])} is not an http or"
                    " https URL"
                )
    return problems


def safe_url(value: object) -> bool:
    """An absolute http or https URL without spaces, control or BiDi characters."""
    if not isinstance(value, str) or not value or len(value) > 4096:
        return False
    if any(
        ch.isspace() or not ch.isprintable() or ch in BIDI_AND_INVISIBLE or not xml_ok(ch)
        for ch in value
    ):
        return False
    if "\\" in value:
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme.lower() in ("https", "http") and bool(parts.netloc)


# ------------------------------------------------------------------ records


def parse_time(value: str) -> datetime:
    text = value[:-1]
    if "." in text:
        base, frac = text.split(".", 1)
        text = base + "." + (frac + "000000")[:6]
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=UTC)
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)


def sort_time(record: Mapping) -> datetime:
    value = record.get("published") or record["modified"]
    return parse_time(value)


def sorted_records(records: Sequence[dict]) -> list[dict]:
    """Newest first by published (else modified); ties by id, ascending."""
    ordered = sorted(records, key=lambda r: r["id"])
    ordered.sort(key=sort_time, reverse=True)
    return ordered


def anchor(ident: str) -> str:
    return "advisory-" + quote(ident, safe="-._")


def rfc3339(value: str) -> str:
    """An OSV timestamp as an RFC 3339 timestamp that Atom readers accept."""
    moment = parse_time(value)
    if "." in value:
        frac = value[:-1].split(".", 1)[1]
        return moment.strftime("%Y-%m-%dT%H:%M:%S") + "." + frac + "Z"
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def feed_updated(records: Sequence[dict], updated_arg: str | None, environ: Mapping) -> str:
    if records:
        newest = max(records, key=lambda r: parse_time(r["modified"]))
        return rfc3339(newest["modified"])
    if updated_arg is not None:
        return rfc3339(updated_arg)
    epoch = environ.get("SOURCE_DATE_EPOCH", "").strip()
    if epoch:
        try:
            moment = datetime.fromtimestamp(int(epoch), tz=UTC)
        except (ValueError, OverflowError, OSError) as err:
            raise UsageError(
                _("SOURCE_DATE_EPOCH={v} is not a Unix time").format(v=label(epoch))
            ) from err
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    return EPOCH


# ------------------------------------------------------------------ texts

TEXTS: dict[str, dict[str, str]] = {
    "uk": {
        "title": "Повідомлення про вразливості",
        "site": "Vilna OS",
        "description": "Опубліковані повідомлення про вразливості у Vilna OS, Gloxi та Sandro.",
        "intro": "Тут публікуються повідомлення про вразливості у Vilna OS, Gloxi та Sandro,"
        " найновіші першими.",
        "languages": "Мова",
        "feed": "Стрічка Atom",
        "count": "Опубліковано повідомлень: {n}.",
        "empty_title": "Повідомлень про вразливості поки не опубліковано",
        "empty": "На цій сторінці поки немає жодного опублікованого повідомлення про"
        " вразливості. Це не означає, що у програмах немає вразливостей: це означає лише,"
        " що тут ще нічого не опубліковано.",
        "report": "Якщо ви знайшли вразливість, будь ласка, повідомте про неї приватно:",
        "report_link": "приватне повідомлення про вразливість на GitHub",
        "report_mail": "або електронною поштою на {mail}.",
        "aliases": "Інші ідентифікатори",
        "published": "Опубліковано",
        "modified": "Змінено",
        "withdrawn": "Відкликано",
        "withdrawn_note": "Це повідомлення відкликано {date}.",
        "severity": "Серйозність",
        "affected": "Зачеплені пакунки",
        "versions": "версії",
        "fixed": "виправлено у",
        "introduced": "від",
        "last_affected": "остання вразлива",
        "limit": "межа",
        "status": "Статус VEX",
        "summary": "Коротко",
        "details": "Подробиці",
        "references": "Посилання",
        "related": "Пов'язані",
        "upstream": "Першоджерела",
        "credits": "Подяки",
        "none": "не вказано",
        "skip": "До змісту",
    },
    "en": {
        "title": "Security advisories",
        "site": "Vilna OS",
        "description": "Published security advisories for Vilna OS, Gloxi and Sandro.",
        "intro": "Security advisories for Vilna OS, Gloxi and Sandro are published here,"
        " newest first.",
        "languages": "Language",
        "feed": "Atom feed",
        "count": "Published advisories: {n}.",
        "empty_title": "No security advisories have been published yet",
        "empty": "No security advisories have been published on this page yet. This does not"
        " mean that the software has no vulnerabilities; it only means that nothing has been"
        " published here yet.",
        "report": "If you have found a vulnerability, please report it privately:",
        "report_link": "private vulnerability report on GitHub",
        "report_mail": "or by email to {mail}.",
        "aliases": "Other identifiers",
        "published": "Published",
        "modified": "Modified",
        "withdrawn": "Withdrawn",
        "withdrawn_note": "This advisory was withdrawn on {date}.",
        "severity": "Severity",
        "affected": "Affected packages",
        "versions": "versions",
        "fixed": "fixed in",
        "introduced": "from",
        "last_affected": "last affected",
        "limit": "limit",
        "status": "VEX status",
        "summary": "Summary",
        "details": "Details",
        "references": "References",
        "related": "Related",
        "upstream": "Upstream",
        "credits": "Credits",
        "none": "not given",
        "skip": "Skip to content",
    },
    "es": {
        "title": "Avisos de seguridad",
        "site": "Vilna OS",
        "description": "Avisos de seguridad publicados sobre Vilna OS, Gloxi y Sandro.",
        "intro": "Aquí se publican los avisos de seguridad sobre Vilna OS, Gloxi y Sandro,"
        " los más recientes primero.",
        "languages": "Idioma",
        "feed": "Canal Atom",
        "count": "Avisos publicados: {n}.",
        "empty_title": "Todavía no se ha publicado ningún aviso de seguridad",
        "empty": "Todavía no se ha publicado ningún aviso de seguridad en esta página. Esto no"
        " significa que el software no tenga vulnerabilidades; solo significa que aquí aún no"
        " se ha publicado nada.",
        "report": "Si ha encontrado una vulnerabilidad, comuníquela de forma privada:",
        "report_link": "informe privado de vulnerabilidad en GitHub",
        "report_mail": "o por correo electrónico a {mail}.",
        "aliases": "Otros identificadores",
        "published": "Publicado",
        "modified": "Modificado",
        "withdrawn": "Retirado",
        "withdrawn_note": "Este aviso se retiró el {date}.",
        "severity": "Gravedad",
        "affected": "Paquetes afectados",
        "versions": "versiones",
        "fixed": "corregido en",
        "introduced": "desde",
        "last_affected": "última afectada",
        "limit": "límite",
        "status": "Estado VEX",
        "summary": "Resumen",
        "details": "Detalles",
        "references": "Referencias",
        "related": "Relacionados",
        "upstream": "Origen",
        "credits": "Créditos",
        "none": "no indicado",
        "skip": "Ir al contenido",
    },
}

LANGUAGE_NAMES = {"uk": "Українська", "en": "English", "es": "Español"}

VEX_STATUS: dict[str, dict[str, str]] = {
    "uk": {
        "affected": "вразливий",
        "fixed": "виправлено",
        "under_investigation": "перевіряється",
        "not_affected": "не вразливий",
    },
    "en": {
        "affected": "affected",
        "fixed": "fixed",
        "under_investigation": "under investigation",
        "not_affected": "not affected",
    },
    "es": {
        "affected": "afectado",
        "fixed": "corregido",
        "under_investigation": "en investigación",
        "not_affected": "no afectado",
    },
}

CSS = """\
:root { color-scheme: light dark; }
body { font-family: system-ui, sans-serif; line-height: 1.5; margin: 0; }
.wrap { max-width: 52rem; margin: 0 auto; padding: 1rem; }
.skip { position: absolute; left: -10000px; }
.skip:focus { position: static; }
nav.langs ul { list-style: none; padding: 0; display: flex; gap: 1rem; flex-wrap: wrap; }
article { border-top: 1px solid #8888; padding: 1rem 0; }
article h2 { margin-bottom: 0.25rem; overflow-wrap: anywhere; }
dl.meta { display: grid; grid-template-columns: max-content 1fr; gap: 0.25rem 1rem; }
dl.meta dt { font-weight: 600; }
dl.meta dd { margin: 0; overflow-wrap: anywhere; }
.badge { display: inline-block; border: 2px solid currentColor; border-radius: 0.25rem;
  padding: 0 0.4rem; font-weight: 700; }
.details { white-space: pre-wrap; overflow-wrap: anywhere; }
code { overflow-wrap: anywhere; }
.empty { border: 1px solid #8888; border-radius: 0.5rem; padding: 0.5rem 1rem; }
"""


# ------------------------------------------------------------------ HTML


def page_href(lang: str, base_url: str | None, relative_prefix: str) -> str:
    if base_url is not None:
        return f"{base_url}{lang}/"
    return f"{relative_prefix}{lang}/"


def feed_href(base_url: str | None, relative_prefix: str) -> str:
    if base_url is not None:
        return base_url + FEED_NAME
    return relative_prefix + FEED_NAME


def time_html(value: str) -> str:
    shown = h(value)
    return f'<time datetime="{shown}">{shown}</time>'


def link_html(url: str, text: str) -> str:
    return f'<a href="{h(url)}" rel="noopener noreferrer">{h(text)}</a>'


def str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def severity_items(value: object) -> list[str]:
    out = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                kind = item.get("type", "")
                score = item.get("score", "")
                out.append(f"{kind}: {score}" if kind else str(score))
    return out


def range_text(rng: Mapping, t: Mapping[str, str]) -> str:
    parts = []
    events = rng.get("events")
    if isinstance(events, list):
        for event in events:
            if isinstance(event, dict):
                for key in ("introduced", "fixed", "last_affected", "limit"):
                    if key in event:
                        parts.append(f"{t[key]} {event[key]}")
    kind = rng.get("type", "")
    text = ", ".join(parts)
    return f"{text} ({kind})" if kind else text


def vex_text(entry: Mapping, lang: str, t: Mapping[str, str]) -> str:
    db = entry.get("database_specific")
    if not isinstance(db, dict):
        return ""
    vex = db.get("vilna_vex")
    if not isinstance(vex, dict):
        return ""
    status = vex.get("status")
    if not isinstance(status, str):
        return ""
    text = f"{t['status']}: {VEX_STATUS[lang].get(status, status)}"
    for key in ("justification", "action_statement", "impact_statement", "status_notes"):
        value = vex.get(key)
        if isinstance(value, str) and value:
            text += f"; {value}"
    return text


def affected_html(record: Mapping, lang: str, t: Mapping[str, str]) -> str:
    affected = record.get("affected")
    if not isinstance(affected, list) or not affected:
        return ""
    rows = []
    for entry in affected:
        if not isinstance(entry, dict):
            continue
        bits = []
        package = entry.get("package")
        if isinstance(package, dict):
            name = package.get("name", "")
            eco = package.get("ecosystem", "")
            bits.append(f"<strong>{h(name)}</strong>" + (f" ({h(eco)})" if eco else ""))
            purl = package.get("purl")
            if isinstance(purl, str) and purl:
                bits.append(f"<code>{h(purl)}</code>")
        versions = str_list(entry.get("versions"))
        if versions:
            bits.append(h(t["versions"]) + ": " + h(", ".join(versions)))
        ranges = entry.get("ranges")
        if isinstance(ranges, list):
            for rng in ranges:
                if isinstance(rng, dict):
                    text = range_text(rng, t)
                    if text:
                        bits.append(h(text))
        sev = severity_items(entry.get("severity"))
        if sev:
            bits.append(h(t["severity"]) + ": " + h("; ".join(sev)))
        vex = vex_text(entry, lang, t)
        if vex:
            bits.append(h(vex))
        rows.append("<li>" + "; ".join(bits) + "</li>")
    if not rows:
        return ""
    return f'<h3>{h(t["affected"])}</h3>\n<ul class="affected">\n' + "\n".join(rows) + "\n</ul>"


def advisory_html(record: Mapping, lang: str) -> str:
    t = TEXTS[lang]
    ident = str(record["id"])
    frag = anchor(ident)
    withdrawn = record.get("withdrawn")
    classes = "advisory withdrawn" if isinstance(withdrawn, str) else "advisory"
    out = [f'<article class="{classes}" id="{h(frag)}">']
    badge = f' <span class="badge">{h(t["withdrawn"])}</span>' if isinstance(withdrawn, str) else ""
    out.append(f'<h2><a href="#{h(frag)}">{h(ident)}</a>{badge}</h2>')
    meta = []
    aliases = str_list(record.get("aliases"))
    if aliases:
        meta.append((t["aliases"], h(", ".join(aliases))))
    published = record.get("published")
    meta.append(
        (t["published"], time_html(published) if isinstance(published, str) else h(t["none"]))
    )
    meta.append((t["modified"], time_html(str(record["modified"]))))
    if isinstance(withdrawn, str):
        meta.append((t["withdrawn"], time_html(withdrawn)))
    sev = severity_items(record.get("severity"))
    if sev:
        meta.append((t["severity"], h("; ".join(sev))))
    for key in ("related", "upstream"):
        values = str_list(record.get(key))
        if values:
            meta.append((t[key], h(", ".join(values))))
    out.append('<dl class="meta">')
    for name, value in meta:
        out.append(f"<dt>{h(name)}</dt><dd>{value}</dd>")
    out.append("</dl>")
    if isinstance(withdrawn, str):
        out.append(f"<p>{h(t['withdrawn_note'].format(date=display(withdrawn)))}</p>")
    summary = record.get("summary")
    if isinstance(summary, str) and summary:
        out.append(f"<p><strong>{h(t['summary'])}:</strong> {h(summary)}</p>")
    affected = affected_html(record, lang, t)
    if affected:
        out.append(affected)
    details = record.get("details")
    if isinstance(details, str) and details:
        out.append(f'<h3>{h(t["details"])}</h3>\n<p class="details">{h(details)}</p>')
    refs = record.get("references")
    links = []
    if isinstance(refs, list):
        for ref in refs:
            if isinstance(ref, dict) and safe_url(ref.get("url")):
                kind = ref.get("type", "")
                text = f"{ref['url']} ({kind})" if kind else str(ref["url"])
                links.append("<li>" + link_html(str(ref["url"]), text) + "</li>")
    if links:
        out.append(f'<h3>{h(t["references"])}</h3>\n<ul class="references">')
        out.extend(links)
        out.append("</ul>")
    credits = record.get("credits")
    names = []
    if isinstance(credits, list):
        for credit in credits:
            if isinstance(credit, dict) and isinstance(credit.get("name"), str):
                names.append(credit["name"])
    if names:
        out.append(f"<p><strong>{h(t['credits'])}:</strong> {h(', '.join(names))}</p>")
    out.append("</article>")
    return "\n".join(out)


def report_html(t: Mapping[str, str]) -> str:
    mail = h(REPORT_EMAIL)
    return (
        f"<p>{h(t['report'])} {link_html(REPORT_URL, t['report_link'])} "
        + t["report_mail"].format(mail=f"<code>{mail}</code>")
        + "</p>"
    )


def render_page(records: Sequence[dict], lang: str, base_url: str | None) -> str:
    t = TEXTS[lang]
    title = f"{t['title']} · {t['site']}"
    out = [
        "<!doctype html>",
        "<!-- SPDX-License-Identifier: GPL-3.0-or-later -->",
        f"<!-- Generated by {GENERATOR} from OSV records; edit the records, not this file. -->",
        f'<html lang="{lang}">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{h(title)}</title>",
        f'<meta name="description" content="{h(t["description"])}">',
    ]
    if base_url is not None:
        out.append(f'<link rel="canonical" href="{h(base_url + lang + "/")}">')
        for other in ("en", "uk", "es"):
            out.append(
                f'<link rel="alternate" hreflang="{other}" href="{h(base_url + other + "/")}">'
            )
    out.append(
        f'<link rel="alternate" type="application/atom+xml" title="{h(t["feed"])}"'
        f' href="{h(feed_href(base_url, "../"))}">'
    )
    out.append("<style>")
    out.append(CSS.rstrip("\n"))
    out.append("</style>")
    out.append("</head>")
    out.append("<body>")
    out.append(f'<a class="skip" href="#main">{h(t["skip"])}</a>')
    out.append('<main id="main"><div class="wrap">')
    out.append(f"<h1>{h(t['title'])}</h1>")
    out.append(f'<nav class="langs" aria-label="{h(t["languages"])}"><ul>')
    for other in LANGUAGES:
        current = ' aria-current="page"' if other == lang else ""
        out.append(
            f'<li><a href="{h(page_href(other, base_url, "../"))}" hreflang="{other}"'
            f' lang="{other}"{current}>{h(LANGUAGE_NAMES[other])}</a></li>'
        )
    out.append("</ul></nav>")
    out.append(
        f'<p><a href="{h(feed_href(base_url, "../"))}" type="application/atom+xml">'
        f"{h(t['feed'])}</a></p>"
    )
    if not records:
        out.append('<section class="empty">')
        out.append(f"<h2>{h(t['empty_title'])}</h2>")
        out.append(f"<p>{h(t['empty'])}</p>")
        out.append(report_html(t))
        out.append("</section>")
    else:
        out.append(f"<p>{h(t['intro'])}</p>")
        out.append(f"<p>{h(t['count'].format(n=len(records)))}</p>")
        for record in records:
            out.append(advisory_html(record, lang))
        out.append("<hr>")
        out.append(report_html(t))
    out.append("</div></main>")
    out.append("</body>")
    out.append("</html>")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ Atom


def entry_text(record: Mapping) -> str:
    lines = []
    withdrawn = record.get("withdrawn")
    if isinstance(withdrawn, str):
        lines.append(f"Withdrawn on {withdrawn}.")
    summary = record.get("summary")
    if isinstance(summary, str) and summary:
        lines.append(summary)
    aliases = str_list(record.get("aliases"))
    if aliases:
        lines.append("Other identifiers: " + ", ".join(aliases))
    sev = severity_items(record.get("severity"))
    if sev:
        lines.append("Severity: " + "; ".join(sev))
    affected = record.get("affected")
    if isinstance(affected, list):
        for entry in affected:
            if not isinstance(entry, dict):
                continue
            package = entry.get("package")
            bits = []
            if isinstance(package, dict):
                bits.append(f"{package.get('name', '')} ({package.get('ecosystem', '')})")
            versions = str_list(entry.get("versions"))
            if versions:
                bits.append("versions " + ", ".join(versions))
            ranges = entry.get("ranges")
            if isinstance(ranges, list):
                for rng in ranges:
                    if isinstance(rng, dict):
                        text = range_text(rng, TEXTS["en"])
                        if text:
                            bits.append(text)
            vex = vex_text(entry, "en", TEXTS["en"])
            if vex:
                bits.append(vex)
            if bits:
                lines.append("Affected: " + "; ".join(bits))
    details = record.get("details")
    if isinstance(details, str) and details:
        lines.append(details)
    return "\n".join(lines) if lines else str(record["id"])


def render_feed(records: Sequence[dict], updated: str, base_url: str | None, feed_id: str) -> str:
    out = [
        '<?xml version="1.0" encoding="utf-8"?>',
        "<!-- SPDX-License-Identifier: GPL-3.0-or-later -->",
        f"<!-- Generated by {GENERATOR} from OSV records; edit the records, not this file. -->",
        f'<feed xmlns="{ATOM_NS}" xml:lang="en">',
        "  <title>Vilna OS security advisories</title>",
        "  <subtitle>Published security advisories for Vilna OS, Gloxi and Sandro.</subtitle>",
        f"  <id>{x(feed_id)}</id>",
        f"  <updated>{x(updated)}</updated>",
        f'  <link rel="self" type="application/atom+xml" href={xa(feed_href(base_url, ""))}/>',
    ]
    for lang in LANGUAGES:
        out.append(
            f'  <link rel="alternate" type="text/html" hreflang="{lang}"'
            f" href={xa(page_href(lang, base_url, ''))}/>"
        )
    out.append("  <author><name>Vilna OS</name></author>")
    out.append(f"  <generator>{GENERATOR}</generator>")
    for record in records:
        ident = str(record["id"])
        withdrawn = record.get("withdrawn")
        title = ident
        summary = record.get("summary")
        if isinstance(summary, str) and summary:
            title = f"{ident}: {summary}"
        if isinstance(withdrawn, str):
            title = "[Withdrawn] " + title
        link = page_href("en", base_url, "") + "#" + anchor(ident)
        out.append("  <entry>")
        out.append(f"    <title>{x(title)}</title>")
        out.append(f"    <id>{x(feed_id + '#' + quote(ident, safe='-._'))}</id>")
        out.append(f"    <updated>{x(rfc3339(str(record['modified'])))}</updated>")
        published = record.get("published")
        if isinstance(published, str):
            out.append(f"    <published>{x(rfc3339(published))}</published>")
        out.append(f'    <link rel="alternate" type="text/html" href={xa(link)}/>')
        refs = record.get("references")
        if isinstance(refs, list):
            for ref in refs:
                if isinstance(ref, dict) and safe_url(ref.get("url")):
                    out.append(f'    <link rel="related" href={xa(ref["url"])}/>')
        out.append(f'    <summary type="text">{x(entry_text(record))}</summary>')
        out.append("  </entry>")
    out.append("</feed>")
    return "\n".join(out) + "\n"


def build(
    records: Sequence[dict], updated: str, base_url: str | None, feed_id: str
) -> dict[str, str]:
    files = {f"{lang}/index.html": render_page(records, lang, base_url) for lang in LANGUAGES}
    files[FEED_NAME] = render_feed(records, updated, base_url, feed_id)
    return files


# ------------------------------------------------------------------ output


def check_dir(path: str, what: str, *, missing_ok: bool) -> bool:
    """True if the directory exists; refuse a symlink or a non-directory."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        if missing_ok:
            return False
        raise InputError(
            _("{what} {path} does not exist").format(what=what, path=label(path))
        ) from None
    except OSError as exc:
        raise InputError(
            _("cannot use {what} {path}: {reason}").format(
                what=what, path=label(path), reason=exc.strerror
            )
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("{what} {path} is a symbolic link").format(what=what, path=label(path)))
    if not stat.S_ISDIR(info.st_mode):
        raise InputError(_("{what} {path} is not a directory").format(what=what, path=label(path)))
    return True


def check_target(path: str) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise InputError(
            _("cannot write {path}: {reason}").format(path=label(path), reason=exc.strerror)
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("{path} is a symbolic link").format(path=label(path)))
    if not stat.S_ISREG(info.st_mode):
        raise InputError(_("{path} is not a regular file").format(path=label(path)))


def prepare_output(output: str, names: Sequence[str]) -> None:
    """Check every path that will be written before anything is written."""
    parent = os.path.dirname(os.path.abspath(output))
    if not check_dir(output, "output", missing_ok=True):
        check_dir(parent, "parent of output", missing_ok=False)
    for name in names:
        parts = name.split("/")
        if len(parts) == 2:
            check_dir(os.path.join(output, parts[0]), "output folder", missing_ok=True)
        check_target(os.path.join(output, *parts))


def write_file(path: str, text: str) -> None:
    """Write a regular file; refuse to write through a symlink or into a special file."""
    check_target(path)
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_TRUNC
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as exc:
        raise InputError(
            _("cannot write {path}: {reason}").format(path=label(path), reason=exc.strerror)
        ) from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError(_("{path} is not a regular file").format(path=label(path)))
        view = memoryview(text.encode("utf-8"))
        while view:
            written = os.write(fd, view)
            view = view[written:]
    except OSError as exc:
        raise InputError(
            _("cannot write {path}: {reason}").format(path=label(path), reason=exc.strerror)
        ) from exc
    finally:
        os.close(fd)


def write_output(output: str, files: Mapping[str, str]) -> None:
    prepare_output(output, list(files))
    try:
        os.makedirs(output, exist_ok=True)
        for name in files:
            parts = name.split("/")
            if len(parts) == 2:
                os.makedirs(os.path.join(output, parts[0]), exist_ok=True)
    except OSError as exc:
        raise InputError(
            _("cannot create output {path}: {reason}").format(
                path=label(output), reason=exc.strerror
            )
        ) from exc
    for name, text in files.items():
        write_file(os.path.join(output, *name.split("/")), text)


# ------------------------------------------------------------------ CLI


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENABLE_ENV, "").strip().lower() in TRUE_VALUES


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {_('error')}: {message}", file=sys.stderr)
        raise UsageError(message)


def parser() -> Parser:
    p = Parser(
        prog="advisory_page.py",
        description="Build advisory pages (uk, en, es) and an Atom feed from OSV records"
        " (off by default).",
    )
    p.add_argument("--enable", action="store_true", help=f"turn the tool on (or {ENABLE_ENV}=1)")
    p.add_argument("--input", metavar="DIR", help="directory with OSV records (<id>.json)")
    p.add_argument("--output", metavar="DIR", help="directory for the pages and the feed")
    p.add_argument(
        "--check",
        "--dry-run",
        action="store_true",
        dest="check",
        help="build and validate, write nothing",
    )
    p.add_argument("--json", action="store_true", help="print a JSON summary on stdout")
    p.add_argument(
        "--base-url",
        metavar="URL",
        help="absolute https or http URL of the advisories folder, ending with /",
    )
    p.add_argument("--feed-id", metavar="IRI", help=f"Atom feed id (default {DEFAULT_FEED_ID})")
    p.add_argument(
        "--updated",
        metavar="TIME",
        help="feed updated time when there are no records, like 2026-12-25T10:00:00Z",
    )
    return p


def check_base_url(value: str | None) -> str | None:
    if value is None:
        return None
    if not safe_url(value) or not value.endswith("/") or "#" in value or "?" in value:
        raise UsageError(
            _("--base-url {v} must be an absolute http or https URL ending with /").format(
                v=label(value)
            )
        )
    return value


def check_feed_id(value: str | None) -> str:
    if value is None:
        return DEFAULT_FEED_ID
    try:
        parts = urlsplit(value)
    except ValueError:
        parts = None
    if (
        parts is None
        or not parts.scheme
        or len(value) > 4096
        or any(ch.isspace() or not ch.isprintable() for ch in value)
        or "#" in value
    ):
        raise UsageError(
            _("--feed-id {v} must be an absolute IRI without #").format(v=label(value))
        )
    return value


def run(args: argparse.Namespace) -> int:
    if not args.input:
        raise UsageError(_("--input DIR is required"))
    if not args.output and not args.check:
        raise UsageError(_("--output DIR is required (or use --check)"))
    base_url = check_base_url(args.base_url)
    feed_id = check_feed_id(args.feed_id)
    if args.updated is not None and (
        not osv_export.valid_timestamp(args.updated) or len(args.updated) > 64
    ):
        raise UsageError(
            _("--updated {v} must look like 2026-12-25T10:00:00Z").format(v=label(args.updated))
        )
    loaded = load_records(args.input)
    errors = list(dict.fromkeys(loaded.errors))
    records: list[dict] = []
    files: dict[str, str] = {}
    if not errors:
        records = sorted_records(loaded.records)
        updated = feed_updated(records, args.updated, os.environ)
        files = build(records, updated, base_url, feed_id)
    written = False
    if not errors and args.output and not args.check:
        write_output(args.output, files)
        written = True
    for text in errors:
        print(_("error: {text}").format(text=clean(text)), file=sys.stderr)
    for text in loaded.warnings:
        print(_("warning: {text}").format(text=clean(text)), file=sys.stderr)
    withdrawn = sum(1 for r in records if isinstance(r.get("withdrawn"), str))
    summary = {
        "files_read": loaded.files,
        "advisories": len(records),
        "withdrawn": withdrawn,
        "errors": len(errors),
        "warnings": len(loaded.warnings),
        "written": written,
        "output": sorted(files),
        "ids": [r["id"] for r in records],
    }
    if args.json:
        sys.stdout.write(json.dumps(summary, indent=2, ensure_ascii=True) + "\n")
    print(
        _("{f} files, {a} advisories: {e} errors, {w} warnings{n}").format(
            f=loaded.files,
            a=len(records),
            e=len(errors),
            w=len(loaded.warnings),
            n="" if written else _(", nothing written"),
        ),
        file=sys.stderr,
    )
    return 1 if errors else 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except UsageError:
        return 2
    except SystemExit as stop:
        return 0 if stop.code == 0 else 2
    if not (args.enable or enabled()):
        print(
            _("advisory_page is off; set {flag}=1 or pass --enable").format(flag=ENABLE_ENV),
            file=sys.stderr,
        )
        return 2
    try:
        return run(args)
    except UsageError as exc:
        print(f"advisory_page.py: {_('error')}: {exc}", file=sys.stderr)
        return 2
    except InputError as exc:
        print(f"advisory_page.py: {_('error')}: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 2


if __name__ == "__main__":
    sys.exit(main())
