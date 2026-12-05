# SPDX-License-Identifier: GPL-3.0-or-later
"""One sign-in for both programs, through the Tinta Drive application (ADR 0036, 6).

With the Tinta Drive application id (a public client: no secret), the window
signs in itself, the way desktop programs do:

1. it opens Microsoft's sign-in page in the person's browser, with PKCE and a
   ``http://localhost:<port>`` address to come back to;
2. a small server on the loopback address takes the code the browser comes back
   with, once, and checks the ``state``;
3. the code is exchanged for tokens; a second, separate refresh token is taken from
   the first, so ``rclone`` and ``onedrive`` each keep their own;
4. ``rclone.conf`` gets a section for the account (with the drive id from Microsoft
   Graph) and the ``onedrive`` client gets its ``refresh_token`` file; the
   ``onedrive`` configuration names the same application id (``plan.onedrive_config``).

Nothing is copied by hand. The tokens are written only into files the person alone can
read, and nothing here logs or returns them.
"""

from __future__ import annotations

import base64
import configparser
import contextlib
import datetime as dt
import hashlib
import html
import json
import os
import secrets
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from vilna_cloudfolders import plan
from vilna_cloudfolders.i18n import _
from vilna_cloudfolders.settings import APP_ID_RE as APP_ID
from vilna_cloudfolders.settings import Account, write_private

AUTHORITY = "https://login.microsoftonline.com/common/oauth2/v2.0"
GRAPH_DRIVE = "https://graph.microsoft.com/v1.0/me/drive"
SCOPES = "Files.ReadWrite.All Sites.ReadWrite.All offline_access User.Read"
WAIT_SECONDS = 600
HTTP_TIMEOUT = 30.0

# "Tinta Drive", the Tinta Office application in Microsoft Entra (a public client, no
# secret), registered 2.12.2026. The environment variable lets a test machine try
# another id.
VILNA_APP_ID = "eb8b6f80-d933-4de3-87f6-2dab35931246"

Post = Callable[[str, dict[str, str]], dict[str, Any]]
Get = Callable[[str, str], dict[str, Any]]


class OAuthError(Exception):
    """The sign-in did not finish; the message says why (never a token)."""


def app_id() -> str:
    value = os.environ.get("VILNA_CLOUD_APP_ID", "").strip() or VILNA_APP_ID
    return value if APP_ID.match(value) else ""


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def authorize_url(client_id: str, redirect: str, state: str, challenge: str) -> str:
    query = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect,
            "response_mode": "query",
            "scope": SCOPES,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
    )
    return f"{AUTHORITY}/authorize?{query}"


class _Catch:
    """What the browser came back with: one answer, then the servers stop."""

    def __init__(self, state: str) -> None:
        self.state = state
        self.code: str | None = None
        self.error: str | None = None
        self.done = threading.Event()

    def take(self, query: dict[str, list[str]]) -> bool:
        """Record an answer; False for a request that is not ours (wrong state, favicon)."""
        if query.get("state", [""])[0] != self.state:
            return False
        if "code" in query:
            self.code = query["code"][0]
        else:
            desc = query.get("error_description", query.get("error", ["unknown"]))[0]
            self.error = desc.splitlines()[0][:200]
        self.done.set()
        return True


