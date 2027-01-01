# SPDX-License-Identifier: Apache-2.0
"""Read-only Matrix client for the prototype MCP server (issue #661).

Only three things are read from a Matrix homeserver, all with HTTP GET on the
client-server API: the joined rooms, the state of a room (its name and whether
it is encrypted) and a page of a room's timeline. Every request goes through
one function that refuses any path outside that list, so nothing here can
send, join, invite, redact or mark a message read.

The access token comes from ``VILNA_MATRIX_TOKEN`` or from the file named by
``VILNA_MATRIX_TOKEN_FILE``. It is sent only in the ``Authorization`` header,
never in a URL, and it is removed from every error message.

Messages are other people's text: HTML is reduced to the text a person would
see, control and direction-changing characters are removed, and the result is
returned as data. An encrypted event (``m.room.encrypted``) is never guessed:
it is returned with ``readable: false``.
"""

from __future__ import annotations

import json
import os
import re
import stat
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from html.parser import HTMLParser
from typing import Any, Protocol
from urllib.parse import quote, urlencode, urlsplit

ENABLE_ENV = "VILNA_MCP_MATRIX"
HOMESERVER_ENV = "VILNA_MATRIX_HOMESERVER"
TOKEN_ENV = "VILNA_MATRIX_TOKEN"
TOKEN_FILE_ENV = "VILNA_MATRIX_TOKEN_FILE"

API = "/_matrix/client/v3"
TIMEOUT = 15.0
MAX_RESPONSE = 4 * 1024 * 1024
MAX_TOKEN = 4096
MAX_TOKEN_FILE = 8192
MAX_URL = 2048
MAX_ROOM_ID = 255
MAX_QUERY = 200
MAX_PAGE_TOKEN = 1024
MAX_TEXT = 20_000
MAX_NAME = 200
DEFAULT_LIMIT = 20
MAX_LIMIT = 50
MAX_ROOMS_SCANNED = 20
SEARCH_PAGE = 50

ROOM_ID = re.compile(r"^![^\s:/?#%]{1,200}(?::[^\s:/?#%]{1,200})?$")
PAGE_TOKEN = re.compile(r"^[A-Za-z0-9_.~=+/\-]{1,1024}$")
# The only paths this client may ask for, all read-only.
ALLOWED_PATHS = (
    re.compile(r"^/_matrix/client/v3/joined_rooms$"),
    re.compile(r"^/_matrix/client/v3/rooms/[^/]+/messages$"),
    re.compile(r"^/_matrix/client/v3/rooms/[^/]+/state/m\.room\.(name|encryption)/$"),
)
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

# Characters that change how text is shown without being visible: C0/C1
# controls (except tab and newline), bidi overrides and isolates, zero-width
# and tag characters. They are a channel for hidden instructions.
_INVISIBLE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u00ad\u200b-\u200f"
    "\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]"
)


class MatrixError(Exception):
    """A problem the caller can read; never contains the access token."""


class NotFound(MatrixError):
    """The homeserver answered 404."""


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(ENABLE_ENV) == "1"


class Transport(Protocol):
    def get(self, url: str, headers: dict[str, str], *, timeout: float, max_bytes: int) -> Any:
        """Return an object with ``status`` and ``body``; raise ``MatrixError`` on failure."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        # A redirect could send the Authorization header to another host.
        raise MatrixError(f"the homeserver answered with a redirect ({code}), which is refused")


class _Reply:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self.body = body


class UrllibTransport:
    """Plain HTTPS with urllib; redirects refused, body size limited."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_NoRedirects)

    def get(self, url: str, headers: dict[str, str], *, timeout: float, max_bytes: int) -> _Reply:
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with self._opener.open(request, timeout=timeout) as reply:
                return _Reply(reply.status, _read_limited(reply.read, max_bytes))
        except urllib.error.HTTPError as e:
            try:
                body = _read_limited(e.read, max_bytes)
            except MatrixError:
                body = b""
            return _Reply(e.code, body)
        except MatrixError:
            raise
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise MatrixError(f"the homeserver could not be reached ({type(e).__name__})") from None


