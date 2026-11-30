# SPDX-License-Identifier: GPL-3.0-or-later
"""Programs whose .deb people download, but which the store has as a Flatpak.

A Flatpak runs in its sandbox and updates with the rest of the store, so for
these Vilna suggests the store first (docs/adr/0034-deb-apps.md, "Шлях 2").
The table maps the Debian package name to the Flatpak id and its source:
``flathub`` or ``vilna`` (Vilna's own repository, ADR 0024: the extra-data
wrappers in thirdparty/). An id is suggested only when the store's local
catalogue (AppStream, the same file GNOME Software reads) lists it, so a
wrapper that is not published yet, or an app that left Flathub, is never
offered; when no catalogue is on the disk at all (no refresh yet), the
table is trusted for Flathub only.
"""

from __future__ import annotations

import gzip
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

# Debian package name → (Flatpak id, source).
STORE: dict[str, tuple[str, str]] = {
    # Browsers
    "google-chrome-stable": ("com.google.Chrome", "flathub"),
    "google-chrome-beta": ("com.google.ChromeDev", "flathub"),
    "microsoft-edge-stable": ("com.microsoft.Edge", "flathub"),
    "brave-browser": ("com.brave.Browser", "flathub"),
    "vivaldi-stable": ("com.vivaldi.Vivaldi", "flathub"),
    "opera-stable": ("com.opera.Opera", "flathub"),
    "firefox": ("org.mozilla.firefox", "flathub"),
    # Talking to people
    "slack-desktop": ("com.slack.Slack", "flathub"),
    "zoom": ("us.zoom.Zoom", "flathub"),
    "discord": ("com.discordapp.Discord", "flathub"),
    "signal-desktop": ("org.signal.Signal", "flathub"),
    "telegram-desktop": ("org.telegram.desktop", "flathub"),
    "teams-for-linux": ("com.github.IsmaelMartinez.teams_for_linux", "flathub"),
    "element-desktop": ("im.riot.Riot", "flathub"),
    "mattermost-desktop": ("com.mattermost.Desktop", "flathub"),
    # Work and files
    "code": ("com.visualstudio.code", "flathub"),
    "sublime-text": ("com.sublimetext.three", "flathub"),
    "obsidian": ("md.obsidian.Obsidian", "flathub"),
    "onlyoffice-desktopeditors": ("org.onlyoffice.desktopeditors", "flathub"),
    "dropbox": ("com.dropbox.Client", "flathub"),
    "anydesk": ("com.anydesk.Anydesk", "flathub"),
    "bitwarden": ("com.bitwarden.desktop", "flathub"),
    "postman": ("com.getpostman.Postman", "flathub"),
    "github-desktop": ("io.github.shiftey.Desktop", "flathub"),
    # Media and games
    "spotify-client": ("com.spotify.Client", "flathub"),
    "steam": ("com.valvesoftware.Steam", "flathub"),
    "steam-installer": ("com.valvesoftware.Steam", "flathub"),
    "steam-launcher": ("com.valvesoftware.Steam", "flathub"),
    "vlc": ("org.videolan.VLC", "flathub"),
    "obs-studio": ("com.obsproject.Studio", "flathub"),
    "gimp": ("org.gimp.GIMP", "flathub"),
    "inkscape": ("org.inkscape.Inkscape", "flathub"),
    "krita": ("org.kde.krita", "flathub"),
    "blender": ("org.blender.Blender", "flathub"),
    "audacity": ("org.audacityteam.Audacity", "flathub"),
    # Vilna's own wrappers of vendor .deb files (thirdparty/, PR #233, #262)
    "antigravity": ("io.github.stdenis1980.Antigravity", "vilna"),
    "claude-desktop": ("io.github.stdenis1980.ClaudeDesktop", "vilna"),
    "cursor": ("io.github.stdenis1980.Cursor", "vilna"),
    "devin-desktop": ("io.github.stdenis1980.DevinDesktop", "vilna"),
    "kiro": ("io.github.stdenis1980.Kiro", "vilna"),
    "warp-terminal": ("io.github.stdenis1980.Warp", "vilna"),
}

# Already a part of Vilna (ADR 0027 and the image): nothing to install.
IN_VILNA: dict[str, str] = {
    "tailscale": "Tailscale",
    "netbird": "NetBird",
    "netbird-ui": "NetBird",
    "mullvad-vpn": "Mullvad VPN",
    "keepassxc": "KeePassXC",
}

SYSTEM_FLATPAK = Path("/var/lib/flatpak")


@dataclass(frozen=True)
class Suggestion:
    app_id: str
    source: str  # flathub | vilna
    installed: bool  # the Flatpak is on this computer already

    @property
    def uri(self) -> str:
        """Opens the app's page in GNOME Software."""
        return f"appstream://{self.app_id}"


def _catalogues(remote: str, roots: Iterable[Path], arch: str) -> list[Path]:
    out = []
    for root in roots:
        base = root / "appstream" / remote / arch / "active"
        for name in ("appstream.xml.gz", "appstream.xml"):
            if (base / name).is_file():
                out.append(base / name)
    return out


def _lists(path: Path, app_id: str) -> bool:
    """Does this AppStream catalogue have a component with this id?

    Read in chunks, without parsing the XML: the catalogue of Flathub is
    tens of MiB, and only ``<id>…</id>`` is needed.
    """
    needles = (f"<id>{app_id}</id>".encode(), f"<id>{app_id}.desktop</id>".encode())
    tail = b""
    opener = gzip.open if path.suffix == ".gz" else open
    try:
        with opener(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                window = tail + chunk
                if any(n in window for n in needles):
                    return True
                tail = window[-256:]
    except (OSError, EOFError):
        return False
    return False


def suggest(
    package: str,
    roots: Iterable[Path] | None = None,
    arch: str | None = None,
) -> Suggestion | None:
    entry = STORE.get(package)
    if entry is None:
        return None
    app_id, source = entry
    arch = arch or os.uname().machine
    home = Path(os.path.expanduser("~/.local/share/flatpak"))
    roots = list(roots) if roots is not None else [SYSTEM_FLATPAK, home]
    installed = any((root / "app" / app_id).is_dir() for root in roots)
    catalogues = _catalogues(source, roots, arch)
    if catalogues:
        if not any(_lists(c, app_id) for c in catalogues) and not installed:
            return None
    elif source != "flathub" and not installed:
        return None
    return Suggestion(app_id, source, installed)


def in_vilna(package: str) -> str | None:
    """The name of the program if Vilna already has it."""
    return IN_VILNA.get(package)
