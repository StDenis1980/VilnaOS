# SPDX-License-Identifier: GPL-3.0-or-later
"""The facts about a package, as lines for the window and the terminal."""

from __future__ import annotations

from vilna_deb.i18n import N_, _
from vilna_deb.service import Installed, Prepared


def size_text(n: int) -> str:
    if n >= 1024 * 1024 * 1024:
        return _("{n} GB").format(n=f"{n / 1024 / 1024 / 1024:.1f}")
    if n >= 1024 * 1024:
        return _("{n} MB").format(n=round(n / 1024 / 1024))
    return _("{n} KB").format(n=max(1, round(n / 1024)))


def tr(msgid: str, args: dict | None = None) -> str:
    text = _(msgid)
    try:
        return text.format(**(args or {}))
    except (KeyError, IndexError, ValueError):
        return msgid.format(**(args or {}))


def about(p: Prepared) -> list[tuple[str, str]]:
    """(label, value) pairs: what the package says about itself."""
    pkg = p.package
    rows = [
        (_("Program"), pkg.title),
        (_("Version"), pkg.version),
        (_("From"), pkg.maintainer or _("not given")),
    ]
    if pkg.homepage:
        rows.append((_("Website"), pkg.homepage))
    rows.append((_("File"), f"{p.original} ({size_text(p.size)})"))
    rows.append(("SHA-256", p.sha256))
    return rows


OUTSIDE_SANDBOX = N_(
    "The program will run outside the sandbox: it sees your home folder and can do "
    "everything you can. Install it only if you trust where the file comes from."
)
FIRST_TIME = N_(
    "The first time, Vilna prepares a hidden Debian container for such programs: "
    "about 300 MB to download."
)
ALREADY = N_("Version {version} is installed already; this file replaces it.")


def warnings(p: Prepared) -> list[tuple[str, str]]:
    """(kind, text): block, warn or note, translated."""
    out = [(f.kind, tr(f.msgid, f.args)) for f in p.findings]
    if any(kind == "block" for kind, _line in out):
        # Nothing is installed: no advice about installing it.
        return out
    out.append(("warn", _(OUTSIDE_SANDBOX)))
    if p.first_time:
        out.append(("note", _(FIRST_TIME)))
    if p.installed_version:
        out.append(("note", tr(ALREADY, {"version": p.installed_version})))
    return out


def store_text(p: Prepared) -> str | None:
    if p.in_vilna:
        return tr(
            N_("{name} is already a part of Vilna: no need to install it."), {"name": p.in_vilna}
        )
    s = p.suggestion
    if s is None:
        return None
    if s.installed:
        return _("This program is installed already from the store, in its sandbox.")
    return _(
        "This program is in the store as a Flatpak: it runs in its sandbox and updates by "
        "itself. Installing it from the store is safer."
    )


def done_lines(r: Installed) -> list[str]:
    out = []
    if r.launchers:
        out.append(tr(N_("{name} is in the menu of programs."), {"name": r.title}))
    else:
        out.append(_("The package has no program for the menu."))
    if r.commands:
        out.append(tr(N_("Commands for the terminal: {names}."), {"names": ", ".join(r.commands)}))
    if r.update_hosts:
        out.append(
            tr(
                N_("Updates come from {hosts}; Vilna checks for them every week."),
                {"hosts": ", ".join(r.update_hosts)},
            )
        )
    else:
        out.append(
            _(
                "The package brought no source of updates: for a new version, open a new "
                "file. Its Debian libraries are updated every week."
            )
        )
    if r.services:
        out.append(
            tr(
                N_("The package has system services ({names}); in the container they do not run."),
                {"names": ", ".join(r.services)},
            )
        )
    return out
