# SPDX-License-Identifier: GPL-3.0-or-later
"""Taking back a folder the person picked in the system chooser.

In the Flatpak sandbox a folder the person picks gets a path in the documents
portal (``/run/user/1000/doc/<id>/Downloads``), and the sandbox may read it for
as long as the portal says so, whatever Sandro allows. When the person says no,
or stops sharing the folder, Gloxi asks the portal to take its access back.
This is the portal's ``RevokePermissions`` for Gloxi's own app id.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# /run/user/1000/doc/<id>/Downloads, or the same folder as the sandbox sees it,
# /run/flatpak/doc/<id>/Downloads. The id is not always hex.
PORTAL_PATH = re.compile(r"^/run/(?:user/\d+|flatpak)/doc/(?:by-app/[^/]+/)?([0-9A-Za-z_-]+)/[^/]+")
PERMISSIONS = ["read", "write", "grant-permissions", "delete"]


def document_id(path: Path | str) -> str | None:
    """The portal's id of the document ``path`` lies in, if it is one."""
    m = PORTAL_PATH.match(str(path))
    return m.group(1) if m else None


def revoke(path: Path, env: dict[str, str] | None = None) -> bool:
    """Ask the portal to take this app's access to the folder back (best effort).

    True if the portal accepted. A folder that is not a portal folder, a missing
    portal or a refusal is not an error: the access just stays, and the person
    can remove it with ``flatpak permission-remove``.
    """
    env = os.environ if env is None else env
    doc = document_id(path)
    app_id = env.get("FLATPAK_ID")
    if doc is None or not app_id:
        return False
    try:
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            "org.freedesktop.portal.Documents",
            "/org/freedesktop/portal/documents",
            "org.freedesktop.portal.Documents",
            "RevokePermissions",
            GLib.Variant("(ssas)", (doc, app_id, PERMISSIONS)),
            None,
            Gio.DBusCallFlags.NONE,
            5000,
            None,
        )
    except Exception as exc:  # noqa: BLE001 - best effort, said on stderr
        print(f"gloxi: the portal did not take back {path}: {exc}", file=sys.stderr)
        return False
    return True