def _handler(catch: _Catch) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            ours = catch.take(query)
            if not ours:
                self.send_response(404)
                self.end_headers()
                return
            text = (
                _("Signed in. You can close this tab and go back to Cloud Folders.")
                if catch.code
                else _("The sign-in did not finish. Go back to Cloud Folders and try again.")
            )
            body = (
                '<!doctype html><meta charset="utf-8"><title>Tinta Drive</title>'
                f'<p style="font:1.2em sans-serif;margin:3em">{html.escape(text)}</p>'
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:  # the query holds the code: never log it
            pass

    return Handler


class _V6Server(HTTPServer):
    address_family = socket.AF_INET6


def _listen(catch: _Catch) -> tuple[list[HTTPServer], int]:
    """Loopback servers on one free port: 127.0.0.1, and ::1 where there is IPv6."""
    handler = _handler(catch)
    v4 = HTTPServer(("127.0.0.1", 0), handler)
    port = v4.server_address[1]
    servers: list[HTTPServer] = [v4]
    with contextlib.suppress(OSError):  # no IPv6 loopback: browsers use 127.0.0.1
        servers.append(_V6Server(("::1", port), handler))
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return servers, port


def _post(url: str, form: dict[str, str]) -> dict[str, Any]:
    data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    return _send(req)


def _get(url: str, access_token: str) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"})
    return _send(req)


def _send(req: urllib.request.Request) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:  # noqa: S310 - https only
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8")).get("error_description", "")
        except (ValueError, OSError):
            detail = ""
        raise OAuthError(f"Microsoft refused the sign-in ({e.code}) {detail[:200]}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise OAuthError(f"Microsoft could not be reached: {e}") from None


def _tokens(answer: dict[str, Any]) -> dict[str, Any]:
    if not answer.get("access_token") or not answer.get("refresh_token"):
        raise OAuthError("Microsoft gave no token (is offline_access allowed?)")
    return answer


def rclone_token(answer: dict[str, Any], now: dt.datetime | None = None) -> str:
    """The token in the form rclone keeps in its configuration."""
    now = now or dt.datetime.now(dt.UTC)
    expiry = now + dt.timedelta(seconds=int(answer.get("expires_in", 3600)))
    return json.dumps(
        {
            "access_token": answer["access_token"],
            "token_type": "Bearer",
            "refresh_token": answer["refresh_token"],
            "expiry": expiry.isoformat(timespec="seconds").replace("+00:00", "Z"),
        },
        separators=(",", ":"),
    )


def write_rclone(account: Account, client_id: str, token: str, drive: dict[str, Any]) -> None:
    """Put the account's section into our rclone.conf; other sections stay as they are."""
    path: Path = plan.rclone_config_path(account)
    conf = configparser.RawConfigParser()
    try:
        conf.read_string(path.read_text(encoding="utf-8"))
    except (OSError, configparser.Error):
        conf = configparser.RawConfigParser()
    if conf.has_section(account.id):
        conf.remove_section(account.id)
    conf.add_section(account.id)
    drive_type = str(drive.get("driveType", "personal"))
    for key, value in (
        ("type", "onedrive"),
        ("client_id", client_id),
        ("token", token),
        ("drive_id", str(drive.get("id", ""))),
        ("drive_type", drive_type),
    ):
        conf.set(account.id, key, value)
    lines = []
    for section in conf.sections():
        lines.append(f"[{section}]")
        lines += [f"{k} = {v}" for k, v in conf.items(section)]
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_private(path, "\n".join(lines))


def sign_in(
    account: Account,
    client_id: str,
    open_link: Callable[[str], None],
    *,
    post: Post = _post,
    get: Get = _get,
    wait: float = WAIT_SECONDS,
) -> None:
    """Sign in once in the browser and give rclone and onedrive each their own token."""
    if not APP_ID.match(client_id):
        raise OAuthError("Vilna's application id is not set")
    state = secrets.token_urlsafe(24)
    verifier, challenge = _pkce()
    catch = _Catch(state)
    servers, port = _listen(catch)
    redirect = f"http://localhost:{port}"
    try:
        open_link(authorize_url(client_id, redirect, state, challenge))
        if not catch.done.wait(wait):
            raise OAuthError("the sign-in took too long")
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
    if catch.error or not catch.code:
        raise OAuthError(f"the sign-in did not finish: {catch.error or 'no code'}")
    first = _tokens(
        post(
            f"{AUTHORITY}/token",
            {
                "client_id": client_id,
                "grant_type": "authorization_code",
                "code": catch.code,
                "redirect_uri": redirect,
                "code_verifier": verifier,
                "scope": SCOPES,
            },
        )
    )
    # A second refresh token, so each program renews its own and neither one's
    # renewal can leave the other with a token Microsoft has replaced.
    second = _tokens(
        post(
            f"{AUTHORITY}/token",
            {
                "client_id": client_id,
                "grant_type": "refresh_token",
                "refresh_token": first["refresh_token"],
                "scope": SCOPES,
            },
        )
    )
    drive = get(GRAPH_DRIVE, first["access_token"])
    write_rclone(account, client_id, rclone_token(first), drive)
    confdir = account.confdir()
    confdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_private(confdir / "refresh_token", second["refresh_token"])
