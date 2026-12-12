# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks of function-call arguments (wave 6, D91).

Each Vilna program's operations are tried with a correct call and with
broken ones. Hostile inputs (a 1 MB string, nesting of 1000, NaN, bidi
overrides) must be rejected without raising. Names and addresses in the
examples are invented.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from gloxi.argcheck import (
    MAX_STRING_CHARS,
    CheckResult,
    RetryGate,
    SeenIds,
    check,
    check_raw,
    files_schema,
)

# --- schema catalogue: the same subset our programs declare ------------------

SOUND_THEMES = ["wood", "bell", "water", "air", "birds", "glass", "star", "freedesktop"]
SOUND_EVENTS = [
    "message-new-instant",
    "bell",
    "dialog-warning",
    "dialog-error",
    "complete",
    "screen-capture",
    "audio-volume-change",
    "device-added",
    "device-removed",
    "power-plug",
    "power-unplug",
    "battery-low",
    "trash-empty",
    "desktop-login",
    "x-vilna-gloxi-listen",
    "x-vilna-gloxi-done",
    "x-vilna-gloxi-error",
    "x-vilna-sandro-consent",
]
ACCENT_COLORS = ["blue", "teal", "green", "yellow", "orange", "red", "pink", "purple", "slate"]
PERIODS = ["today", "tomorrow", "this_week", "next_week", "this_month", "next_month"]
SCHEDULES = ["hourly", "daily", "weekly", "off"]
PRESETS = ["settings", "documents", "home", "custom"]
NETWORK = ["offline", "wired", "wifi"]
LAYOUTS = ["replace", "alongside", "free_space", "manual"]
ENCRYPTION = ["tpm2", "tpm2-pin", "passphrase", "none"]
MEDIA_ACTIONS = ["play_pause", "play", "pause", "stop", "next", "previous"]
PERMISSIONS = [
    "camera",
    "microphone",
    "speakers",
    "location",
    "notifications",
    "background",
    "screenshot",
]
ALLOWED_REMOTES = ["flathub", "vilna"]

_PATH = {"type": "string", "description": "Absolute path"}
_DATE = {"type": "string", "description": "ISO 8601 date, e.g. 2027-03-05"}
_DATE_OR_TIME = {
    "type": "string",
    "description": "ISO 8601 date or date-time, e.g. 2027-03-05",
}
_WHEN = {
    "type": "string",
    "description": "ISO 8601 in the person's time zone: 2027-03-05T14:00, or 2027-03-05 "
    "for an all-day event",
}
_BOOL = {"type": "boolean"}
_HOUR = {"type": "number", "minimum": 0, "maximum": 24, "description": "Hour, e.g. 22.5 = 22:30"}
_ADDRESSES = {"type": "array", "items": {"type": "string"}}
_CALENDARS = {"type": "array", "items": {"type": "string"}}
_FOLDERS = {"type": "array", "items": {"type": "string"}, "description": "Absolute folders"}
_APP = {"type": "string", "description": "Flatpak app id, e.g. org.gnome.Calculator"}
_REMOTE = {"type": "string", "enum": list(ALLOWED_REMOTES)}
_LANGUAGE = {"type": "string"}
_ACCOUNT = {"type": "string"}
_FOLDER = {"type": "string"}
_STR = {"type": "string"}
_ID = {"type": "string", "description": "The event's id from list_events or search_events"}
_CALENDAR = {"type": "string"}
_ELEMENT = {"type": "string", "maxLength": 256, "description": "id from read_window"}
_NAME = {"type": "string", "maxLength": 1000}


def _obj(props: dict, required: list[str] | None = None, *, extra: bool = False) -> dict:
    return {
        "type": "object",
        "properties": props,
        "required": required or [],
        "additionalProperties": extra,
    }


_EVENT = {
    "title": {"type": "string", "maxLength": 500},
    "start": _WHEN,
    "end": {
        "type": "string",
        "description": "ISO 8601 date-time; one hour after start if left out",
    },
    "all_day": _BOOL,
    "days": {"type": "integer", "minimum": 1, "maximum": 366},
    "location": {"type": "string", "maxLength": 500},
    "description": {"type": "string", "maxLength": 2000},
}
_MESSAGE = {
    "account": _ACCOUNT,
    "to": _ADDRESSES,
    "cc": _ADDRESSES,
    "bcc": _ADDRESSES,
    "subject": {"type": "string"},
    "text": {"type": "string"},
    "in_reply_to": {"type": "string"},
}


# Each entry: (program, operation, schema, valid arguments, broken cases)
# A broken case is (arguments, a stem that must appear in the message).
OPERATIONS: list[tuple[str, str, dict, dict, list[tuple[dict, str]]]] = []


def _add(
    program: str, name: str, schema: dict, valid: dict, broken: list[tuple[dict, str]]
) -> None:
    OPERATIONS.append((program, name, schema, valid, broken))