def _read_limited(read: Callable[[int], bytes], max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        piece = read(min(65536, max_bytes + 1 - total))
        if not piece:
            break
        total += len(piece)
        if total > max_bytes:
            raise MatrixError(f"the homeserver answer is larger than {max_bytes} bytes")
        chunks.append(piece)
    return b"".join(chunks)


def check_homeserver(url: str) -> str:
    """``https://host[:port]`, or plain http only to this computer; no path."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL:
        raise MatrixError(f"{HOMESERVER_ENV} is not set to a homeserver URL")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        raise MatrixError(f"{HOMESERVER_ENV} is not a valid URL") from None
    if not host or parts.username is not None or parts.password is not None:
        raise MatrixError(f"{HOMESERVER_ENV} must be a URL without a user name or password")
    if parts.query or parts.fragment or parts.path not in ("", "/"):
        raise MatrixError(f"{HOMESERVER_ENV} must be a URL without a path, query or fragment")
    if parts.scheme == "http" and host not in LOCAL_HOSTS:
        raise MatrixError(f"{HOMESERVER_ENV} must use https (plain http only to this computer)")
    if parts.scheme not in ("http", "https"):
        raise MatrixError(f"{HOMESERVER_ENV} must use https")
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc += f":{port}"
    return f"{parts.scheme}://{netloc}"


def _check_token(token: str) -> str:
    token = token.strip()
    if not token:
        raise MatrixError("the Matrix access token is empty")
    if len(token) > MAX_TOKEN:
        raise MatrixError("the Matrix access token is too long")
    if any(not 0x21 <= ord(c) <= 0x7E for c in token):
        raise MatrixError("the Matrix access token has characters that are not allowed")
    return token


def load_token(environ: Mapping[str, str] | None = None) -> str:
    """From the file named by ``VILNA_MATRIX_TOKEN_FILE``, else from ``VILNA_MATRIX_TOKEN``."""
    env = os.environ if environ is None else environ
    path = env.get(TOKEN_FILE_ENV, "")
    if path:
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK)
        except OSError:
            raise MatrixError(f"the file named by {TOKEN_FILE_ENV} cannot be opened") from None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise MatrixError(f"the file named by {TOKEN_FILE_ENV} is not a regular file")
            if info.st_mode & 0o077:
                raise MatrixError(
                    f"the file named by {TOKEN_FILE_ENV} can be read by others (use chmod 600)"
                )
            if info.st_size > MAX_TOKEN_FILE:
                raise MatrixError(f"the file named by {TOKEN_FILE_ENV} is too large")
            data = os.read(fd, MAX_TOKEN_FILE + 1)
        except OSError:
            raise MatrixError(f"the file named by {TOKEN_FILE_ENV} cannot be read") from None
        finally:
            os.close(fd)
        try:
            return _check_token(data.decode("utf-8"))
        except UnicodeDecodeError:
            raise MatrixError(f"the file named by {TOKEN_FILE_ENV} is not UTF-8") from None
    token = env.get(TOKEN_ENV, "")
    if not token:
        raise MatrixError(f"no Matrix access token: set {TOKEN_FILE_ENV} or {TOKEN_ENV}")
    return _check_token(token)


# --- text -------------------------------------------------------------------

_VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
)
_BREAK = frozenset({"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"})
_SKIP = frozenset({"script", "style", "head", "title", "template", "noscript"})
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0+(px|em|%)?\s*(;|$)"
    r"|opacity\s*:\s*0+(\.0+)?\s*(;|$)",
    re.IGNORECASE,
)


class _ToText(HTMLParser):
    """Matrix HTML (formatted_body) to the text a person would see."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._open: list[tuple[str, bool]] = []

    def _hidden(self) -> bool:
        return any(h for _, h in self._open)

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag == "mx-reply":
            # The quoted earlier message is not this message.
            self._open.append((tag, True))
            return
        if tag in _BREAK and not self._hidden():
            self.parts.append("\n")
        if tag in _VOID:
            if tag == "img" and not self._hidden():
                alt = dict(attrs).get("alt")
                if alt:
                    self.parts.append(alt)
            return
        values = {k: (v or "") for k, v in attrs}
        hides = (
            tag in _SKIP
            or "hidden" in values
            or values.get("aria-hidden", "").lower() == "true"
            or bool(_HIDDEN_STYLE.search(values.get("style", "")))
        )
        self._open.append((tag, hides))

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        if tag in _BREAK and not self._hidden():
            self.parts.append("\n")
        elif tag == "img" and not self._hidden():
            alt = dict(attrs).get("alt")
            if alt:
                self.parts.append(alt)

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self._open) - 1, -1, -1):
            if self._open[i][0] == tag:
                del self._open[i:]
                break
        if tag in _BREAK and not self._hidden():
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden():
            self.parts.append(data)


