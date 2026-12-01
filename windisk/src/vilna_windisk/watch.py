# SPDX-License-Identifier: GPL-3.0-or-later
"""The user service: when a Windows disk is mounted, look at its cloud folders
and tell the person once if some files there cannot be opened."""

from __future__ import annotations

import sys
import threading
from pathlib import Path

from .messages import Message, message
from .scan import MOUNT_TYPES, check_volume, mount_type

NOTIFY_ICON = "drive-harddisk"


def notify(msg: Message) -> None:
    """A desktop notification through org.freedesktop.Notifications."""
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    bus.call_sync(
        "org.freedesktop.Notifications",
        "/org/freedesktop/Notifications",
        "org.freedesktop.Notifications",
        "Notify",
        GLib.Variant(
            "(susssasa{sv}i)",
            ("Vilna", 0, NOTIFY_ICON, msg.title, msg.body, [], {}, -1),
        ),
        GLib.VariantType("(u)"),
        Gio.DBusCallFlags.NONE,
        -1,
        None,
    )


def check_and_notify(root: str) -> None:
    try:
        for report in check_volume(Path(root)):
            msg = message(report)
            if msg is not None:
                notify(msg)
    except Exception as exc:  # a scan must never take the service down
        print(f"vilna-windisk: {root}: {exc!r}", file=sys.stderr)


def run() -> int:
    from gi.repository import Gio, GLib

    monitor = Gio.VolumeMonitor.get()
    seen: set[str] = set()

    def handle(mount: Gio.Mount) -> None:
        root = mount.get_root().get_path()
        if not root or root in seen or mount_type(root) not in MOUNT_TYPES:
            return
        seen.add(root)
        threading.Thread(target=check_and_notify, args=(root,), daemon=True).start()

    def removed(_monitor: Gio.VolumeMonitor, mount: Gio.Mount) -> None:
        root = mount.get_root().get_path()
        if root:
            seen.discard(root)

    monitor.connect("mount-added", lambda _m, mount: handle(mount))
    monitor.connect("mount-removed", removed)
    for mount in monitor.get_mounts():
        handle(mount)
    GLib.MainLoop().run()
    return 0
