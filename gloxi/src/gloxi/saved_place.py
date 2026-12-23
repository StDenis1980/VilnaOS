# SPDX-License-Identifier: GPL-3.0-or-later
"""The place the person picked for the Vilna weather widget, for "the weather here".

Gloxi reads it, not the weather server: the server runs without a view of the person's home
(vilna-mcp-weather@.service, ProtectHome=yes), so it cannot read their settings. The call then
carries coordinates and no place name, which Sandro asks about (permissions.md 4.1.2). With no
place picked, the server takes the capital of the time zone as before.
"""

from __future__ import annotations

import math
import unicodedata

SCHEMA_ID = "org.gnome.shell.extensions.vilna"
LOCATION_KEY = "weather-location"
MAX_NAME = 120


def read() -> tuple[str, float, float] | None:
    """Name, latitude and longitude, or ``None``: not Vilna, or no place picked."""
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio

        source = Gio.SettingsSchemaSource.get_default()
        schema = source.lookup(SCHEMA_ID, True) if source is not None else None
        # An older widget has the schema without the key, and reading it would end Gloxi.
        if schema is None or not schema.has_key(LOCATION_KEY):
            return None
        packed = Gio.Settings.new(SCHEMA_ID).get_value(LOCATION_KEY).unpack()
    except (ImportError, ValueError, RuntimeError, AttributeError, TypeError, OSError):
        return None
    return picked(packed)


def _clean_name(value: str) -> str:
    chars = [ch for ch in value if unicodedata.category(ch) not in {"Cc", "Cf", "Zl", "Zp"}]
    return " ".join("".join(chars).split())[:MAX_NAME]


def picked(packed: object) -> tuple[str, float, float] | None:
    """The stored value as a place; the widget's default has an empty name."""
    if not isinstance(packed, tuple | list) or len(packed) != 3:
        return None
    name, lat, lon = packed
    numbers = all(
        isinstance(n, int | float) and not isinstance(n, bool) and math.isfinite(n)
        for n in (lat, lon)
    )
    if not isinstance(name, str) or not numbers:
        return None
    cleaned = _clean_name(name)
    if not cleaned:
        return None
    if abs(lat) > 90 or abs(lon) > 180:
        return None
    return cleaned, float(lat), float(lon)
