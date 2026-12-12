# SPDX-License-Identifier: GPL-3.0-or-later
"""What the «Хмарні теки» window says, without GTK (so it can be tested)."""

from __future__ import annotations

import locale
from typing import Any

from vilna_cloudfolders.i18n import _

MODE_ORDER = ("local", "ondemand", "off")


def mode_title(mode: str) -> str:
    return {
        "local": _("Keep on this device"),
        "ondemand": _("On demand"),
        "off": _("Don't sync"),
    }[mode]


def mode_detail(mode: str) -> str:
    return {
        "local": _("A full copy here; works without the internet"),
        "ondemand": _("Downloaded when opened; takes space only in the cache"),
        "off": _("Stays in the cloud only; not shown on this device"),
    }[mode]


def mode_icon(mode: str) -> str:
    """The emblem Files shows for the mode (vilna-icon-theme, symbolic/emblems)."""
    return {
        "local": "emblem-vilna-cloud-local-symbolic",
        "ondemand": "emblem-vilna-cloud-ondemand-symbolic",
        "off": "emblem-vilna-cloud-only-symbolic",
    }[mode]


def state_title(status: dict[str, Any]) -> str:
    state = status.get("state")
    signed = status.get("signed_in", {})
    if not (signed.get("sync") or signed.get("on_demand")):
        return _("Not signed in yet")
    return {
        "ok": _("Up to date"),
        "syncing": _("Syncing for the first time; folders kept here may not be complete yet"),
        "paused": _("Paused"),
        "error": _("Something went wrong"),
        "stopped": _("Not running"),
    }.get(state, _("Not running"))


def folders_note(status: dict[str, Any]) -> str:
    """Why the list shows only the person's own choices, not the folders in the cloud."""
    if not status.get("signed_in", {}).get("on_demand"):
        return _("Sign in to see the folders in the cloud; showing your choices.")
    return _("The cloud could not be reached; showing your choices.")


def human_size(n: int | float) -> str:
    units = (_("B"), _("kB"), _("MB"), _("GB"), _("TB"))
    value = float(max(n, 0))
    for unit in units:
        if value < 1000 or unit == units[-1]:
            # The person's decimal sign: «16,4 кБ» in Ukrainian, "16.4 kB" in English.
            number = locale.format_string("%.0f" if unit == units[0] else "%.1f", value)
            return f"{number} {unit}"
        value /= 1000
    return ""  # not reached


def cache_line(status: dict[str, Any]) -> str:
    return _("{used} of {limit} used").format(
        used=human_size(status.get("cache_used_bytes", 0)),
        limit=f"{status.get('cache_limit_gb', 0)} " + _("GB"),
    )


def confirm_text(folder: str, current: str, new: str) -> tuple[str, str, str] | None:
    """Heading, body and button of the question before an R3 change, or None (no question)."""
    if new == "off":
        return (
            _("Stop syncing “{folder}”?").format(folder=folder),
            _(
                "The folder stays in the cloud but is no longer shown on this device. "
                "If a copy is kept here, its changes are sent to the cloud first and the "
                "copy goes to the Trash."
            ),
            _("Stop syncing"),
        )
    if current == "local" and new != "local":
        return (
            _("Remove the copy of “{folder}” from this device?").format(folder=folder),
            _(
                "Changes in the folder are sent to the cloud first, then its copy here goes "
                "to the Trash. Files open on demand only while there is internet, or from "
                "the cache."
            ),
            _("Remove copy"),
        )
    return None


BUILD_DIRS_QUESTION = (
    "Sync build folders too?",
    "node_modules, target, .venv and similar folders can hold hundreds of thousands of "
    "files. Syncing them makes everything slow.",
    "Sync them",
)


def build_dirs_question() -> tuple[str, str, str]:
    return tuple(_(t) for t in BUILD_DIRS_QUESTION)  # type: ignore[return-value]