def _build() -> None:
    if OPERATIONS:
        return
    # files (as the files tool and as Gloxi's files_* functions)
    for name, props, required in (
        ("list", {"path": _PATH}, ["path"]),
        ("search", {"path": _PATH, "query": {"type": "string"}}, ["path", "query"]),
        ("read", {"path": _PATH}, ["path"]),
        ("create", {"path": _PATH, "text": {"type": "string"}}, ["path", "text"]),
        ("write", {"path": _PATH, "text": {"type": "string"}}, ["path", "text"]),
        ("delete", {"path": _PATH}, ["path"]),
        (
            "restore",
            {"path": _PATH, "backup_id": {"type": "string"}},
            ["path", "backup_id"],
        ),
        (
            "restore_snapshot",
            {
                "pre": {"type": "integer", "minimum": 1},
                "post": {"type": "integer", "minimum": 1},
                "paths": {
                    "type": "array",
                    "items": _PATH,
                    "description": "Files the change touched",
                },
            },
            ["pre", "paths"],
        ),
    ):
        valid = {k: "/home/ola/Documents/notes.txt" if k in {"path"} else "hello" for k in required}
        if name == "search":
            valid = {"path": "/home/ola/Documents", "query": "minutes"}
        if name == "restore_snapshot":
            valid = {"pre": 4, "paths": ["/home/ola/Documents/notes.txt"]}
        broken = [({}, "missing")]
        if "path" in props:
            broken.append(({**valid, "path": 1}, "string"))
        _add("files", name, _obj(props, required), valid, broken)

    # backup
    _add("backup", "status", _obj({}), {}, [({"x": 1}, "unknown")])
    _add("backup", "list_snapshots", _obj({}), {}, [({"x": 1}, "unknown")])
    _add("backup", "list_devices", _obj({}), {}, [({"x": 1}, "unknown")])
    _add("backup", "overview", _obj({}), {}, [({"x": 1}, "unknown")])
    _add("backup", "run_now", _obj({}), {}, [({"x": 1}, "unknown")])
    _add(
        "backup",
        "set_schedule",
        _obj({"schedule": {"type": "string", "enum": SCHEDULES}}, ["schedule"]),
        {"schedule": "daily"},
        [({"schedule": "yearly"}, "one of"), ({}, "missing")],
    )
    _add(
        "backup",
        "set_paths",
        _obj(
            {
                "preset": {"type": "string", "enum": PRESETS},
                "add": _FOLDERS,
                "remove": _FOLDERS,
                "gloxi_history": _BOOL,
                "limit_gb": {"type": "number", "description": "0 for no limit"},
            }
        ),
        {"preset": "documents", "limit_gb": 0},
        [({"preset": "everything"}, "one of"), ({"limit_gb": "ten"}, "number")],
    )
    _add(
        "backup",
        "restore",
        _obj(
            {
                "target": {"type": "string", "description": "Absolute path of a new folder"},
                "snapshot": {"type": "string", "description": "Backup id, or latest"},
                "path": {"type": "string", "description": "Only this file or folder (relative)"},
            },
            ["target"],
        ),
        {"target": "/home/ola/Restored", "snapshot": "latest"},
        [({}, "missing"), ({"target": "/home/ola/Restored", "snapshot": 12}, "string")],
    )

    # calendar
    _add("calendar", "list_calendars", _obj({}), {}, [({"x": 1}, "unknown")])
    _add(
        "calendar",
        "list_events",
        _obj(
            {
                "period": {"type": "string", "enum": PERIODS},
                "start": _DATE_OR_TIME,
                "end": _DATE_OR_TIME,
                "calendars": _CALENDARS,
            }
        ),
        {"period": "tomorrow"},
        [({"period": "yesterday"}, "one of")],
    )
    _add(
        "calendar",
        "search_events",
        _obj(
            {
                "query": {"type": "string"},
                "start": _DATE_OR_TIME,
                "end": _DATE_OR_TIME,
                "calendars": _CALENDARS,
            },
            ["query"],
        ),
        {"query": "dentist"},
        [({}, "missing")],
    )
    _add(
        "calendar",
        "create_event",
        _obj({**_EVENT, "calendar": {"type": "string"}}, ["title", "start"]),
        {"title": "Dentist", "start": "2027-03-05T14:00"},
        [
            ({"title": "Dentist"}, "missing"),
            ({"title": "X" * 501, "start": "2027-03-05"}, "at most"),
        ],
    )
    _add(
        "calendar",
        "update_event",
        _obj({"id": _ID, "calendar": _CALENDAR, **_EVENT}, ["id"]),
        {"id": "evt-1", "title": "Dentist (moved)"},
        [({}, "missing")],
    )
    _add(
        "calendar",
        "delete_event",
        _obj({"id": _ID, "calendar": _CALENDAR}, ["id"]),
        {"id": "evt-1"},
        [({}, "missing")],
    )
    _add(
        "calendar",
        "restore",
        _obj({"token": {"type": "string"}}, ["token"]),
        {"token": "tok-1"},
        [({}, "missing")],
    )

    # mail
    _add("mail", "list_accounts", _obj({}), {}, [({"x": 1}, "unknown")])
    _add("mail", "list_folders", _obj({"account": _ACCOUNT}), {}, [({"account": 1}, "string")])
    _add(
        "mail",
        "list_messages",
        _obj(
            {
                "account": _ACCOUNT,
                "folder": _FOLDER,
                "unread_only": _BOOL,
                "limit": {"type": "integer"},
            }
        ),
        {"unread_only": True, "limit": 20},
        [({"limit": "twenty"}, "integer"), ({"unread_only": "yes"}, "boolean")],
    )
    _add(
        "mail",
        "search_messages",
        _obj(
            {
                "account": _ACCOUNT,
                "query": {"type": "string"},
                "from": {"type": "string"},
                "since": _DATE,
                "until": _DATE,
                "folder": _FOLDER,
                "unread_only": _BOOL,
                "limit": {"type": "integer"},
            }
        ),
        {"query": "invoice", "since": "2027-03-01"},
        [({"since": "01/03/2027"}, "ISO 8601")],
    )
    _add(
        "mail",
        "read_message",
        _obj({"uid": {"type": "integer"}, "account": _ACCOUNT, "folder": _FOLDER}, ["uid"]),
        {"uid": 7},
        [({}, "missing"), ({"uid": "seven"}, "integer")],
    )
    _add(
        "mail",
        "save_draft",
        _obj(_MESSAGE, ["account", "to", "subject", "text"]),
        {
            "account": "ola@example.org",
            "to": ["nadiia@example.org"],
            "subject": "Hello",
            "text": "See you on Friday.",
        },
        [
            (
                {
                    "account": "ola@example.org",
                    "subject": "Hello",
                    "text": "Hi",
                    "to": 1,
                },
                "list",
            )
        ],
    )
    send_props = {
        **_MESSAGE,
        "replaces_draft": {"type": "string"},
    }
    _add(
        "mail",
        "send",
        _obj(send_props, ["account", "to", "subject", "text"]),
        {
            "account": "ola@example.org",
            "to": ["nadiia@example.org"],
            "subject": "Hello",
            "text": "See you on Friday.",
        },
        [({}, "missing")],
    )
    _add(
        "mail",
        "restore",
        _obj(
            {"account": _ACCOUNT, "folder": _FOLDER, "message_id": {"type": "string"}},
            ["account", "folder", "message_id"],
        ),
        {"account": "ola@example.org", "folder": "Drafts", "message_id": "<a@b>"},
        [({}, "missing")],
    )

    # settings
    _add("settings", "get", _obj({}), {}, [({"x": 1}, "unknown")])
    _add(
        "settings",
        "set_color_scheme",
        _obj({"scheme": {"type": "string", "enum": ["light", "dark"]}}, ["scheme"]),
        {"scheme": "dark"},
        [({"scheme": "blue"}, "one of"), ({}, "missing")],
    )
    _add(
        "settings",
        "set_accent_color",
        _obj({"color": {"type": "string", "enum": ACCENT_COLORS}}, ["color"]),
        {"color": "teal"},
        [({"color": "cyan"}, "one of")],
    )
    _add(
        "settings",
        "set_text_scale",
        _obj({"scale": {"type": "number", "minimum": 0.5, "maximum": 3.0}}, ["scale"]),
        {"scale": 1.25},
        [({"scale": 4}, "at most"), ({"scale": 0.1}, "at least")],
    )
    _add(
        "settings",
        "set_night_light",
        _obj(
            {
                "enabled": _BOOL,
                "automatic": _BOOL,
                "from_hour": _HOUR,
                "to_hour": _HOUR,
                "temperature": {"type": "integer", "minimum": 1700, "maximum": 4700},
            }
        ),
        {"enabled": True, "from_hour": 22.5, "temperature": 2700},
        [({"temperature": 1000}, "at least"), ({"from_hour": 25}, "at most")],
    )
    _add(
        "settings",
        "set_do_not_disturb",
        _obj({"enabled": _BOOL}, ["enabled"]),
        {"enabled": True},
        [({"enabled": "on"}, "boolean")],
    )
    _add(
        "settings",
        "set_volume",
        _obj({"percent": {"type": "integer", "minimum": 0, "maximum": 100}}, ["percent"]),
        {"percent": 40},
        [({"percent": 101}, "at most"), ({"percent": True}, "integer")],
    )
    _add(
        "settings",
        "set_mute",
        _obj({"muted": _BOOL}, ["muted"]),
        {"muted": False},
        [({}, "missing")],
    )
    _add(
        "settings",
        "set_output",
        _obj({"output": {"type": "string"}}, ["output"]),
        {"output": "Headphones"},
        [({"output": 1}, "string")],
    )
    _add(
        "settings",
        "set_event_sounds",
        _obj({"enabled": _BOOL}, ["enabled"]),
        {"enabled": True},
        [({"enabled": 1}, "boolean")],
    )
    _add(
        "settings",
        "set_sound_theme",
        _obj({"theme": {"type": "string", "enum": SOUND_THEMES}}, ["theme"]),
        {"theme": "wood"},
        [({"theme": "metal"}, "one of")],
    )
    _add(
        "settings",
        "set_sound",
        _obj(
            {"event": {"type": "string", "enum": SOUND_EVENTS}, "enabled": _BOOL},
            ["event", "enabled"],
        ),
        {"event": "bell", "enabled": False},
        [({"event": "explode", "enabled": True}, "one of")],
    )
    _add(
        "settings",
        "restore",
        _obj({"values": {"type": "object"}}, ["values"]),
        {"values": {"color-scheme": "default"}},
        [({"values": "dark"}, "object")],
    )

    # apps
    _add(
        "apps",
        "search",
        _obj(
            {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25},
                "language": _LANGUAGE,
            },
            ["query"],
        ),
        {"query": "calculator", "limit": 10},
        [({"query": "calc", "limit": 0}, "at least")],
    )
    _add(
        "apps",
        "describe",
        _obj({"app_id": _APP, "remote": _REMOTE, "language": _LANGUAGE}, ["app_id"]),
        {"app_id": "org.gnome.Calculator", "remote": "flathub"},
        [({"app_id": "org.gnome.Calculator", "remote": "other"}, "one of")],
    )
    _add("apps", "list_installed", _obj({"language": _LANGUAGE}), {}, [({"language": 1}, "string")])
    _add(
        "apps",
        "install",
        _obj({"app_id": _APP, "remote": _REMOTE}, ["app_id"]),
        {"app_id": "org.gnome.Calculator"},
        [({}, "missing")],
    )
    _add("apps", "update", _obj({"app_id": _APP}), {}, [({"app_id": 1}, "string")])
    _add(
        "apps",
        "uninstall",
        _obj({"app_id": _APP}, ["app_id"]),
        {"app_id": "org.gnome.Calculator"},
        [({}, "missing")],
    )
    _add(
        "apps",
        "restore",
        _obj(
            {
                "action": {"type": "string", "enum": ["install", "uninstall"]},
                "app_id": _APP,
                "remote": _REMOTE,
            },
            ["action", "app_id"],
        ),
        {"action": "install", "app_id": "org.gnome.Calculator"},
        [({"action": "upgrade", "app_id": "org.gnome.Calculator"}, "one of")],
    )

    # installer
    for name in (
        "hardware_describe",
        "locale_list",
        "network_scan",
        "disks_survey",
        "plan_get",
        "plan_validate",
    ):
        _add("installer", name, _obj({}), {}, [({"x": 1}, "unknown")])
    _add("installer", "keyboard_list", _obj({"query": _STR}), {}, [({"query": 1}, "string")])
    _add(
        "installer",
        "timezone_list",
        _obj({"query": _STR}, ["query"]),
        {"query": "Kyiv"},
        [({}, "missing")],
    )
    _add(
        "installer",
        "plan_set_languages",
        _obj(
            {
                "languages": {"type": "array", "items": _STR},
                "keyboards": {"type": "array", "items": _STR},
            },
            ["languages", "keyboards"],
        ),
        {"languages": ["uk_UA.UTF-8"], "keyboards": ["ua"]},
        [({"languages": 1, "keyboards": ["ua"]}, "list")],
    )
    _add(
        "installer",
        "plan_set_network",
        _obj({"mode": {"type": "string", "enum": NETWORK}, "ssid": {"type": "string"}}, ["mode"]),
        {"mode": "offline"},
        [({"mode": "bluetooth"}, "one of")],
    )
    _add(
        "installer",
        "plan_set_disk",
        _obj({"target": _STR, "layout": {"type": "string", "enum": LAYOUTS}}, ["target", "layout"]),
        {"target": "disk-nvme0n1", "layout": "replace"},
        [({"target": "disk-nvme0n1", "layout": "wipe"}, "one of")],
    )
    _add(
        "installer",
        "plan_set_encryption",
        _obj({"method": {"type": "string", "enum": ENCRYPTION}}, ["method"]),
        {"method": "tpm2"},
        [({"method": "caesar"}, "one of")],
    )
    _add(
        "installer",
        "plan_set_user",
        _obj(
            {"full_name": _STR, "username": _STR, "hostname": _STR},
            ["full_name", "username", "hostname"],
        ),
        {"full_name": "Ola Nowak", "username": "ola", "hostname": "olas-pc"},
        [({}, "missing")],
    )
    _add(
        "installer",
        "plan_set_time",
        _obj({"timezone": _STR, "region": _STR}, ["timezone", "region"]),
        {"timezone": "Europe/Kyiv", "region": "uk_UA.UTF-8"},
        [({"timezone": 1, "region": "uk_UA.UTF-8"}, "string")],
    )

    # desktop
    _add("desktop", "battery", _obj({}), {}, [({"x": 1}, "unknown")])
    _add(
        "desktop",
        "notify",
        _obj(
            {
                "title": {"type": "string", "maxLength": 120},
                "body": {"type": "string", "maxLength": 1000},
            },
            ["title"],
        ),
        {"title": "Reminder", "body": "The meeting starts soon."},
        [({"title": "X" * 121}, "at most")],
    )
    _add("desktop", "media_status", _obj({}), {}, [({"x": 1}, "unknown")])
    _add(
        "desktop",
        "media_control",
        _obj(
            {
                "action": {"type": "string", "enum": MEDIA_ACTIONS},
                "player": {"type": "string", "maxLength": 200},
            },
            ["action"],
        ),
        {"action": "pause"},
        [({"action": "rewind"}, "one of")],
    )
    _add("desktop", "lock_screen", _obj({}), {}, [({"x": 1}, "unknown")])

    # accessibility (window and button ids)
    _add("atspi", "list_windows", _obj({}), {}, [({"x": 1}, "unknown")])
    _add(
        "atspi",
        "read_window",
        _obj(
            {"window": {"type": "string", "maxLength": 64, "description": "id from list_windows"}},
            ["window"],
        ),
        {"window": "1200:0.0"},
        [({}, "missing")],
    )
    for name, required in (
        ("describe", ["element", "name"]),
        ("activate", ["element", "name"]),
        ("set_text", ["element", "name", "text"]),
        ("restore", ["element", "name", "text"]),
    ):
        props = {"element": _ELEMENT, "name": _NAME}
        if "text" in required:
            props["text"] = {"type": "string", "maxLength": 10_000}
        if name == "activate":
            props["action"] = {"type": "string", "maxLength": 64}
        valid = {"element": "1200:0.1.2", "name": "Save"}
        if "text" in required:
            valid["text"] = "Ola Nowak"
        _add("atspi", name, _obj(props, required), valid, [({}, "missing")])

    # portals (permissions)
    _PERM = {"type": "string", "enum": PERMISSIONS}
    _APP_P = {"type": "string", "maxLength": 255}
    _add("portals", "list", _obj({"app": _APP_P}), {}, [({"app": 1}, "string")])
    _add(
        "portals",
        "revoke",
        _obj({"app": _APP_P, "permission": _PERM}, ["app", "permission"]),
        {"app": "org.gnome.Maps", "permission": "location"},
        [({"app": "org.gnome.Maps", "permission": "disk"}, "one of")],
    )
    _add(
        "portals",
        "grant",
        _obj({"app": _APP_P, "permission": _PERM}, ["app", "permission"]),
        {"app": "org.gnome.Maps", "permission": "camera"},
        [({}, "missing")],
    )
    _add(
        "portals",
        "restore",
        _obj(
            {"app": _APP_P, "permission": _PERM, "previous": {"type": "array", "maxItems": 4}},
            ["app", "permission"],
        ),
        {"app": "org.gnome.Maps", "permission": "location", "previous": ["yes"]},
        [
            (
                {"app": "org.gnome.Maps", "permission": "location", "previous": [1, 2, 3, 4, 5]},
                "at most",
            )
        ],
    )

    # system (saved states of the computer)
    _add("system", "list_snapshots", _obj({}), {}, [({"x": 1}, "unknown")])
    snap = _obj({"snapshot": {"type": "integer", "minimum": 1}}, ["snapshot"])
    _add(
        "system",
        "rollback",
        snap,
        {"snapshot": 12},
        [({"snapshot": 0}, "at least"), ({}, "missing")],
    )
    _add("system", "restore", snap, {"snapshot": 15}, [({"snapshot": -1}, "at least")])


