#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""D240: checks for the hardening proposal of the grade-F systemd service units.

The proposal itself is a unified diff delivered separately and NOT applied to the
repository. These tests read the units as they are in the checkout and score them
with ``tools/unit_hardening.py``:

* tests without a marker hold both before and after the proposal: the list of
  grade-F units of the report, directives that the units already had and must
  keep, and directives that would break a unit and must never appear in it;
* tests marked ``xfail(strict=True)`` fail on unpatched ``origin/main`` (the unit
  is still F) and pass once the proposal is applied (XPASS): every former
  grade-F unit then has at least grade D, and no other unit lost points.

Strictly offline, stdlib + pytest only, no root, no systemd is started.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import unit_hardening as uh  # noqa: E402

# Lowest score that is no longer grade F (tools/unit_hardening.py: D starts at 35).
MIN_SCORE_ABOVE_F = 35

# The 22 units with grade F in the report of tools/unit_hardening.py on origin/main
# 66c2111c, mapped to the score the D240 proposal reaches for each of them.
PROPOSED_SCORES: dict[str, int] = {
    "cloudfolders/data/systemd/vilna-cloud-mount@.service": 63,
    "cloudfolders/data/systemd/vilna-cloud-sync@.service": 63,
    "debapps/data/vilna-deb-update.service": 42,
    "gloxi/systemd/vilna-people-sync.service": 85,
    "infra/monitoring/beszel/vilna-beszel-agent.service": 57,
    "infra/monitoring/beszel/vilna-beszel.service": 57,
    "infra/monitoring/vilna-digest.service": 81,
    "infra/monitoring/vilna-egress.service": 81,
    "infra/monitoring/vilna-gate.service": 81,
    "infra/monitoring/vilna-kuma.service": 57,
    "infra/monitoring/vilna-ntfy.service": 57,
    "infra/monitoring/vilna-pulse.service": 81,
    "obs/packages/vilna-branding/distrobox-upgrade-all.service": 42,
    "obs/packages/vilna-branding/x86_64_v3-transactional-update.service": 49,
    "obs/packages/vilna-flatpak-defaults/vilna-flatpak-defaults.service": 58,
    "obs/packages/vilna-keyring-tpm/vilna-keyring-tpm.service": 64,
    "sandro/systemd/sandro-migrate.service": 81,
    "sandro/systemd/vilna-home-setup.service": 73,
    "site/deploy/vilna-site-cert.service": 70,
    "site/deploy/vilna-site-guard.service": 81,
    "site/deploy/vilna-site-update.service": 70,
    "windisk/data/vilna-windisk.service": 69,
}

# Units that were not F: their scores must not change (no regression).
UNCHANGED_SCORES: dict[str, int] = {
    "sandro/systemd/sandro-agent.service": 36,
    "mcp/reminders/data/vilna-reminders.service": 40,
    "sandro/systemd/vilna-mcp-system@.service": 52,
    "sandro/systemd/vilna-mcp-vpn@.service": 68,
    "sandro/systemd/vilna-mcp-backup@.service": 80,
    "sandro/systemd/vilna-mcp-cloudfolders@.service": 80,
    "sandro/systemd/vilna-netguard.service": 80,
    "sandro/systemd/vilna-mcp-apps@.service": 81,
    "sandro/systemd/vilna-mcp-mail@.service": 84,
    "sandro/systemd/vilna-mcp-news@.service": 86,
    "sandro/systemd/vilna-mcp-speedtest@.service": 86,
    "sandro/systemd/vilna-mcp-weather@.service": 86,
    "gloxi/systemd/vilna-llm.service": 87,
    "reports/client/data/vilna-reportd-pstore.service": 88,
    "sandro/systemd/vilna-mcp-files@.service": 89,
    "reports/deploy/vilna-reports.service": 91,
    "gloxi/systemd/vilna-mcp-gloxi-network@.service": 92,
    "sandro/systemd/vilna-mcp-calendar@.service": 93,
    "sandro/systemd/vilna-mcp-launcher@.service": 93,
    "sandro/systemd/vilna-mcp-reminders@.service": 93,
    "sandro/systemd/vilna-mcp-settings@.service": 93,
    "gloxi/systemd/gloxi@.service": 94,
    "sandro/systemd/vilna-dbus-proxy-atspi@.service": 95,
    "sandro/systemd/vilna-dbus-proxy-desktop@.service": 95,
    "sandro/systemd/vilna-dbus-proxy-portals@.service": 95,
    "sandro/systemd/vilna-mcp-atspi@.service": 95,
    "sandro/systemd/vilna-mcp-desktop@.service": 95,
    "sandro/systemd/vilna-mcp-hardware@.service": 95,
    "sandro/systemd/vilna-mcp-portals@.service": 95,
    "reports/client/data/vilna-reportd.service": 97,
    "sandro/systemd/sandrod.service": 97,
    "sandro/systemd/vilna-mcp-websearch@.service": 86,
}

# Added after the D240 proposal was made; it drives Docker on the search server, so
# its directives need their own check there before this list may shrink.
NOT_YET_HARDENED = {"infra/searxng/systemd/vilna-searxng.service"}

