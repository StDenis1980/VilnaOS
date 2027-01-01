# SPDX-License-Identifier: GPL-3.0-or-later
"""How Gloxi reaches the local model server, and its key (ADR 0016, point 1).

The model of Vilna (vilna-llm.service) and the one the Flatpak starts listen on
a Unix socket, written as ``unix:/path/to/name.sock``: there is no port a web
page or another user's program could connect to, and nobody else can take the
address while the model is down. A ``llama-server`` that a developer starts
by hand may still listen on 127.0.0.1.

The key stays on both: Gloxi makes a new random one each time it runs and keeps
it only in memory; the server reads it from a private file that is deleted once
it has started.
"""

from __future__ import annotations

import os
import secrets
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

KEY = secrets.token_urlsafe(32)

LOOPBACK = ("127.0.0.1", "localhost", "::1")

UNIX = "unix:"
# The longest path Linux takes for a socket (sun_path, with its final zero).
MAX_SOCKET_PATH = 107


def socket_path(url: str) -> str | None:
    """The socket of ``unix:/path/name.sock`` (or ``unix:///…``), else None.

    llama-server listens on a socket only when the name ends in ``.sock``.
    """
    if not url.startswith(UNIX):
        return None
    path = url.removeprefix(UNIX)
    path = path.removeprefix("//")
    if (
        not path.startswith("/")
        or not path.endswith(".sock")
        or not path.isprintable()
        # llama-server reads commas in --host as a list of several addresses.
        or "," in path
    ):
        return None
    return path if len(os.fsencode(path)) <= MAX_SOCKET_PATH else None


def connection(url: str) -> tuple[str, str | None]:
    """The base URL for an HTTP client and the Unix socket it connects to, if any.

    Over a socket the host name means nothing; the API is under ``/v1``.
    """
    path = socket_path(url)
    return (url, None) if path is None else ("http://localhost/v1", path)


def private_url(name: str, env: dict[str, str] | None = None) -> str | None:
    """In the Flatpak, a socket of this sandbox's own for the model ``name``; else None.

    The Flatpak shares the computer's network, so a port there is open to every
    program; its XDG_RUNTIME_DIR no program outside the sandbox sees.
    """
    env = os.environ if env is None else env
    runtime = env.get("XDG_RUNTIME_DIR", "")
    if not env.get("FLATPAK_ID") or not runtime:
        return None
    url = f"{UNIX}{runtime.rstrip('/')}/{name}.sock"
    return url if socket_path(url) else None


def is_local_url(url: str) -> bool:
    """Whether ``url`` is a server on this computer; an address without a host is not."""
    if socket_path(url) is not None:
        return True
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and parts.hostname in LOOPBACK


def headers_for(url: str, api_key: str | None = None) -> dict[str, str]:
    """Authorization for an endpoint: its own key, or ours if it is local.

    A local server that the person started themselves without a key ignores
    the header, so sending it is always safe.
    """
    key = api_key or (KEY if is_local_url(url) else None)
    return {"Authorization": f"Bearer {key}"} if key else {}


@contextmanager
def key_file() -> Iterator[Path]:
    """A file only this user can read, holding the key; deleted afterwards."""
    folder = os.environ.get("XDG_RUNTIME_DIR") or None
    if folder and not os.path.isdir(folder):
        folder = None
    fd, name = tempfile.mkstemp(prefix="gloxi-key-", dir=folder)  # mode 0600
    path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(KEY + "\n")
        yield path
    finally:
        path.unlink(missing_ok=True)