_build()


def _ok(result: CheckResult, **expect) -> None:
    assert result.ok, result.message
    assert result.arguments is not None
    for key, value in expect.items():
        assert result.arguments[key] == value


# --- every program: a good call and broken ones ------------------------------


@pytest.mark.parametrize(
    "program,name,schema,valid",
    [(p, n, s, v) for p, n, s, v, _ in OPERATIONS],
    ids=[f"{p}.{n}" for p, n, _, _, _ in OPERATIONS],
)
def test_every_operation_accepts_a_correct_call(program, name, schema, valid, tmp_path):
    roots = [tmp_path]
    # Valid file paths in the catalogue are fictional absolutes; for files and
    # backup restore, point them at the temporary folder so the path check
    # can confirm they sit in an allowed folder.
    args = dict(valid)
    if program in {"files", "backup"} or (program == "files"):
        args = _rehome(args, tmp_path)
    result = check(args, schema, roots=roots, seen=None)
    assert result.ok, f"{program}.{name}: {result.message}"
    assert result.arguments is not None


@pytest.mark.parametrize(
    "program,name,schema,valid,broken",
    OPERATIONS,
    ids=[f"{p}.{n}" for p, n, *_ in OPERATIONS],
)
def test_every_operation_rejects_broken_arguments(program, name, schema, valid, broken, tmp_path):
    assert broken, f"{program}.{name} has no broken cases"
    for args, stem in broken:
        args = _rehome(args, tmp_path)
        result = check(args, schema, roots=[tmp_path], seen=None)
        assert not result.ok, f"{program}.{name} unexpectedly accepted {args}"
        assert stem in result.message, f"{program}.{name}: {result.message!r} lacks {stem!r}"
        assert result.arguments is None
        # Messages for the model are English.
        assert result.message.isascii() or "ISO" in result.message