STRICT = ("strict", "full")

# Directives a unit already had on origin/main and must keep.
KEPT_DIRECTIVES: dict[str, tuple[str, ...]] = {
    "windisk/data/vilna-windisk.service": ("NoNewPrivileges=yes",),
    "infra/monitoring/vilna-digest.service": (
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateTmp=yes",
        "ReadWritePaths=/var/lib/vilna-monitoring",
    ),
    "infra/monitoring/vilna-egress.service": (
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateTmp=yes",
        "ReadWritePaths=/var/lib/vilna-monitoring",
    ),
    "infra/monitoring/vilna-gate.service": (
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateTmp=yes",
        "ReadWritePaths=/var/lib/vilna-monitoring",
    ),
    "infra/monitoring/vilna-pulse.service": (
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateTmp=yes",
    ),
    "site/deploy/vilna-site-guard.service": (
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ProtectHome=yes",
        "PrivateTmp=yes",
        "ReadWritePaths=/var/lib/vilna-site",
    ),
}

# Directives that would break the unit (see the delivery, per-unit explanations).
# Each entry: unit -> ((key, forbidden values or None for "any value"), ...).
ANY = None
PODMAN_ROOT: tuple[tuple[str, tuple[str, ...] | None], ...] = (
    ("RestrictNamespaces", ANY),
    ("PrivateDevices", ANY),
    ("ProtectControlGroups", ANY),
    ("ProtectSystem", STRICT),
    ("PrivateNetwork", ANY),
    ("SystemCallFilter", ANY),
)
PODMAN_USER: tuple[tuple[str, tuple[str, ...] | None], ...] = (
    ("User", ANY),
    ("DynamicUser", ANY),
    ("NoNewPrivileges", ANY),
    ("RestrictNamespaces", ANY),
    ("ProtectHome", ANY),
    ("PrivateDevices", ANY),
    ("ProtectControlGroups", ANY),
    ("PrivateNetwork", ANY),
)
NETWORKED: tuple[tuple[str, tuple[str, ...] | None], ...] = (("PrivateNetwork", ANY),)

FORBIDDEN: dict[str, tuple[tuple[str, tuple[str, ...] | None], ...]] = {
    # User units run as the person; User=/DynamicUser= are not valid there.
    # rclone mount uses FUSE and makes its own mount; folders are in the home.
    "cloudfolders/data/systemd/vilna-cloud-mount@.service": (
        ("User", ANY),
        ("DynamicUser", ANY),
        ("ProtectHome", ANY),
        ("PrivateNetwork", ANY),
    ),
    "cloudfolders/data/systemd/vilna-cloud-sync@.service": (
        ("User", ANY),
        ("DynamicUser", ANY),
        ("ProtectHome", ANY),
        ("PrivateNetwork", ANY),
    ),
    # Rootless podman: newuidmap has file capabilities; podman makes namespaces.
    "debapps/data/vilna-deb-update.service": PODMAN_USER,
    "obs/packages/vilna-branding/distrobox-upgrade-all.service": PODMAN_USER,
    # systemd-creds --user may use the TPM device; the key file is in the home.
    "obs/packages/vilna-keyring-tpm/vilna-keyring-tpm.service": (
        ("User", ANY),
        ("DynamicUser", ANY),
        ("PrivateDevices", ANY),
        ("ProtectHome", ANY),
    ),
    # Reads mounted Windows disks and writes GVfs emblems in the home.
    "windisk/data/vilna-windisk.service": (
        ("User", ANY),
        ("DynamicUser", ANY),
        ("ProtectHome", ANY),
    ),
    # Rootful podman: namespaces, devices, cgroups, container storage in /var.
    "infra/monitoring/beszel/vilna-beszel-agent.service": PODMAN_ROOT,
    "infra/monitoring/beszel/vilna-beszel.service": PODMAN_ROOT,
    "infra/monitoring/vilna-kuma.service": PODMAN_ROOT,
    "infra/monitoring/vilna-ntfy.service": PODMAN_ROOT,
    # useradd writes /etc/passwd; the unit talks to systemd.
    "gloxi/systemd/vilna-people-sync.service": (
        ("ProtectSystem", STRICT),
        ("CapabilityBoundingSet", ANY),
    ),
    # Moves and chowns /var/lib state, writes /etc/sandro, runs restorecon.
    "sandro/systemd/sandro-migrate.service": (
        ("ProtectSystem", STRICT),
        ("CapabilityBoundingSet", ANY),
    ),
    # Finishes new homes under /home.
    "sandro/systemd/vilna-home-setup.service": (
        ("ProtectHome", ANY),
        ("ProtectSystem", STRICT),
        ("CapabilityBoundingSet", ANY),
    ),
    # flatpak --system writes /var/lib/flatpak and may use bwrap.
    "obs/packages/vilna-flatpak-defaults/vilna-flatpak-defaults.service": (
        ("ProtectSystem", STRICT),
        ("RestrictNamespaces", ANY),
        ("PrivateNetwork", ANY),
        ("SystemCallFilter", ANY),
    ),
    # Makes and mounts a snapshot, runs zypper.
    "obs/packages/vilna-branding/x86_64_v3-transactional-update.service": (
        ("ProtectSystem", ANY),
        ("ProtectHome", ANY),
        ("RestrictNamespaces", ANY),
        ("PrivateNetwork", ANY),
        ("SystemCallFilter", ANY),
        ("CapabilityBoundingSet", ANY),
    ),
    # Writes /etc/caddy, /var/www, /opt/vilna-site; needs the network.
    "site/deploy/vilna-site-cert.service": (
        ("ProtectSystem", STRICT),
        ("PrivateNetwork", ANY),
        ("CapabilityBoundingSet", ANY),
    ),
    "site/deploy/vilna-site-update.service": (
        ("ProtectSystem", STRICT),
        ("PrivateNetwork", ANY),
        ("CapabilityBoundingSet", ANY),
    ),
    # Talk to the internet or to other hosts.
    "infra/monitoring/vilna-digest.service": NETWORKED,
    "infra/monitoring/vilna-egress.service": NETWORKED,
    "infra/monitoring/vilna-gate.service": NETWORKED,
    "infra/monitoring/vilna-pulse.service": NETWORKED,
    "site/deploy/vilna-site-guard.service": NETWORKED,
}

