#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Directives that would break a Vilna service must not appear in its unit.

The reasons are in docs/unit-sandbox.md. Offline, no systemd needed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# In a user unit each of these gives the service its own mount namespace.
MOUNT_NAMESPACE = (
    "ProtectSystem",
    "ProtectHome",
    "PrivateTmp",
    "PrivateDevices",
    "PrivateNetwork",
    "ProtectKernelTunables",
    "ProtectKernelModules",
    "ProtectKernelLogs",
    "ProtectControlGroups",
    "ProtectClock",
    "ProtectHostname",
    "ReadWritePaths",
    "ReadOnlyPaths",
    "InaccessiblePaths",
)
# In a user unit each of these also implies NoNewPrivileges=yes.
IMPLIES_NNP = (
    "NoNewPrivileges",
    "RestrictAddressFamilies",
    "RestrictNamespaces",
    "RestrictSUIDSGID",
    "RestrictRealtime",
    "LockPersonality",
    "SystemCallArchitectures",
    "SystemCallFilter",
    "MemoryDenyWriteExecute",
)
NEEDS_SETUID = MOUNT_NAMESPACE + IMPLIES_NNP

FORBIDDEN = {
    # FUSE mount: fusermount is setuid and the mount must be visible to the session.
    "cloudfolders/data/systemd/vilna-cloud-mount@.service": NEEDS_SETUID,
    # Rootless podman: newuidmap needs its file capabilities.
    "debapps/data/vilna-deb-update.service": NEEDS_SETUID,
    "obs/packages/vilna-branding/distrobox-upgrade-all.service": NEEDS_SETUID,
    # A new system snapshot, rpm scriptlets and dracut: leave it as it is.
    "obs/packages/vilna-branding/x86_64_v3-transactional-update.service": NEEDS_SETUID,
    "obs/packages/vilna-branding/vilna-update-now.service": NEEDS_SETUID,
    # zypper on the system's package cache, as transactional-update runs it.
    "obs/packages/vilna-branding/vilna-update-size.service": NEEDS_SETUID,
    "cloudfolders/data/systemd/vilna-cloud-sync@.service": MOUNT_NAMESPACE,
    "obs/packages/vilna-keyring-tpm/vilna-keyring-tpm.service": MOUNT_NAMESPACE,
    "windisk/data/vilna-windisk.service": MOUNT_NAMESPACE,
    # Root units that change SELinux domain (useradd, restorecon).
    "gloxi/systemd/vilna-people-sync.service": ("NoNewPrivileges", "User", "DynamicUser"),
    "sandro/systemd/vilna-home-setup.service": ("NoNewPrivileges", "User", "ProtectHome"),
    "sandro/systemd/sandro-migrate.service": ("NoNewPrivileges", "User", "DynamicUser"),
    # flatpak runs bwrap.
    "obs/packages/vilna-flatpak-defaults/vilna-flatpak-defaults.service": (
        "RestrictNamespaces",
        "PrivateDevices",
        "SystemCallFilter",
        "PrivateNetwork",
    ),
}


def keys(unit: str) -> set[str]:
    lines = (ROOT / unit).read_text(encoding="utf-8").splitlines()
    return {line.split("=", 1)[0].strip() for line in lines if "=" in line and line[0] != "#"}


@pytest.mark.parametrize("unit", sorted(FORBIDDEN))
def test_nothing_that_breaks_the_service(unit: str) -> None:
    assert not keys(unit) & set(FORBIDDEN[unit])


def test_person_with_a_tool_group_loads_no_code_from_home() -> None:
    """vilna-mcp-apps-mine@ runs as the person with the tool's group (#943)."""
    unit = (ROOT / "sandro/systemd/vilna-mcp-apps-mine@.service").read_text(encoding="utf-8")
    assert "\nEnvironment=PYTHONNOUSERSITE=1\n" in unit