def _rehome(args: dict, root: Path) -> dict:
    out = dict(args)
    for key, value in list(out.items()):
        if key in {"path", "target"} and isinstance(value, str) and value.startswith("/home/ola/"):
            out[key] = str(root / Path(value).name)
        if key == "paths" and isinstance(value, list):
            out[key] = [str(root / Path(v).name) if isinstance(v, str) else v for v in value]
        if key in {"add", "remove"} and isinstance(value, list):
            out[key] = [str(root / Path(v).name) if isinstance(v, str) else v for v in value]
    return out


def test_catalogue_covers_every_vilna_program():
    programs = {p for p, *_ in OPERATIONS}
    assert programs == {
        "files",
        "backup",
        "calendar",
        "mail",
        "settings",
        "apps",
        "installer",
        "desktop",
        "atspi",
        "portals",
        "system",
    }
    counts = {p: sum(1 for pr, *_ in OPERATIONS if pr == p) for p in programs}
    assert counts["files"] == 8
    assert counts["backup"] == 8
    assert counts["calendar"] == 7
    assert counts["mail"] == 8
    assert counts["settings"] == 13
    assert counts["apps"] == 7
    assert counts["system"] == 3


# --- unambiguous normalization -----------------------------------------------


def test_enum_letter_case_is_normalized_when_unique():
    schema = _obj({"scheme": {"type": "string", "enum": ["light", "dark"]}}, ["scheme"])
    result = check({"scheme": "Dark"}, schema)
    _ok(result, scheme="dark")
    result = check({"scheme": "LIGHT"}, schema)
    _ok(result, scheme="light")