XFAIL_REASON = (
    "grade F on unpatched origin/main; passes once the D240 proposal diff is applied"
)


def _report(rel: str) -> uh.UnitReport:
    return uh.evaluate_unit(uh.load_service_unit(ROOT / rel, root=ROOT), {})


def _settings(rel: str) -> dict[str, list[str]]:
    """Every Key=Value of the [Service] section (and drop-ins), as written."""
    parsed = uh.load_service_unit(ROOT / rel, root=ROOT)
    out: dict[str, list[str]] = {}
    for key, value in parsed.scalars.items():
        out.setdefault(key, []).append(value)
    for key, values in parsed.lists.items():
        out.setdefault(key, []).extend(values)
    for key in parsed.explicitly_empty:
        out.setdefault(key, []).append("")
    return out


def _lines(rel: str) -> list[str]:
    text = (ROOT / rel).read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines()]


def test_every_listed_unit_exists() -> None:
    for rel in [*PROPOSED_SCORES, *UNCHANGED_SCORES]:
        assert (ROOT / rel).is_file(), rel


def test_listed_units_cover_the_whole_report() -> None:
    found = {
        p.resolve().relative_to(ROOT).as_posix()
        for p in uh.discover_service_units(ROOT)
    }
    assert found == set(PROPOSED_SCORES) | set(UNCHANGED_SCORES) | NOT_YET_HARDENED


def test_units_outside_the_proposal_keep_their_scores() -> None:
    for rel, score in UNCHANGED_SCORES.items():
        assert _report(rel).raw_score == score, rel


@pytest.mark.parametrize("rel", sorted(KEPT_DIRECTIVES))
def test_directives_already_present_are_kept(rel: str) -> None:
    lines = _lines(rel)
    for directive in KEPT_DIRECTIVES[rel]:
        assert directive in lines, f"{rel}: {directive} was removed"


@pytest.mark.parametrize("rel", sorted(FORBIDDEN))
def test_no_directive_that_would_break_the_unit(rel: str) -> None:
    settings = _settings(rel)
    for key, bad_values in FORBIDDEN[rel]:
        if key not in settings:
            continue
        if bad_values is None:
            pytest.fail(f"{rel}: {key}= would break this unit")
        for value in settings[key]:
            assert value.strip().lower() not in bad_values, f"{rel}: {key}={value}"


def test_cloud_mount_keeps_fuse_access_when_devices_are_private() -> None:
    rel = "cloudfolders/data/systemd/vilna-cloud-mount@.service"
    settings = _settings(rel)
    private = [v.strip().lower() for v in settings.get("PrivateDevices", [])]
    if any(v in uh.TRUE_WORDS for v in private):
        allowed = " ".join(settings.get("DeviceAllow", []))
        assert "/dev/fuse" in allowed, "rclone mount needs /dev/fuse"


def test_deb_update_keeps_its_documented_reason() -> None:
    text = (ROOT / "debapps/data/vilna-deb-update.service").read_text(encoding="utf-8")
    assert "newuidmap" in text


@pytest.mark.parametrize("rel", sorted(PROPOSED_SCORES))
def test_former_grade_f_unit_is_above_f(rel: str) -> None:
    report = _report(rel)
    assert report.raw_score >= MIN_SCORE_ABOVE_F, f"{rel}: {report.raw_score}"
    assert report.grade != "F", rel


@pytest.mark.parametrize("rel", sorted(PROPOSED_SCORES))
def test_former_grade_f_unit_reaches_proposed_score(rel: str) -> None:
    assert _report(rel).raw_score >= PROPOSED_SCORES[rel], rel


def test_no_service_unit_has_grade_f() -> None:
    grade_f = [
        rel
        for rel in sorted(set(PROPOSED_SCORES) | set(UNCHANGED_SCORES))
        if _report(rel).grade == "F"
    ]
    assert grade_f == []