def clean_text(text: str) -> str:
    text = _INVISIBLE.sub("", text).replace("\u00a0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.replace("\r", "\n").split("\n")]
    return re.sub(r"\n{2,}", "\n", "\n".join(lines)).strip()


def html_to_text(html: str) -> str:
    parser = _ToText()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 - broken HTML still gives what was read
        pass
    return clean_text("".join(parser.parts))


def message_text(content: Mapping[str, Any]) -> str:
    """Plain body if there is one, else the formatted body reduced to text."""
    body = content.get("body")
    if isinstance(body, str) and body.strip():
        return clean_text(body)
    formatted = content.get("formatted_body")
    if content.get("format") == "org.matrix.custom.html" and isinstance(formatted, str):
        return html_to_text(formatted)
    return ""


def _clip(text: str, limit: int) -> tuple[str, bool]:
    return (text[:limit], True) if len(text) > limit else (text, False)


# --- client -----------------------------------------------------------------


def _limit(value: Any) -> int:
    if value is None:
        return DEFAULT_LIMIT
    if isinstance(value, bool) or not isinstance(value, int):
        raise MatrixError("'limit' must be an integer")
    if not 1 <= value <= MAX_LIMIT:
        raise MatrixError(f"'limit' must be between 1 and {MAX_LIMIT}")
    return value


def _room(room_id: Any) -> str:
    if not isinstance(room_id, str) or len(room_id) > MAX_ROOM_ID or not ROOM_ID.match(room_id):
        raise MatrixError("'room_id' must be a room id such as !abc:example.org")
    return room_id


class MatrixClient:
    def __init__(
        self,
        homeserver: str,
        token: str,
        transport: Transport | None = None,
        *,
        timeout: float = TIMEOUT,
    ) -> None:
        self.homeserver = check_homeserver(homeserver)
        self._token = _check_token(token)
        self.transport: Any = transport if transport is not None else UrllibTransport()
        self.timeout = timeout

    def __repr__(self) -> str:
        return f"MatrixClient({self.homeserver!r})"

    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "[token]")

    def _get(self, path: str, query: Mapping[str, str] | None = None) -> Any:
        """The single place that talks to the homeserver: GET on allowed paths only."""
        if not any(p.match(path) for p in ALLOWED_PATHS):
            raise MatrixError("this path is not one of the read-only Matrix paths")
        url = self.homeserver + path
        if query:
            url += "?" + urlencode(query)
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        try:
            reply = self.transport.get(url, headers, timeout=self.timeout, max_bytes=MAX_RESPONSE)
        except MatrixError as e:
            raise MatrixError(self._scrub(str(e))) from None
        except Exception as e:  # noqa: BLE001 - never leak details that may hold the token
            raise MatrixError(self._scrub(f"request failed ({type(e).__name__})")) from None
        status = getattr(reply, "status", 0)
        body = getattr(reply, "body", b"")
        if not isinstance(status, int):
            raise MatrixError("the homeserver answer has no status")
        if status == 404:
            raise NotFound("not found on the homeserver")
        if status in (401, 403):
            raise MatrixError("the homeserver refused the access token or the access")
        if status == 429:
            raise MatrixError("the homeserver asks to slow down (too many requests)")
        if status != 200:
            raise MatrixError(f"the homeserver answered with status {status}")
        if not isinstance(body, bytes) or len(body) > MAX_RESPONSE:
            raise MatrixError("the homeserver answer is too large")
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise MatrixError("the homeserver answer is not valid JSON") from None
        if not isinstance(data, dict):
            raise MatrixError("the homeserver answer is not a JSON object")
        return data

    def _state(self, room_id: str, kind: str) -> dict | None:
        path = f"{API}/rooms/{quote(room_id, safe='')}/state/{kind}/"
        try:
            return self._get(path)
        except NotFound:
            return None

    def _room_info(self, room_id: str) -> dict[str, Any]:
        name_state = self._state(room_id, "m.room.name")
        name = name_state.get("name") if isinstance(name_state, dict) else None
        enc = self._state(room_id, "m.room.encryption")
        return {
            "room_id": room_id,
            "name": clean_text(name)[:MAX_NAME] if isinstance(name, str) else None,
            "encrypted": isinstance(enc, dict) and bool(enc.get("algorithm")),
        }

    def joined_room_ids(self) -> list[str]:
        data = self._get(f"{API}/joined_rooms")
        rooms = data.get("joined_rooms")
        if not isinstance(rooms, list):
            raise MatrixError("the homeserver answer has no list of joined rooms")
        return [
            r for r in rooms if isinstance(r, str) and len(r) <= MAX_ROOM_ID and ROOM_ID.match(r)
        ]

    def list_rooms(self, limit: Any = None, offset: Any = None) -> dict[str, Any]:
        limit = _limit(limit)
        if offset is None:
            offset = 0
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise MatrixError("'offset' must be a whole number, 0 or more")
        ids = self.joined_room_ids()
        page = ids[offset : offset + limit]
        return {
            "rooms": [self._room_info(r) for r in page],
            "total": len(ids),
            "next_offset": offset + limit if offset + limit < len(ids) else None,
        }

    def _messages(
        self, room_id: str, limit: int, from_token: str | None
    ) -> tuple[list[dict], str | None]:
        query = {
            "dir": "b",
            "limit": str(limit),
            "filter": json.dumps({"types": ["m.room.message", "m.room.encrypted"]}),
        }
        if from_token is not None:
            query["from"] = from_token
        data = self._get(f"{API}/rooms/{quote(room_id, safe='')}/messages", query)
        chunk = data.get("chunk")
        if not isinstance(chunk, list):
            raise MatrixError("the homeserver answer has no list of events")
        end = data.get("end")
        return [e for e in chunk if isinstance(e, dict)], end if isinstance(end, str) else None

    @staticmethod
    def _event(event: Mapping[str, Any], room_encrypted: bool) -> dict[str, Any] | None:
        kind = event.get("type")
        sender = event.get("sender")
        ts = event.get("origin_server_ts")
        event_id = event.get("event_id")
        out: dict[str, Any] = {
            "event_id": event_id[:MAX_ROOM_ID] if isinstance(event_id, str) else None,
            "sender": sender[:MAX_ROOM_ID] if isinstance(sender, str) else None,
            "time_ms": ts if isinstance(ts, int) and not isinstance(ts, bool) else None,
        }
        content = event.get("content")
        if kind == "m.room.encrypted":
            out.update(
                readable=False,
                encrypted=True,
                text=None,
                note="encrypted message: this prototype cannot decrypt it",
            )
            return out
        if kind != "m.room.message" or not isinstance(content, dict):
            return None
        unsigned = event.get("unsigned")
        if isinstance(unsigned, dict) and "redacted_because" in unsigned:
            return None
        text, truncated = _clip(message_text(content), MAX_TEXT)
        msgtype = content.get("msgtype")
        out.update(
            readable=True,
            encrypted=room_encrypted,
            msgtype=msgtype[:64] if isinstance(msgtype, str) else None,
            text=text,
            text_truncated=truncated,
        )
        return out

    def read_messages(self, room_id: Any, limit: Any = None, from_token: Any = None) -> dict:
        room_id = _room(room_id)
        limit = _limit(limit)
        if from_token is not None and (
            not isinstance(from_token, str)
            or len(from_token) > MAX_PAGE_TOKEN
            or not PAGE_TOKEN.match(from_token)
        ):
            raise MatrixError("'from_token' is not a page token from an earlier answer")
        info = self._room_info(room_id)
        events, end = self._messages(room_id, limit, from_token)
        messages = [m for m in (self._event(e, info["encrypted"]) for e in events) if m]
        return {
            "room": info,
            "messages": messages,
            "unreadable_encrypted": sum(1 for m in messages if not m["readable"]),
            "next_token": end
            if end and len(end) <= MAX_PAGE_TOKEN and PAGE_TOKEN.match(end)
            else None,
        }

    def search_messages(self, query: Any, room_id: Any = None, limit: Any = None) -> dict:
        if not isinstance(query, str) or not query.strip():
            raise MatrixError("'query' must be a non-empty text")
        if len(query) > MAX_QUERY:
            raise MatrixError(f"'query' must be at most {MAX_QUERY} characters")
        limit = _limit(limit)
        words = query.casefold().split()
        if room_id is not None:
            rooms = [_room(room_id)]
            skipped_rooms = 0
        else:
            joined = self.joined_room_ids()
            rooms = joined[:MAX_ROOMS_SCANNED]
            skipped_rooms = len(joined) - len(rooms)
        found: list[dict] = []
        encrypted_rooms: list[str] = []
        unreadable = 0
        for rid in rooms:
            info = self._room_info(rid)
            if info["encrypted"]:
                encrypted_rooms.append(rid)
            events, _ = self._messages(rid, SEARCH_PAGE, None)
            for e in events:
                m = self._event(e, info["encrypted"])
                if m is None:
                    continue
                if not m["readable"]:
                    unreadable += 1
                    continue
                text = m["text"].casefold()
                if all(w in text for w in words) and len(found) < limit:
                    found.append({**m, "room_id": rid, "room_name": info["name"]})
        return {
            "query": query,
            "messages": found,
            "rooms_searched": len(rooms),
            "rooms_not_searched": skipped_rooms,
            "encrypted_rooms": encrypted_rooms,
            "unreadable_encrypted": unreadable,
            "note": (
                "encrypted messages cannot be searched; only the latest "
                f"{SEARCH_PAGE} events of each room were looked at"
            ),
        }


def client_from_env(
    environ: Mapping[str, str] | None = None, transport: Transport | None = None
) -> MatrixClient:
    env = os.environ if environ is None else environ
    homeserver = check_homeserver(env.get(HOMESERVER_ENV, ""))
    return MatrixClient(homeserver, load_token(env), transport)