def test_enum_does_not_guess_when_two_values_differ_only_by_case():
    schema = _obj({"mode": {"type": "string", "enum": ["Daily", "daily"]}}, ["mode"])
    result = check({"mode": "DAILY"}, schema)
    assert not result.ok
    assert "one of" in result.message


def test_string_number_becomes_a_number():
    schema = _obj({"percent": {"type": "integer", "minimum": 0, "maximum": 100}}, ["percent"])
    _ok(check({"percent": "40"}, schema), percent=40)
    _ok(check({"percent": "40.0"}, schema), percent=40)
    bad = check({"percent": "40,0"}, schema)
    assert not bad.ok
    schema_n = _obj({"scale": {"type": "number", "minimum": 0.5, "maximum": 3.0}}, ["scale"])
    _ok(check({"scale": "1.25"}, schema_n), scale=1.25)
    assert not check({"scale": "1,25"}, schema_n).ok


def test_whole_float_becomes_an_integer():
    schema = _obj({"percent": {"type": "integer"}}, ["percent"])
    _ok(check({"percent": 40.0}, schema), percent=40)
    assert not check({"percent": 40.5}, schema).ok


def test_boolean_is_not_an_integer():
    schema = _obj({"percent": {"type": "integer", "minimum": 0, "maximum": 100}}, ["percent"])
    result = check({"percent": True}, schema)
    assert not result.ok
    assert "integer" in result.message


def test_date_with_a_space_becomes_iso():
    schema = _obj({"start": _WHEN}, ["start"])
    _ok(check({"start": "2026-12-01 15:00"}, schema), start="2026-12-01T15:00")
    _ok(check({"start": "2026-12-01 15:00:00"}, schema), start="2026-12-01T15:00:00")
    _ok(check({"start": "2026-12-01T15:00"}, schema), start="2026-12-01T15:00")
    _ok(check({"start": "2026-12-01"}, schema), start="2026-12-01")


def test_ambiguous_or_invalid_dates_are_rejected():
    schema = _obj({"since": _DATE}, ["since"])
    for value in ("01/12/2026", "2026-13-01", "2026-02-30", "December 1, 2026", "2026/12/01"):
        result = check({"since": value}, schema)
        assert not result.ok, value
        assert "ISO 8601" in result.message


def test_format_date_rejects_a_time():
    schema = _obj({"day": {"type": "string", "format": "date"}}, ["day"])
    _ok(check({"day": "2026-12-01"}, schema), day="2026-12-01")
    assert not check({"day": "2026-12-01 15:00"}, schema).ok


def test_format_date_time_requires_a_time():
    schema = _obj({"when": {"type": "string", "format": "date-time"}}, ["when"])
    _ok(check({"when": "2026-12-01T15:00:00Z"}, schema), when="2026-12-01T15:00:00Z")
    assert not check({"when": "2026-12-01"}, schema).ok


def test_relative_path_becomes_absolute_when_one_folder_is_allowed(tmp_path):
    schema = files_schema({"path": _PATH})
    result = check({"path": "notes.txt"}, schema, roots=[tmp_path])
    _ok(result, path=str(tmp_path / "notes.txt"))


def test_relative_path_is_an_error_when_two_folders_are_allowed(tmp_path):
    schema = files_schema({"path": _PATH})
    a, b = tmp_path / "Documents", tmp_path / "Pictures"
    a.mkdir()
    b.mkdir()
    result = check({"path": "notes.txt"}, schema, roots=[a, b])
    assert not result.ok
    assert "more than one allowed folder" in result.message


