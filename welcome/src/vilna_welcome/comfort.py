# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Big and simple" switch: a few GNOME settings at once, and back (#1079).

Turning it on writes down what each setting was, then makes text and pointer
bigger and mouse and keyboard calmer. A setting the person already has bigger
or slower stays as it is. Turning it off puts the earlier values back, not the
system's defaults; a setting the person changed in the meantime is left as they
made it. High contrast, the magnifier and the screen reader are not touched.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from vilna_welcome.i18n import N_

INTERFACE = "org.gnome.desktop.interface"
KEYBOARD = "org.gnome.desktop.peripherals.keyboard"
MOUSE = "org.gnome.desktop.peripherals.mouse"
A11Y = "org.gnome.desktop.a11y"
FILES = "org.gnome.nautilus.icon-view"

Value = bool | int | float | str
ZOOM = ("small", "small-plus", "medium", "large", "extra-large")


@dataclass(frozen=True)
class Key:
    schema: str
    key: str
    value: Value
    at_least: bool = False  # a bigger value the person already has stays

    @property
    def name(self) -> str:
        return f"{self.schema} {self.key}"


# What the window says.
TITLE = N_("Big and simple")
SUMMARY = N_("Everything a little bigger and calmer. Turn it off to get your settings back.")
WHAT = N_("What changes")
UNTOUCHED = N_(
    "High contrast, screen magnifier and screen reader stay as they are. "
    "You can turn them on in the accessibility settings."
)
OPEN_SETTINGS = N_("Accessibility settings")
ON = N_("Big and simple is on.")
OFF = N_("Big and simple is off. Your earlier settings are back.")
KEPT = N_("You changed these yourself, so they stay as they are: {names}.")
FAILED = N_("The settings could not be changed.")
MESSAGES = (TITLE, SUMMARY, WHAT, UNTOUCHED, OPEN_SETTINGS, ON, OFF, KEPT, FAILED)

# (what the window says, the settings behind it)
CHANGES: tuple[tuple[str, tuple[Key, ...]], ...] = (
    (N_("Bigger text"), (Key(INTERFACE, "text-scaling-factor", 1.25, at_least=True),)),
    (N_("Bigger pointer"), (Key(INTERFACE, "cursor-size", 48, at_least=True),)),
    (N_("The left Ctrl key shows where the pointer is"), (Key(INTERFACE, "locate-pointer", True),)),
    (N_("More time for a double click"), (Key(MOUSE, "double-click", 1000, at_least=True),)),
    (
        N_("A held key repeats later and more slowly"),
        (
            Key(KEYBOARD, "delay", 1000, at_least=True),
            Key(KEYBOARD, "repeat-interval", 50, at_least=True),
        ),
    ),
    (N_("Scrollbars are always visible"), (Key(INTERFACE, "overlay-scrolling", False),)),
    (N_("Bigger icons in Files"), (Key(FILES, "default-zoom-level", "large", at_least=True),)),
    (
        N_("The accessibility menu is on the top bar"),
        (Key(A11Y, "always-show-universal-access-status", True),),
    ),
    (N_("The clock shows the day of the week"), (Key(INTERFACE, "clock-show-weekday", True),)),
)
KEYS: tuple[Key, ...] = tuple(key for _text, keys in CHANGES for key in keys)


class ComfortError(Exception):
    """The settings could not be changed; the text says why."""


class Backend(Protocol):
    def get(self, schema: str, key: str) -> Value | None:
        """The value in use, or None if this system cannot change such a key."""

    def user(self, schema: str, key: str) -> Value | None:
        """The person's own value, or None while they use the default."""

    def set(self, schema: str, key: str, value: Value) -> None: ...

    def reset(self, schema: str, key: str) -> None: ...


