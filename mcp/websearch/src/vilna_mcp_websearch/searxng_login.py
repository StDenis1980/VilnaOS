# SPDX-License-Identifier: Apache-2.0
"""The person's own SearXNG instance: its address, name and password.

Read from GNOME Keyring (``secret-tool``) or ``VILNA_SEARXNG_LOGIN`` as
``name:password``, never from the command line or the unit. Sent as HTTP
Basic auth over https, to the configured instance only. An instance that
lets the person in without a password needs none.

The address comes from ``--url`` or ``VILNA_SEARXNG_URL``; without one it is
read from the keyring, where Gloxi's "Web search" window puts it.
"""

from __future__ import annotations

import base64
import re
import subprocess
from collections.abc import Mapping

ENV_LOGIN = "VILNA_SEARXNG_LOGIN"
LOOKUP = ("secret-tool", "lookup", "service", "vilna-websearch", "provider", "searxng")
URL_LOOKUP = ("secret-tool", "lookup", "service", "vilna-websearch", "provider", "searxng-url")
_LOGIN = re.compile(r"^[A-Za-z0-9._-]{1,64}:[A-Za-z0-9._~+/=-]{12,200}$")


def read_url() -> str:
    """The address the person stored in the keyring, or an empty string."""
    return _lookup(URL_LOOKUP).strip()


def read_keyring() -> str:
    """The login the person stored with ``secret-tool``, or an empty string."""
    return _lookup(LOOKUP)


def _lookup(command: tuple[str, ...]) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def headers(env: Mapping[str, str]) -> dict[str, str]:
    """The ``Authorization`` header, or nothing when no usable login is set."""
    login = str(env.get(ENV_LOGIN) or read_keyring()).strip()
    if not _LOGIN.fullmatch(login):
        return {}
    return {"Authorization": "Basic " + base64.b64encode(login.encode("ascii")).decode("ascii")}