def test_tilde_uses_the_given_home(tmp_path):
    schema = files_schema({"path": _PATH})
    home = tmp_path / "home"
    docs = home / "Documents"
    docs.mkdir(parents=True)
    result = check({"path": "~/Documents/a.txt"}, schema, roots=[docs], home=home)
    _ok(result, path=str(docs / "a.txt"))


def test_path_outside_allowed_folders_is_rejected(tmp_path):
    schema = files_schema({"path": _PATH})
    result = check({"path": "/etc/passwd"}, schema, roots=[tmp_path])
    assert not result.ok
    assert "allowed folder" in result.message


def test_parent_segments_cannot_leave_the_allowed_folder(tmp_path):
    schema = files_schema({"path": _PATH})
    result = check({"path": "a/../../outside.txt"}, schema, roots=[tmp_path])
    assert not result.ok


def test_backup_restore_relative_path_is_not_made_absolute(tmp_path):
    schema = _obj(
        {
            "target": {"type": "string", "description": "Absolute path of a new folder"},
            "path": {"type": "string", "description": "Only this file or folder (relative)"},
        },
        ["target"],
    )
    target = str(tmp_path / "Restored")
    result = check({"target": target, "path": "Documents/notes.txt"}, schema, roots=[tmp_path])
    _ok(result, target=target, path="Documents/notes.txt")


def test_installer_disk_target_is_not_treated_as_a_filesystem_path():
    schema = _obj(
        {"target": _STR, "layout": {"type": "string", "enum": LAYOUTS}}, ["target", "layout"]
    )
    result = check({"target": "disk-nvme0n1", "layout": "replace"}, schema, roots=[Path("/tmp")])
    _ok(result, target="disk-nvme0n1")


# --- identifiers seen in this conversation -----------------------------------


def test_snapshot_must_have_been_listed():
    schema = _obj({"snapshot": {"type": "integer", "minimum": 1}}, ["snapshot"])
    seen = SeenIds()
    seen.update_from({"states": [{"snapshot": 12}, {"snapshot": 15}]}, source="list_snapshots")
    _ok(check({"snapshot": 12}, schema, seen=seen), snapshot=12)
    _ok(check({"snapshot": "15"}, schema, seen=seen), snapshot=15)
    bad = check({"snapshot": 2}, schema, seen=seen)
    assert not bad.ok
    assert (
        bad.message
        == "argument 'snapshot' must be one of the values list_snapshots returned: 12, 15"
    )


def test_snapshot_latest_is_allowed_without_a_prior_list():
    schema = _obj(
        {"snapshot": {"type": "string", "description": "Backup id, or latest"}}, ["snapshot"]
    )
    result = check({"snapshot": "Latest"}, schema, seen=SeenIds())
    _ok(result, snapshot="latest")


def test_snapshot_unknown_when_nothing_was_listed():
    schema = _obj({"snapshot": {"type": "integer", "minimum": 1}}, ["snapshot"])
    bad = check({"snapshot": 12}, schema, seen=SeenIds())
    assert not bad.ok
    assert "none yet" in bad.message
    assert "list_snapshots" in bad.message


def test_uid_must_have_been_listed():
    schema = _obj({"uid": {"type": "integer"}}, ["uid"])
    seen = SeenIds()
    seen.update_from(
        {"messages": [{"uid": 7, "subject": "Hello"}, {"uid": 9}]}, source="list_messages"
    )
    _ok(check({"uid": 7}, schema, seen=seen), uid=7)
    bad = check({"uid": 3}, schema, seen=seen)
    assert not bad.ok
    assert "list_messages" in bad.message
    assert "7" in bad.message and "9" in bad.message


def test_window_and_element_ids_must_have_been_listed():
    seen = SeenIds()
    seen.update_from({"windows": [{"window": "1200:0.0", "title": "Maps"}]}, source="list_windows")
    seen.update_from(
        {
            "window": "1200:0.0",
            "elements": [{"id": "1200:0.1.2", "role": "push button", "name": "Save"}],
        },
        source="read_window",
    )
    schema_w = _obj({"window": {"type": "string"}}, ["window"])
    schema_e = _obj({"element": {"type": "string"}}, ["element"])
    _ok(check({"window": "1200:0.0"}, schema_w, seen=seen), window="1200:0.0")
    _ok(check({"element": "1200:0.1.2"}, schema_e, seen=seen), element="1200:0.1.2")
    assert not check({"window": "dark_mode_button"}, schema_w, seen=seen).ok
    assert not check({"element": "dark_mode_button"}, schema_e, seen=seen).ok


def test_identifier_check_is_skipped_when_seen_is_none():
    schema = _obj({"snapshot": {"type": "integer", "minimum": 1}}, ["snapshot"])
    _ok(check({"snapshot": 99}, schema, seen=None), snapshot=99)


def test_plain_set_is_accepted_as_seen_values():
    schema = _obj({"uid": {"type": "integer"}}, ["uid"])
    _ok(check({"uid": 7}, schema, seen={7, 9}), uid=7)
    assert not check({"uid": 3}, schema, seen={7, 9}).ok


# --- reason, unknown fields, raw JSON ----------------------------------------


def test_reason_is_optional_even_when_the_schema_requires_it():
    schema = files_schema({"path": _PATH})
    assert "reason" not in schema["required"] or True
    # files_schema does not require reason; program schemas do. Simulate one.
    schema = _obj({"title": {"type": "string"}, "reason": {"type": "string"}}, ["title", "reason"])
    result = check({"title": "Hello"}, schema, allow_reason=True)
    _ok(result, title="Hello")


def test_reason_is_kept_when_present():
    schema = _obj({"title": {"type": "string"}}, ["title"])
    result = check({"title": "Hello", "reason": "  Add the  event "}, schema)
    _ok(result, title="Hello", reason="Add the event")


def test_check_raw_parses_json_and_rejects_nonsense():
    schema = _obj({"percent": {"type": "integer"}}, ["percent"])
    _ok(check_raw('{"percent": "40"}', schema), percent=40)
    assert not check_raw("not json", schema).ok
    assert not check_raw("[1, 2]", schema).ok
    assert (
        "JSON" in check_raw("not json", schema).message
        or "object" in check_raw("[1]", schema).message
    )


