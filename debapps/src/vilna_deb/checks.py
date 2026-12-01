# SPDX-License-Identifier: GPL-3.0-or-later
"""What Vilna tells the person about a package before it is installed.

A *block* stops the installation (the package cannot work here at all); a
*warning* is shown and the person decides. Every message is an English msgid
with ``{placeholders}``, translated where it is shown.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from vilna_deb.debfile import Package, fits_machine, host_architecture
from vilna_deb.i18n import N_

# The packages that make up Debian itself. Replacing one of them breaks the
# container, and none of them is a program for the menu.
SYSTEM_PACKAGES = frozenset(
    {
        "apt",
        "base-files",
        "base-passwd",
        "bash",
        "coreutils",
        "dpkg",
        "init",
        "init-system-helpers",
        "libc6",
        "libc-bin",
        "login",
        "passwd",
        "sudo",
        "systemd",
        "systemd-sysv",
        "debian-archive-keyring",
        "ubuntu-keyring",
    }
)

# Depends that mean a kernel driver: a container shares the kernel of Vilna,
# so a module built inside it is never loaded.
DRIVER_DEPENDS = re.compile(
    r"(?:^|[\s,|])(dkms|linux-headers[\w.+-]*|linux-image[\w.+-]*|linux-modules[\w.+-]*)\b"
)


# Relations through which a package takes the place of another one, or makes
# apt remove it.
TAKEOVER_FIELDS = ("Provides", "Replaces", "Conflicts", "Breaks")


def _relation_names(value: str) -> list[str]:
    """Package names of a relation field (``a (>= 1), b:any | c``)."""
    names = []
    for alternative in re.split(r"[,|]", value):
        word = alternative.strip().split(" ", 1)[0].split("(", 1)[0].split(":", 1)[0]
        if word:
            names.append(word.lower())
    return names


def _takes_over(pkg: Package) -> str | None:
    for key in TAKEOVER_FIELDS:
        for name in _relation_names(pkg.fields.get(key, "")):
            if name in SYSTEM_PACKAGES:
                return name
    return None


@dataclass(frozen=True)
class Finding:
    kind: str  # "block" | "warn" | "note"
    msgid: str
    args: dict[str, str] = field(default_factory=dict)


def review(pkg: Package, machine: str | None = None) -> list[Finding]:
    out: list[Finding] = []
    if not fits_machine(pkg, machine):
        out.append(
            Finding(
                "block",
                N_("This package is for {arch} computers, and this one is {host}."),
                {"arch": pkg.architecture, "host": host_architecture(machine)},
            )
        )
    required = pkg.fields.get("Priority", "").strip().lower() == "required"
    if pkg.essential or required or pkg.name in SYSTEM_PACKAGES:
        out.append(Finding("block", N_("This is a part of Debian itself, not a program.")))
    elif (taken := _takes_over(pkg)) is not None:
        out.append(
            Finding(
                "block",
                N_("The package would replace or remove a part of Debian itself: {name}."),
                {"name": taken},
            )
        )
    depends = f"{pkg.pre_depends}, {pkg.depends}"
    if DRIVER_DEPENDS.search(depends) or pkg.section.split("/")[-1] == "kernel":
        out.append(
            Finding(
                "warn",
                N_(
                    "The package brings a driver for the kernel. It will not work in the "
                    "container: install drivers for Vilna itself."
                ),
            )
        )
    if pkg.setuid:
        out.append(
            Finding(
                "warn",
                N_("Some of its programs run with extra rights: {files}."),
                {"files": ", ".join(pkg.setuid[:5]) + (" …" if len(pkg.setuid) > 5 else "")},
            )
        )
    if pkg.scripts:
        out.append(
            Finding(
                "note",
                N_("The package runs its own setup scripts inside the container."),
            )
        )
    return out


def blocked(findings: list[Finding]) -> bool:
    return any(f.kind == "block" for f in findings)
