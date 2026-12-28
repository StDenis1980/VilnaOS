# SPDX-License-Identifier: GPL-3.0-or-later
"""Where Gloxi searches the web: the person's SearXNG instance or their Brave key.

The window "Web search" stores it in GNOME Keyring with ``secret-tool``, under
the names ``mcp/websearch`` reads (``searxng_login.py``, ``brave.py``). A secret
goes to ``secret-tool`` on stdin, never on the command line, and this module
never hands a stored password or key back. No GTK here.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable
from gettext import gettext as _
from pathlib import Path
from urllib.parse import urlsplit

# The instance of Vilna's testers (infra/searxng/TESTERS.md).
TESTERS_URL = "https://search.vilnaos.com"
# Read by the unit of the search program; an address here wins over the keyring.
SYSTEM_ENV_FILE = Path("/etc/vilna/websearch.env")

# The same shapes as searxng_login.py and brave.py accept.
_LOGIN = re.compile(r"^[A-Za-z0-9._-]{1,64}:[A-Za-z0-9._~+/=-]{12,200}$")
_KEY = re.compile(r"^[A-Za-z0-9._~+/=-]{8,200}$")

Runner = Callable[..., subprocess.CompletedProcess]


class SearchAccessError(Exception):
    """A message for the person."""


def available() -> bool:
    return shutil.which("secret-tool") is not None


def _secret_tool(run: Runner, *args: str, text: str | None = None) -> subprocess.CompletedProcess:
    try:
        return run(("secret-tool", *args), input=text, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        pass  # raised below, so that no traceback keeps what the keyring printed
    raise SearchAccessError(_("The GNOME keyring did not answer."))


def _item(provider: str) -> tuple[str, ...]:
    return ("service", "vilna-websearch", "provider", provider)


def _lookup(run: Runner, provider: str) -> str:
    done = _secret_tool(run, "lookup", *_item(provider))
    return done.stdout.strip() if done.returncode == 0 else ""


def _store(run: Runner, provider: str, label: str, secret: str) -> None:
    done = _secret_tool(run, "store", f"--label={label}", *_item(provider), text=secret)
    if done.returncode != 0:
        raise SearchAccessError(_("Could not save it in the GNOME keyring."))


def _clear(run: Runner, provider: str) -> None:
    _secret_tool(run, "clear", *_item(provider))
    if _lookup(run, provider):
        raise SearchAccessError(_("Could not remove it from the GNOME keyring."))


def check_address(url: str) -> str:
    url = url.strip()
    try:
        parts = urlsplit(url)
        ok = (
            parts.scheme == "https"
            and bool(parts.hostname)
            and parts.username is None
            and parts.port in (None, 443)
            and not parts.query
            and not parts.fragment
            and not any(c.isspace() for c in url)
        )
    except ValueError:
        ok = False
    if not ok:
        raise SearchAccessError(_("The address must start with https://."))
    return url


def save_searxng(url: str, name: str, password: str, run: Runner = subprocess.run) -> None:
    """An instance, with a name and password or, for one that asks for none, without.

    The window never shows the stored login again, so empty fields keep it for the
    stored address and are refused for another one; only ``forget`` erases it.
    """
    url = check_address(url)
    name, password = name.strip(), password.strip()
    login = f"{name}:{password}" if name or password else ""
    if login and not _LOGIN.fullmatch(login):
        raise SearchAccessError(
            _("Enter the name and the password as you got them: at least 12 characters, no spaces.")
        )
    if not login and _lookup(run, "searxng"):
        if _lookup(run, "searxng-url") == url:
            return
        raise SearchAccessError(
            _("Enter the name and the password for this address, or press Remove first.")
        )
    # The old address goes first, so that a new login never reaches it.
    _clear(run, "searxng-url")
    if login:
        _store(run, "searxng", "Vilna search", login)
    _store(run, "searxng-url", "Vilna search address", url)


def save_brave(key: str, run: Runner = subprocess.run) -> None:
    key = key.strip()
    if not _KEY.fullmatch(key):
        raise SearchAccessError(_("This is not a valid API key."))
    _store(run, "brave", "Brave Search API", key)
    _clear(run, "searxng-url")


def forget(run: Runner = subprocess.run) -> None:
    for provider in ("searxng-url", "searxng", "brave"):
        _clear(run, provider)


def saved(run: Runner = subprocess.run) -> tuple[str, str]:
    """``("searxng", url)``, ``("brave", "")`` or ``("", "")`` when nothing is stored."""
    url = _lookup(run, "searxng-url")
    if url:
        return "searxng", url
    return ("brave", "") if _lookup(run, "brave") else ("", "")


def system_address(path: Path | None = None) -> str:
    """The address the administrator set for the whole computer, or an empty string."""
    try:
        text = (path or SYSTEM_ENV_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    found = ""
    for line in text.splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name == "VILNA_SEARXNG_URL":
            found = value.strip().strip("\"'")
    return found