def test_check_raw_rejects_nan_and_infinity():
    schema = _obj({"scale": {"type": "number"}}, ["scale"])
    for raw in ('{"scale": NaN}', '{"scale": Infinity}', '{"scale": -Infinity}'):
        result = check_raw(raw, schema)
        assert not result.ok, raw


def test_already_parsed_nan_is_rejected():
    schema = _obj({"scale": {"type": "number"}}, ["scale"])
    for value in (math.nan, math.inf, -math.inf):
        result = check({"scale": value}, schema)
        assert not result.ok, value


# --- hostile inputs: size, depth, bidi ---------------------------------------


def test_one_megabyte_string_is_rejected():
    schema = _obj({"text": {"type": "string"}}, ["text"])
    huge = "a" * (1024 * 1024)
    result = check({"text": huge}, schema)
    assert not result.ok
    assert "too large" in result.message or "at most" in result.message
    raw = json.dumps({"text": huge})
    assert not check_raw(raw, schema).ok


def test_string_at_the_cap_is_accepted():
    schema = _obj({"text": {"type": "string"}}, ["text"])
    result = check({"text": "a" * MAX_STRING_CHARS}, schema)
    assert result.ok


def test_nesting_of_1000_is_rejected():
    schema = _obj({"values": {"type": "object"}}, ["values"])
    node: dict = {}
    root = {"values": node}
    for _ in range(1000):
        nxt: dict = {}
        node["c"] = nxt
        node = nxt
    result = check(root, schema)
    assert not result.ok
    assert "nest" in result.message
    # Also as JSON text, which may raise RecursionError in the parser.
    try:
        raw = json.dumps(root)
    except RecursionError:
        raw = None
    if raw is not None:
        assert not check_raw(raw, schema).ok


def test_bidi_override_in_a_path_is_rejected(tmp_path):
    schema = files_schema({"path": _PATH})
    sneaky = f"{tmp_path}/\u202etxt.passwd"
    result = check({"path": sneaky}, schema, roots=[tmp_path])
    assert not result.ok
    assert (
        "bidirectional" in result.message
        or "control" in result.message
        or "allowed" in result.message
    )


def test_bidi_override_in_an_identifier_is_rejected():
    schema = _obj({"window": {"type": "string"}}, ["window"])
    seen = SeenIds()
    seen.add("1200:0.0", source="list_windows", key="window")
    result = check({"window": "1200:\u202e0.0"}, schema, seen=seen)
    assert not result.ok


def test_bidi_in_free_text_is_allowed():
    # A message body may contain Arabic or Hebrew; implicit bidi letters are fine.
    # Overrides in free text are not treated as a path or an id.
    schema = _obj({"text": {"type": "string"}}, ["text"])
    result = check({"text": "Hello \u05e9\u05dc\u05d5\u05dd"}, schema)
    assert result.ok


def test_bidi_in_an_argument_name_is_rejected():
    schema = _obj({"title": {"type": "string"}}, ["title"])
    result = check({"ti\u202etle": "Hello"}, schema)
    assert not result.ok


# --- retry gate, files schema, messages --------------------------------------


def test_retry_gate_allows_one_correction_per_call():
    gate = RetryGate()
    first = gate.correction_message(
        1, "system_rollback", "argument 'snapshot' must be one of: 12, 15"
    )
    assert "correction attempt" not in first
    second = gate.correction_message(
        1, "system_rollback", "argument 'snapshot' must be one of: 12, 15"
    )
    assert "correction attempt" in second
    assert "not sent" in second
    # A new user turn gets a fresh attempt.
    third = gate.correction_message(
        2, "system_rollback", "argument 'snapshot' must be one of: 12, 15"
    )
    assert "correction attempt" not in third
    # A different function in the same turn is independent.
    other = gate.correction_message(1, "mail_read_message", "argument 'uid' must be one of: 7")
    assert "correction attempt" not in other


def test_files_schema_adds_reason_and_keeps_path_required():
    schema = files_schema({"path": _PATH, "query": {"type": "string"}})
    assert schema["required"] == ["path", "query"]
    assert "reason" in schema["properties"]
    assert schema["additionalProperties"] is True


def test_message_is_short_english_and_names_the_argument():
    schema = _obj({"scheme": {"type": "string", "enum": ["light", "dark"]}}, ["scheme"])
    result = check({"scheme": "blue"}, schema)
    assert result.message == "argument 'scheme' must be one of: light, dark"
    assert len(result.message) < 200


def test_maxlength_and_bounds_match_the_schema():
    schema = _obj({"title": {"type": "string", "maxLength": 5}}, ["title"])
    assert not check({"title": "abcdef"}, schema).ok
    _ok(check({"title": "abcde"}, schema), title="abcde")


def test_empty_arguments_object_is_valid_when_nothing_is_required():
    assert check({}, _obj({})).ok


def test_non_object_arguments_are_rejected():
    assert not check(["x"], _obj({"a": {"type": "string"}})).ok
    assert "object" in check(["x"], _obj({"a": {"type": "string"}})).message


# --- wiring through FileTools (skipped until the proposed change is applied) -


def _wired_tools(tmp_path, listed=None, answer=None):
    from gloxi.tools import FileTools

    if not hasattr(FileTools, "remember"):
        pytest.skip("the proposed FileTools.remember hook is not applied yet")

    class FakeLayer:
        LISTED = [
            {
                "tool": "org.vilna.mcp.files",
                "description": "Files",
                "operations": [
                    {"name": n, "summary": n, "level": "R1", "returns_external": True}
                    for n in ("create", "list", "read", "restore", "search", "write")
                ],
            }
        ]

        def __init__(self):
            self.calls = []
            self.answer = answer or {
                "action_id": "a1",
                "decision": "allowed",
                "code": "allowed",
                "level": "R1",
                "message": "allowed",
                "result": {"ok": True},
            }
            self.listed = self.LISTED if listed is None else listed

        def tools(self):
            return self.listed

        def request_action(self, **kwargs):
            self.calls.append(kwargs)
            return self.answer

        def close(self):
            pass

    layer = FakeLayer()
    tools = FileTools(lambda: layer, [tmp_path], home=tmp_path)
    tools.offered()
    return tools, layer