class GioBackend:
    def __init__(self) -> None:
        from gi.repository import Gio

        self._gio = Gio
        self._schemas: dict = {}

    def _settings(self, schema: str, key: str):
        # A missing schema or key would abort the whole process in GSettings.
        if schema not in self._schemas:
            source = self._gio.SettingsSchemaSource.get_default()
            found = source.lookup(schema, True) if source else None
            self._schemas[schema] = (found, self._gio.Settings.new(schema) if found else None)
        found, settings = self._schemas[schema]
        if found is None or not found.has_key(key) or not settings.is_writable(key):
            return None
        return settings

    def get(self, schema: str, key: str) -> Value | None:
        settings = self._settings(schema, key)
        return None if settings is None else settings.get_value(key).unpack()

    def user(self, schema: str, key: str) -> Value | None:
        settings = self._settings(schema, key)
        value = None if settings is None else settings.get_user_value(key)
        return None if value is None else value.unpack()

    def set(self, schema: str, key: str, value: Value) -> None:
        from gi.repository import GLib

        settings = self._settings(schema, key)
        if settings is not None:
            kind = settings.get_value(key).get_type_string()
            if settings.set_value(key, GLib.Variant(kind, value)):
                self._gio.Settings.sync()
                return
        raise ComfortError(f"{schema} {key} could not be changed")

    def reset(self, schema: str, key: str) -> None:
        settings = self._settings(schema, key)
        if settings is None:
            raise ComfortError(f"{schema} {key} could not be changed")
        settings.reset(key)
        self._gio.Settings.sync()


def state_file() -> Path:
    base = os.environ.get("XDG_STATE_HOME", "")
    root = Path(base) if os.path.isabs(base) else Path.home() / ".local" / "state"
    return root / "vilna-comfort.json"


def is_on() -> bool:
    return state_file().exists()


def _bigger(key: Key, current: Value) -> Value:
    """What to write: ours, unless the person's value already goes further."""
    if not key.at_least:
        return key.value
    if key.key == "default-zoom-level":
        if current in ZOOM and ZOOM.index(current) > ZOOM.index(key.value):
            return current
        return key.value
    return max(current, key.value)


def _save(saved: dict) -> None:
    path = state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".new")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump({"version": 1, "keys": saved}, file)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def _load() -> dict:
    """The saved entries; an unreadable file holds none."""
    try:
        saved = json.loads(state_file().read_text(encoding="utf-8"))["keys"]
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def turn_on(backend: Backend) -> None:
    if is_on():
        return  # a second time would save our own values as the person's
    saved, changes = {}, []
    present = False
    for key in KEYS:
        current = backend.get(key.schema, key.key)
        if current is None:
            continue
        present = True
        value = _bigger(key, current)
        if value == current:
            continue
        saved[key.name] = {"before": backend.user(key.schema, key.key), "set": value}
        changes.append((key, value))
    if not present:
        raise ComfortError("none of these settings exist here")
    # First on disk, then in the settings: a crash in between stays reversible.
    try:
        _save(saved)
    except OSError as error:
        raise ComfortError(str(error)) from error
    try:
        for key, value in changes:
            backend.set(key.schema, key.key, value)
    except ComfortError:
        turn_off(backend)
        raise


def turn_off(backend: Backend) -> list[str]:
    """Puts the earlier values back.

    Returns the texts of the changes the person has since set differently and
    that therefore stay.
    """
    saved = _load()
    kept: list[str] = []
    for text, keys in CHANGES:
        for key in keys:
            entry = saved.get(key.name)
            current = backend.get(key.schema, key.key)
            if not isinstance(entry, dict) or current is None:
                continue
            before = entry.get("before")
            if current == entry.get("set"):
                if before is None:
                    backend.reset(key.schema, key.key)
                else:
                    backend.set(key.schema, key.key, before)
            elif backend.user(key.schema, key.key) not in (None, before) and text not in kept:
                # The person's own later choice (the default is not one).
                kept.append(text)
    state_file().unlink(missing_ok=True)
    return kept
