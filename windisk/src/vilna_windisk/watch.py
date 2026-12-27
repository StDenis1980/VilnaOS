# SPDX-License-Identifier: GPL-3.0-or-later
"""The user service: when a Windows disk is mounted, look at its cloud folders
and tell the person once if some files there cannot be opened."""

from __future__ import annotations

import contextlib
import subprocess
import sys
import threading
from pathlib import Path

from .i18n import _
from .messages import EMBLEM_CLOUD_ONLY, ICON_CLOUD_ONLY, Message, disk_message, message
from .scan import MOUNT_TYPES, check_volume, disk_notes, mount_type

# Notification id -> the folder its «Show in Files» button opens.
_FOLDERS: dict[int, str] = {}


def notify(msg: Message, folder: Path | None = None) -> None:
    """A desktop notification through org.freedesktop.Notifications.

    With ``folder``, the notification has a «Show in Files» button.
    """
    from gi.repository import Gio, GLib

    actions = ["default", _("Show in Files"), "open", _("Show in Files")] if folder else []
    hints = {"desktop-entry": GLib.Variant("s", "org.gnome.Nautilus")} if folder else {}
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    reply = bus.call_sync(
        "org.freedesktop.Notifications",
        "/org/freedesktop/Notifications",
        "org.freedesktop.Notifications",
        "Notify",
        GLib.Variant(
            "(susssasa{sv}i)",
            ("Vilna", 0, msg.icon, msg.title, msg.body, actions, hints, -1),
        ),
        GLib.VariantType("(u)"),
        Gio.DBusCallFlags.NONE,
        -1,
        None,
    )
    if folder is not None:
        _FOLDERS[reply.unpack()[0]] = folder.as_uri()


def mark_in_files(folder: Path) -> None:
    """The empty-cloud emblem on the folder in Files (GVfs metadata, kept in the home
    folder, so it works on the read-only Windows disk too). Only a picture: never fails."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            ["gio", "set", "-t", "stringv", str(folder), "metadata::emblems", EMBLEM_CLOUD_ONLY],
            capture_output=True,
            timeout=10,
            check=False,
        )


def check_and_notify(root: str) -> None:
    try:
        for report in check_volume(Path(root)):
            msg = message(report)
            if msg is None:
                continue
            cloud_only = msg.icon == ICON_CLOUD_ONLY
            if cloud_only:
                mark_in_files(report.folder)
            notify(msg, report.folder if cloud_only else None)
        before_copying = disk_message(disk_notes(Path(root)))
        if before_copying is not None:
            notify(before_copying)
    except Exception as exc:  # a scan must never take the service down
        print(f"vilna-windisk: {root}: {exc!r}", file=sys.stderr)


def _action(_bus, _sender, _path, _iface, _signal, params, _data) -> None:
    from gi.repository import Gio

    nid, _key = params.unpack()
    uri = _FOLDERS.pop(nid, None)
    if uri:
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except Exception as exc:  # opening Files must not take the service down
            print(f"vilna-windisk: {uri}: {exc!r}", file=sys.stderr)


def _closed(_bus, _sender, _path, _iface, _signal, params, _data) -> None:
    _FOLDERS.pop(params.unpack()[0], None)


def run() -> int:
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    for signal, handler in (("ActionInvoked", _action), ("NotificationClosed", _closed)):
        bus.signal_subscribe(
            "org.freedesktop.Notifications",
            "org.freedesktop.Notifications",
            signal,
            "/org/freedesktop/Notifications",
            None,
            Gio.DBusSignalFlags.NONE,
            handler,
            None,
        )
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