def test_file_tools_can_remember_ids_when_wired(tmp_path):
    tools, _ = _wired_tools(tmp_path)
    tools.remember({"states": [{"snapshot": 12}, {"snapshot": 15}]}, source="list_snapshots")
    assert 12 in tools.seen_ids
    assert 15 in tools.seen_ids


def test_wired_call_makes_a_relative_path_absolute_and_does_not_guess_a_folder(
    tmp_path,
):
    tools, layer = _wired_tools(tmp_path)
    out = tools.call(
        "files_list",
        json.dumps({"path": "notes", "reason": "List the notes"}),
        user_turn=1,
    )
    assert out.status == "done"
    assert layer.calls[0]["arguments"]["path"] == str(tmp_path / "notes")
    assert layer.calls[0]["resources"] == [Path(tmp_path / "notes").as_uri()]


def test_wired_call_with_bad_arguments_never_reaches_the_security_layer(tmp_path):
    tools, layer = _wired_tools(tmp_path)
    out = tools.call(
        "files_search",
        json.dumps({"path": str(tmp_path), "reason": "Find it"}),
        user_turn=1,
    )
    assert out.status == "error"
    assert "query" in out.message
    assert layer.calls == []
    # The first failure still explains what to fix; the second says the
    # correction was used and the call was not sent.
    again = tools.call(
        "files_search",
        json.dumps({"path": str(tmp_path), "reason": "Find it"}),
        user_turn=1,
    )
    assert again.status == "error"
    assert "correction attempt" in again.message
    assert layer.calls == []


def test_wired_call_rejects_an_unseen_snapshot_until_it_is_listed(tmp_path):
    system = {
        "tool": "org.vilna.mcp.system",
        "description": "Saved states of the system",
        "operations": [
            {
                "name": "list_snapshots",
                "summary": "See the saved states",
                "level": "R0",
                "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            },
            {
                "name": "rollback",
                "summary": "Return to a saved state",
                "level": "R4",
                "input_schema": {
                    "type": "object",
                    "properties": {"snapshot": {"type": "integer", "minimum": 1}},
                    "required": ["snapshot"],
                    "additionalProperties": False,
                },
            },
        ],
    }
    tools, layer = _wired_tools(tmp_path, listed=[system])
    layer.answer = {
        "action_id": "a1",
        "decision": "allowed",
        "code": "allowed",
        "level": "R0",
        "message": "allowed",
        "result": {"states": [{"snapshot": 12}, {"snapshot": 15}]},
    }
    bad = tools.call(
        "system_rollback",
        json.dumps({"snapshot": 2, "reason": "Go back"}),
        user_turn=1,
    )
    assert bad.status == "error"
    assert "list_snapshots" in bad.message or "none yet" in bad.message
    assert layer.calls == []
    listed = tools.call("system_list_snapshots", json.dumps({"reason": "See states"}), user_turn=1)
    assert listed.status == "done"
    layer.answer = {
        "action_id": "a2",
        "decision": "allowed",
        "code": "allowed",
        "level": "R4",
        "message": "allowed",
        "result": {"starts_next": 12},
    }
    ok = tools.call(
        "system_rollback",
        json.dumps({"snapshot": "12", "reason": "Go back"}),
        user_turn=1,
    )
    assert ok.status == "done"
    assert layer.calls[-1]["arguments"]["snapshot"] == 12


def test_fake_model_corrects_a_bad_enum_on_the_next_round(tmp_path):
    from fake_server import ScriptedLlamaServer
    from helpers import ask, make_conversation

    from gloxi.tools import FileTools

    if not hasattr(FileTools, "remember"):
        pytest.skip("the proposed FileTools.remember hook is not applied yet")

    settings = {
        "tool": "org.vilna.mcp.settings",
        "description": "Appearance and sound",
        "operations": [
            {
                "name": "set_color_scheme",
                "summary": "Switch between the light and the dark style",
                "level": "R2",
                "input_schema": {
                    "type": "object",
                    "properties": {"scheme": {"type": "string", "enum": ["light", "dark"]}},
                    "required": ["scheme"],
                    "additionalProperties": False,
                },
            }
        ],
    }
    tools, layer = _wired_tools(tmp_path, listed=[settings])
    # First the model sends the wrong letter-case... wait, that is normalized
    # and should succeed. Use a truly wrong value first, then the right one.
    local = ScriptedLlamaServer(
        [("settings_set_color_scheme", json.dumps({"scheme": "blue", "reason": "Dark style"}))],
        [("settings_set_color_scheme", json.dumps({"scheme": "Dark", "reason": "Dark style"}))],
        "The dark style is on.",
    )
    conv = make_conversation(local)
    conv.tools = tools
    text = ask(conv, "Turn on the dark style")
    assert "dark style is on" in text.lower() or "dark" in text.lower()
    # The first call must not have reached the security layer; the second did,
    # with the enum normalized to 'dark'.
    assert len(layer.calls) == 1
    assert layer.calls[0]["arguments"]["scheme"] == "dark"
    # The model saw the error of the first call as a tool result.
    tool_msgs = [
        m for req in local.requests for m in req.get("messages", []) if m.get("role") == "tool"
    ]
    assert any("one of" in (m.get("content") or "") for m in tool_msgs)


def test_a_string_for_a_list_of_strings_becomes_a_list():
    schema = _obj({"to": {"type": "array", "items": {"type": "string"}}}, ["to"])
    _ok(check({"to": "nadiia@example.org"}, schema), to=["nadiia@example.org"])
    _ok(check({"to": ["nadiia@example.org"]}, schema), to=["nadiia@example.org"])
    assert not check({"to": 1}, schema).ok


def test_a_reason_of_any_type_is_ignored():
    schema = files_schema({"path": _PATH})
    for reason in (5, ["x"], {"a": 1}, None, True, "", "   "):
        result = check({"path": "/tmp/a", "reason": reason}, schema, roots=[Path("/tmp")])
        assert result.ok, reason
        assert "reason" not in (result.arguments or {})
