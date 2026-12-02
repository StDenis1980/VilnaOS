# SPDX-License-Identifier: GPL-3.0-or-later
"""Signing in to a cloud account from the window, without a terminal (ADR 0036, 6).

Two programs, two sign-ins, both in the person's own browser:

- ``rclone config create`` starts a small web server on 127.0.0.1 and prints a link to
  it; rclone tries to open the browser itself and the window opens the link too (so it
  opens even where rclone cannot), the person signs in, and rclone keeps the token in
  our own ``rclone.conf``. ``config create`` takes the default answers (the personal
  drive of the account).
- ``onedrive --auth-files AUTH:RESPONSE`` writes the sign-in link to AUTH and waits for
  the address the browser ends on in RESPONSE; the window opens the link, and the
  person pastes that address back.

The tokens are written by the programs into files only the person can read; this
module never reads them. Only the person signs in: the MCP server offers no tool for it.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from vilna_cloudfolders import oauth, plan
from vilna_cloudfolders.settings import Account

if TYPE_CHECKING:
    from vilna_cloudfolders.service import CloudFolders

RCLONE_LINK = re.compile(r"(http://127\.0\.0\.1:\d+/auth\?state=[A-Za-z0-9_\-]+)")
# Where the Microsoft sign-in ends for the onedrive client (its "native client" address).
RESPONSE_PREFIXES = (
    "https://login.microsoftonline.com/common/oauth2/nativeclient?",
    "https://login.live.com/oauth20_desktop.srf?",
)
AUTH_PREFIX = "https://login.microsoftonline.com/"
WAIT_SECONDS = 600
MAX_URL = 8192


class SignInError(Exception):
    """The sign-in did not finish; the message says why."""


def rclone_link(line: str) -> str | None:
    """The local sign-in link rclone prints, or None."""
    m = RCLONE_LINK.search(line)
    return m.group(1) if m else None


def response_looks_right(text: str) -> bool:
    """Whether the pasted address is where the Microsoft sign-in ends, with a code."""
    text = text.strip()
    return (
        len(text) <= MAX_URL
        and text.startswith(RESPONSE_PREFIXES)
        and "code=" in text
        and not any(c.isspace() or ord(c) < 0x20 for c in text)
    )


def sign_in_rclone(account: Account, open_link: Callable[[str], None]) -> None:
    """Run ``rclone config create`` and open its sign-in link; returns when it is done."""
    conf = plan.rclone_config_path(account)
    conf.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        p = subprocess.Popen(
            [
                "rclone", "config", "create", account.id, account.kind,
                "--config", str(conf),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )  # fmt: skip
    except FileNotFoundError:
        raise SignInError("rclone is not installed") from None
    opened = False
    assert p.stdout is not None
    for line in p.stdout:
        link = rclone_link(line)
        if link and not opened:
            open_link(link)
            opened = True
    if p.wait() != 0:
        raise SignInError("the sign-in for on-demand folders did not finish")


def sign_in_onedrive(
    account: Account,
    open_link: Callable[[str], None],
    ask_response: Callable[[], str | None],
    wait: float = WAIT_SECONDS,
) -> None:
    """Run ``onedrive --auth-files``: open the link it writes, hand back the pasted address."""
    confdir = account.confdir()
    confdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="vilna-cloud-signin-") as tmp:
        auth, response = Path(tmp) / "auth", Path(tmp) / "response"
        try:
            p = subprocess.Popen(
                [
                    "onedrive", "--confdir", str(confdir),
                    "--auth-files", f"{auth}:{response}", "--display-sync-status",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )  # fmt: skip
        except FileNotFoundError:
            raise SignInError("onedrive is not installed") from None
        try:
            link = _wait_for_link(auth, p, wait)
            if link is None:
                if p.poll() == 0 and (confdir / "refresh_token").is_file():
                    return  # already signed in
                raise SignInError("the sign-in link did not appear")
            open_link(link)
            answer = ask_response()
            if answer is None:
                raise SignInError("sign-in cancelled")
            if not response_looks_right(answer):
                raise SignInError("that is not the address the sign-in ends on")
            response.write_text(answer.strip(), encoding="utf-8")
            # After the token is written the client goes on to look at the whole
            # account, which can take hours; the sign-in is done once the token is there.
            if not _wait_for_token(confdir / "refresh_token", p, wait):
                code = p.poll()
                if code is None:
                    raise SignInError("the sign-in took too long")
                raise SignInError(f"the sign-in for folders kept here did not finish ({code})")
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=10)  # reap it, so no defunct process stays behind
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()


def _wait_for_token(token: Path, p: subprocess.Popen, wait: float) -> bool:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if token.is_file():
            return True
        if p.poll() is not None:
            return token.is_file()
        time.sleep(0.2)
    return token.is_file()


def _wait_for_link(auth: Path, p: subprocess.Popen, wait: float) -> str | None:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            text = auth.read_text(encoding="utf-8").strip()
        except OSError:
            text = ""
        if text.startswith(AUTH_PREFIX) and len(text) <= MAX_URL:
            return text
        if p.poll() is not None:
            return None
        time.sleep(0.2)
    return None


def sign_in_account(
    cf: CloudFolders,
    account_id: str | None,
    open_link: Callable[[str], None],
    ask_response: Callable[[], str | None],
) -> dict[str, Any]:
    """Sign the account in and start its services.

    With Vilna's own Microsoft application (:mod:`vilna_cloudfolders.oauth`) the person
    signs in once and copies nothing; without it, each program signs in on its own.
    """
    account = cf.load().get(account_id)
    client_id = oauth.app_id()
    account = cf.set_app_id(account.id, client_id)
    cf.write_files(account)
    if client_id:
        try:
            oauth.sign_in(account, client_id, open_link)
        except oauth.OAuthError as e:
            raise SignInError(str(e)) from None
    else:
        sign_in_rclone(account, open_link)
        sign_in_onedrive(account, open_link, ask_response)
    return cf.apply(account)
