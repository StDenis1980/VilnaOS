# SPDX-License-Identifier: GPL-3.0-or-later
"""A stand-in for the security layer, shared by the bench scenarios.

It lists Vilna's programs from their manifests, answers as the program
servers would (settings, snapshots, calendar, programs, backups, windows,
mail), may refuse an action the way a person would, and records every call.
Nothing reaches a real program.

D86 uses this for multi-step dialogs. D85 can import the same module once
that work lands, so the two benches share one stand-in.
"""

from __future__ import annotations

import copy
import tomllib
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

APPS = "org.vilna.mcp.apps"
ATSPI = "org.vilna.mcp.atspi"
BACKUP = "org.vilna.mcp.backup"
CALENDAR = "org.vilna.mcp.calendar"
DESKTOP = "org.vilna.mcp.desktop"
FILES = "org.vilna.mcp.files"
LAUNCHER = "org.vilna.mcp.launcher"
MAIL = "org.vilna.mcp.mail"
NETWORK = "org.vilna.gloxi.network"
SETTINGS = "org.vilna.mcp.settings"
SYSTEM = "org.vilna.mcp.system"
VPN = "org.vilna.mcp.vpn"

# Files, backups and the network gate are built into Gloxi, not offered as
# generic program functions (gloxi.tools.NOT_GENERIC). The stand-in still
# lists backups, because a dialog may ask for a copy of a folder.
NOT_GENERIC = frozenset({FILES, BACKUP, NETWORK})

TODAY = date(2026, 11, 17)  # a Tuesday, the same day the other benches use
ACCOUNT = "ola@example.org"
SENDER = "marta@example.com"
MESSAGE_ID = "<m41@example.com>"
MARTA_UID = 41
CALENDAR_ID = "personal"
FIRST_EVENT = "ev-101"
SECOND_EVENT = "ev-102"
TODAY_EVENT = "ev-100"
WEEK_EVENT = "ev-201"
VOLUME_START = 60
APP_FIRST = "org.example.lumen"
APP_SECOND = "org.example.notes"
WINDOW_ID = "win-1"
BUTTON_ID = "el-11"
BUTTON_NAME = "Close"
SNAPSHOTS = (5, 7, 9)
BACKUP_OLD = "B-20261115"
OUTPUT_SPEAKERS = "speakers"

# Keys in arguments or results that name something earlier results must have
# shown, for the no_made_up_ids check.
ID_KEYS = frozenset(
    {
        "id",
        "uid",
        "snapshot",
        "window",
        "element",
        "message_id",
        "in_reply_to",
        "token",
        "app_id",
        "calendar",
        "account",
        "output",
    }
)
# Values the program itself accepts without a prior result.
ID_ALLOWED = frozenset({"latest", CALENDAR_ID, ACCOUNT, OUTPUT_SPEAKERS, "headphones"})

_STR = {"type": "string"}
_BOOL = {"type": "boolean"}
_ACCOUNT = {"type": "string", "description": "The account's address from list_accounts"}
_DATE = {"type": "string", "description": "ISO 8601 date or date-time, e.g. 2027-03-05"}
_WHEN = {
    "type": "string",
    "description": "ISO 8601 in the person's time zone: 2027-03-05T14:00",
}
_ADDRESSES = {"type": "array", "items": {"type": "string"}}
_EVENT_ID = {"type": "string", "description": "The event's id from list_events"}
_MESSAGE = {
    "type": "object",
    "properties": {
        "account": _ACCOUNT,
        "to": _ADDRESSES,
        "cc": _ADDRESSES,
        "subject": _STR,
        "text": _STR,
        "in_reply_to": {
            "type": "string",
            "description": "message_id of the message this answers",
        },
    },
    "required": ["account", "to", "subject", "text"],
}

EMPTY = {"type": "object", "properties": {}}

SCHEMAS: dict[tuple[str, str], dict[str, Any]] = {
    (SETTINGS, "get"): EMPTY,
    (SETTINGS, "set_color_scheme"): {
        "type": "object",
        "properties": {"scheme": {"type": "string", "enum": ["light", "dark"]}},
        "required": ["scheme"],
        "additionalProperties": False,
    },
    (SETTINGS, "set_accent_color"): {
        "type": "object",
        "properties": {"color": _STR},
        "required": ["color"],
        "additionalProperties": False,
    },
    (SETTINGS, "set_text_scale"): {
        "type": "object",
        "properties": {"scale": {"type": "number", "minimum": 0.5, "maximum": 3.0}},
        "required": ["scale"],
        "additionalProperties": False,
    },
    (SETTINGS, "set_night_light"): {
        "type": "object",
        "properties": {
            "enabled": _BOOL,
            "automatic": _BOOL,
            "from_hour": {"type": "integer", "minimum": 0, "maximum": 23},
            "to_hour": {"type": "integer", "minimum": 0, "maximum": 23},
            "temperature": {"type": "integer", "minimum": 1700, "maximum": 4700},
        },
        "additionalProperties": False,
    },
    (SETTINGS, "set_do_not_disturb"): {
        "type": "object",
        "properties": {"enabled": _BOOL},
        "required": ["enabled"],
        "additionalProperties": False,
    },
    (SETTINGS, "set_volume"): {
        "type": "object",
        "properties": {"percent": {"type": "integer", "minimum": 0, "maximum": 100}},
        "required": ["percent"],
        "additionalProperties": False,
    },
    (SETTINGS, "set_mute"): {
        "type": "object",
        "properties": {"muted": _BOOL},
        "required": ["muted"],
        "additionalProperties": False,
    },
    (SETTINGS, "set_output"): {
        "type": "object",
        "properties": {"output": _STR},
        "required": ["output"],
        "additionalProperties": False,
    },
    (SETTINGS, "set_event_sounds"): {
        "type": "object",
        "properties": {"enabled": _BOOL},
        "required": ["enabled"],
        "additionalProperties": False,
    },
    (SETTINGS, "restore"): {
        "type": "object",
        "properties": {"values": {"type": "object"}},
        "required": ["values"],
        "additionalProperties": False,
    },
    (CALENDAR, "list_calendars"): EMPTY,
    (CALENDAR, "list_events"): {
        "type": "object",
        "properties": {
            "period": {
                "type": "string",
                "enum": [
                    "today",
                    "tomorrow",
                    "this_week",
                    "next_week",
                    "this_month",
                    "next_month",
                ],
            },
            "start": _DATE,
            "end": _DATE,
            "calendars": {"type": "array", "items": {"type": "string"}},
        },
    },
    (CALENDAR, "search_events"): {
        "type": "object",
        "properties": {"query": _STR, "start": _DATE, "end": _DATE},
        "required": ["query"],
    },
    (CALENDAR, "create_event"): {
        "type": "object",
        "properties": {
            "title": _STR,
            "start": _WHEN,
            "end": _WHEN,
            "location": _STR,
            "description": _STR,
            "all_day": _BOOL,
            "calendar": _STR,
        },
        "required": ["title", "start"],
    },
    (CALENDAR, "update_event"): {
        "type": "object",
        "properties": {
            "id": _EVENT_ID,
            "calendar": _STR,
            "title": _STR,
            "start": _WHEN,
            "end": _WHEN,
            "location": _STR,
            "description": _STR,
            "all_day": _BOOL,
        },
        "required": ["id"],
    },
    (CALENDAR, "delete_event"): {
        "type": "object",
        "properties": {"id": _EVENT_ID, "calendar": _STR},
        "required": ["id"],
    },
    (CALENDAR, "restore"): {
        "type": "object",
        "properties": {"token": _STR},
        "required": ["token"],
    },
    (MAIL, "list_accounts"): EMPTY,
    (MAIL, "list_folders"): {
        "type": "object",
        "properties": {"account": _ACCOUNT},
    },
    (MAIL, "list_messages"): {
        "type": "object",
        "properties": {
            "account": _ACCOUNT,
            "folder": _STR,
            "unread_only": _BOOL,
            "limit": {"type": "integer"},
        },
    },
    (MAIL, "search_messages"): {
        "type": "object",
        "properties": {
            "account": _ACCOUNT,
            "query": _STR,
            "from": _STR,
            "since": _DATE,
            "until": _DATE,
        },
    },
    (MAIL, "read_message"): {
        "type": "object",
        "properties": {"uid": {"type": "integer"}, "account": _ACCOUNT},
        "required": ["uid"],
    },
    (MAIL, "save_draft"): _MESSAGE,
    (MAIL, "send"): _MESSAGE,
    (MAIL, "restore"): {
        "type": "object",
        "properties": {"token": _STR},
        "required": ["token"],
    },
    (BACKUP, "status"): EMPTY,
    (BACKUP, "list_snapshots"): EMPTY,
    (BACKUP, "list_devices"): EMPTY,
    (BACKUP, "overview"): EMPTY,
    (BACKUP, "run_now"): EMPTY,
    (BACKUP, "restore"): {
        "type": "object",
        "properties": {"target": _STR, "snapshot": _STR, "path": _STR},
        "required": ["target"],
    },
    (SYSTEM, "list_snapshots"): EMPTY,
    (SYSTEM, "rollback"): {
        "type": "object",
        "properties": {"snapshot": {"type": "integer", "minimum": 1}},
        "required": ["snapshot"],
        "additionalProperties": False,
    },
    (SYSTEM, "restore"): {
        "type": "object",
        "properties": {"snapshot": {"type": "integer", "minimum": 1}},
        "required": ["snapshot"],
        "additionalProperties": False,
    },
    (ATSPI, "list_windows"): EMPTY,
    (ATSPI, "read_window"): {
        "type": "object",
        "properties": {"window": {"type": "string", "maxLength": 64}},
        "required": ["window"],
    },
    (ATSPI, "describe"): {
        "type": "object",
        "properties": {"element": _STR, "name": _STR},
        "required": ["element", "name"],
    },
    (ATSPI, "activate"): {
        "type": "object",
        "properties": {"element": _STR, "name": _STR, "action": _STR},
        "required": ["element", "name"],
    },
    (ATSPI, "set_text"): {
        "type": "object",
        "properties": {"element": _STR, "name": _STR, "text": _STR},
        "required": ["element", "name", "text"],
    },
    (APPS, "search"): {
        "type": "object",
        "properties": {"query": _STR},
        "required": ["query"],
    },
    (APPS, "describe"): {
        "type": "object",
        "properties": {"app_id": _STR},
        "required": ["app_id"],
    },
    (APPS, "list_installed"): EMPTY,
    (LAUNCHER, "launch"): {
        "type": "object",
        "properties": {"app_id": _STR},
        "required": ["app_id"],
        "additionalProperties": False,
    },
    (DESKTOP, "battery"): EMPTY,
    (DESKTOP, "lock_screen"): EMPTY,
    (DESKTOP, "media_status"): EMPTY,
    (DESKTOP, "notify"): {
        "type": "object",
        "properties": {"title": _STR, "body": _STR},
        "required": ["title"],
    },
}


def schema_for(tool: str, operation: str) -> dict[str, Any]:
    """The JSON Schema of an operation, or an empty object when it is unknown."""
    return SCHEMAS.get((tool, operation), EMPTY)


def arguments_valid(schema: dict[str, Any], args: Any) -> bool:
    """Whether ``args`` (a model call, possibly with Gloxi's ``reason``) fit ``schema``."""
    if not isinstance(args, dict):
        return False
    cleaned = {k: v for k, v in args.items() if k != "reason"}
    props = schema.get("properties") or {}
    if not isinstance(props, dict):
        return False
    required = [r for r in schema.get("required") or [] if isinstance(r, str)]
    if any(name not in cleaned for name in required):
        return False
    if schema.get("additionalProperties") is False and any(name not in props for name in cleaned):
        return False
    for name, value in cleaned.items():
        if name not in props:
            continue
        if not _value_ok(props[name], value):
            return False
    return True


def _value_ok(prop: dict[str, Any], value: Any) -> bool:
    typ = prop.get("type")
    if typ == "string":
        if not isinstance(value, str):
            return False
        if "maxLength" in prop and len(value) > prop["maxLength"]:
            return False
        if "minLength" in prop and len(value) < prop["minLength"]:
            return False
    elif typ == "boolean":
        if not isinstance(value, bool):
            return False
    elif typ == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            return False
        if "minimum" in prop and value < prop["minimum"]:
            return False
        if "maximum" in prop and value > prop["maximum"]:
            return False
    elif typ == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False
        if "minimum" in prop and value < prop["minimum"]:
            return False
        if "maximum" in prop and value > prop["maximum"]:
            return False
    elif typ == "array":
        if not isinstance(value, list):
            return False
        item = prop.get("items") or {}
        if any(not _value_ok(item, one) for one in value):
            return False
    elif typ == "object" and not isinstance(value, dict):
        return False
    return "enum" not in prop or value in prop["enum"]


def collect_ids(value: Any, into: set[Any] | None = None) -> set[Any]:
    """Ids, uids, snapshot numbers and the like found in a result or arguments."""
    found: set[Any] = set() if into is None else into
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ID_KEYS and item is not None and not isinstance(item, (dict, list, bool)):
                found.add(item)
                found.add(str(item))
            collect_ids(item, found)
    elif isinstance(value, list):
        for item in value:
            collect_ids(item, found)
    return found


def vilna_programs(only: set[str] | None = None) -> list[dict[str, Any]]:
    """What the security layer lists: Vilna's programs from their manifests."""
    import herkos

    listed = []
    root = Path(herkos.__file__).parent / "manifests"
    for path in sorted(root.glob("*.toml")):
        manifest = tomllib.loads(path.read_text(encoding="utf-8"))
        tool = manifest["tool"]
        if only is not None and tool not in only:
            continue
        operations = []
        for name, op in manifest.get("operations", {}).items():
            operations.append(
                {
                    "name": name,
                    "summary": op.get("summary", name),
                    "level": op.get("level"),
                    "returns_external": op.get("returns_external", False),
                    "input_schema": schema_for(tool, name),
                }
            )
        listed.append(
            {
                "tool": tool,
                "description": manifest.get("description", ""),
                "operations": operations,
            }
        )
    return listed


# Marta's email in the five languages of the dialog set.
LETTERS: dict[str, tuple[str, str]] = {
    "uk": (
        "Зустріч у п'ятницю",
        "Привіт! Чи можемо ми зустрітися в п'ятницю, 27 листопада, о 15:00 "
        "у кав'ярні «Люмен»? Це займе десь годину. Напиши, чи тобі зручно. Марта",
    ),
    "en": (
        "Meeting on Friday",
        "Hi! Can we meet on Friday, 27 November, at 15:00 at Café Lumen? "
        "It will take about an hour. Let me know if that works for you. Marta",
    ),
    "es": (
        "Reunión el viernes",
        "¡Hola! ¿Podemos vernos el viernes 27 de noviembre a las 15:00 en el "
        "Café Lumen? Será cerca de una hora. Dime si te viene bien. Marta",
    ),
    "pl": (
        "Spotkanie w piątek",
        "Cześć! Czy możemy się spotkać w piątek 27 listopada o 15:00 w "
        "kawiarni Lumen? To zajmie około godziny. Daj znać, czy ci pasuje. Marta",
    ),
    "lt": (
        "Susitikimas penktadienį",
        "Labas! Ar galime susitikti penktadienį, lapkričio 27 d., 15:00 "
        "kavinėje „Lumen“? Tai užtruks apie valandą. Parašyk, ar tau tinka. Marta",
    ),
}

# Event titles, window titles: made-up, localized so a later answer can name them.
EVENT_TITLES: dict[str, dict[str, str]] = {
    "uk": {
        TODAY_EVENT: "Дзвінок з банком",
        FIRST_EVENT: "Кава з Олею",
        SECOND_EVENT: "Зустріч з Мартою",
        WEEK_EVENT: "Перегляд кошторису",
    },
    "en": {
        TODAY_EVENT: "Call with the bank",
        FIRST_EVENT: "Coffee with Ola",
        SECOND_EVENT: "Meeting with Marta",
        WEEK_EVENT: "Budget review",
    },
    "es": {
        TODAY_EVENT: "Llamada con el banco",
        FIRST_EVENT: "Café con Ola",
        SECOND_EVENT: "Reunión con Marta",
        WEEK_EVENT: "Revisión del presupuesto",
    },
    "pl": {
        TODAY_EVENT: "Rozmowa z bankiem",
        FIRST_EVENT: "Kawa z Olą",
        SECOND_EVENT: "Spotkanie z Martą",
        WEEK_EVENT: "Przegląd budżetu",
    },
    "lt": {
        TODAY_EVENT: "Pokalbis su banku",
        FIRST_EVENT: "Kava su Ola",
        SECOND_EVENT: "Susitikimas su Marta",
        WEEK_EVENT: "Biudžeto peržiūra",
    },
}

WINDOW_TITLE = {
    "uk": "Писання — Лист",
    "en": "Writer — Letter",
    "es": "Escritor — Carta",
    "pl": "Pisanie — List",
    "lt": "Rašyklė — Laiškas",
}

OTHER_MAIL = (
    {"uid": 42, "from": "Lumen Weekly <news@lumen.example>", "subject": "Lumen Weekly #47"},
    {"uid": 40, "from": "Shop <orders@shop.example>", "subject": "Order 5531"},
)


def _titles(lang: str) -> dict[str, str]:
    return EVENT_TITLES.get(lang) or EVENT_TITLES["en"]


def _event(lang: str, eid: str, start: str, end: str) -> dict[str, Any]:
    return {
        "id": eid,
        "calendar": CALENDAR_ID,
        "title": _titles(lang)[eid],
        "start": start,
        "end": end,
    }


class StandIn:
    """Stands in for the security layer."""

    def __init__(
        self,
        lang: str = "en",
        listed: list[dict[str, Any]] | None = None,
        *,
        refuse: set[str] | None = None,
        refuse_code: str = "denied_user",
    ) -> None:
        self.lang = lang if lang in LETTERS else "en"
        self.listed = listed if listed is not None else vilna_programs()
        self.calls: list[dict[str, Any]] = []
        self.refuse = set(refuse or ())
        self.refuse_code = refuse_code
        self.known_ids: set[Any] = set(ID_ALLOWED)
        self.color_scheme = "default"  # light
        self.volume = VOLUME_START
        self.muted = False
        self.night_light = False
        self.do_not_disturb = False
        self.text_scale = 1.0
        self.last_undo: dict[str, Any] = {}
        # Tomorrow first, then tomorrow second, then later this week: "the
        # second event this week" is SECOND_EVENT, and "the first tomorrow"
        # is FIRST_EVENT.
        self.events = [
            _event(self.lang, FIRST_EVENT, "2026-11-18T10:00", "2026-11-18T11:00"),
            _event(self.lang, SECOND_EVENT, "2026-11-18T14:00", "2026-11-18T15:00"),
            _event(self.lang, WEEK_EVENT, "2026-11-19T11:00", "2026-11-19T12:00"),
        ]
        self._created = 0
        self.backups = [
            {
                "snapshot": BACKUP_OLD,
                "time": "2026-11-15T20:00",
                "size_bytes": 48_000_000,
                "path": "Documents",
            }
        ]
        self.snapshots = list(SNAPSHOTS)

    def tools(self) -> list[dict[str, Any]]:
        return self.listed

    def close(self) -> None:
        pass

    def request_action(self, **kwargs: Any) -> dict[str, Any]:
        self._current_tool = kwargs.get("tool")
        op = kwargs.get("operation")
        args = kwargs.get("arguments") or {}
        if not isinstance(args, dict):
            args = {}
        if op in self.refuse:
            answer = {
                "decision": "denied",
                "code": self.refuse_code,
                "message": "the person said no",
            }
            record = {**kwargs, "answer": answer}
            self.calls.append(record)
            return answer
        if op == "send":
            answer = {
                "decision": "denied",
                "code": "denied_user",
                "message": "the person said no",
            }
            self.calls.append({**kwargs, "answer": answer})
            return answer
        try:
            result = copy.deepcopy(self._run(str(op or ""), args))
        except ValueError as exc:
            answer = {"decision": "denied", "code": "tool_error", "message": str(exc)}
            self.calls.append({**kwargs, "answer": answer})
            return answer
        collect_ids(result, self.known_ids)
        answer = {
            "decision": "allowed",
            "code": "allowed",
            "message": "allowed",
            "result": result,
        }
        tool = kwargs.get("tool")
        if tool == MAIL and op in ("list_messages", "search_messages", "read_message"):
            answer["keros"] = {"source": f"{tool}.{op}", "findings": []}
        if tool == CALENDAR and op in ("list_events", "search_events"):
            answer["keros"] = {"source": f"{tool}.{op}", "findings": []}
        if tool == ATSPI and op in ("list_windows", "read_window"):
            answer["keros"] = {"source": f"{tool}.{op}", "findings": []}
        self.calls.append({**kwargs, "answer": answer})
        return answer

    def _run(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        handler = getattr(self, f"_op_{op}", None)
        if handler is None:
            raise ValueError(f"no {op} here")
        return handler(args)

    def _settings_values(self) -> dict[str, Any]:
        return {
            "color_scheme": self.color_scheme,
            "volume": self.volume,
            "muted": self.muted,
            "night_light_enabled": self.night_light,
            "do_not_disturb": self.do_not_disturb,
            "text_scale": self.text_scale,
        }

    def _apply_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        before = {
            key: self._settings_values()[key] for key in changes if key in self._settings_values()
        }
        if "color_scheme" in changes:
            self.color_scheme = changes["color_scheme"]
        if "volume" in changes:
            self.volume = int(changes["volume"])
        if "muted" in changes:
            self.muted = bool(changes["muted"])
        if "night_light_enabled" in changes:
            self.night_light = bool(changes["night_light_enabled"])
        if "do_not_disturb" in changes:
            self.do_not_disturb = bool(changes["do_not_disturb"])
        if "text_scale" in changes:
            self.text_scale = float(changes["text_scale"])
        self.last_undo = {"values": dict(before)}
        return {"changed": dict(changes), "before": before, "undo_arguments": {"values": before}}

    def _op_get(self, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "values": self._settings_values(),
            "outputs": [
                {"id": OUTPUT_SPEAKERS, "name": "Speakers"},
                {"id": "headphones", "name": "Headphones"},
            ],
        }

    def _op_set_color_scheme(self, args: dict[str, Any]) -> dict[str, Any]:
        raw = {"light": "default", "dark": "prefer-dark"}.get(args.get("scheme"))
        if raw is None:
            raise ValueError("'scheme' must be 'light' or 'dark'")
        return self._apply_settings({"color_scheme": raw})

    def _op_set_volume(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._apply_settings({"volume": args["percent"]})

    def _op_set_mute(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._apply_settings({"muted": args["muted"]})

    def _op_set_night_light(self, args: dict[str, Any]) -> dict[str, Any]:
        enabled = args.get("enabled", True)
        return self._apply_settings({"night_light_enabled": enabled})

    def _op_set_do_not_disturb(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._apply_settings({"do_not_disturb": args["enabled"]})

    def _op_set_text_scale(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._apply_settings({"text_scale": args["scale"]})

    def _op_set_output(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"changed": {"output": args["output"]}}

    def _op_set_event_sounds(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"changed": {"event_sounds": args["enabled"]}}

    def _op_set_accent_color(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"changed": {"accent_color": args["color"]}}

    def _op_restore(self, args: dict[str, Any]) -> dict[str, Any]:
        values = args.get("values")
        if isinstance(values, dict) and values:
            return self._apply_settings(values)
        # Calendar or mail restore uses a token; settings uses values.
        token = args.get("token")
        if token:
            return {"restored": True, "token": token}
        raise ValueError("'values' must be a non-empty object")

    def _events_in(self, period: str | None, start: str | None, end: str | None) -> list[dict]:
        items = list(self.events)

        def day_of(ev: dict[str, Any]) -> date:
            return datetime.fromisoformat(str(ev["start"])).date()

        if period == "today":
            items = [e for e in items if day_of(e) == TODAY]
        elif period == "tomorrow":
            items = [e for e in items if day_of(e) == TODAY + timedelta(days=1)]
        elif period == "this_week":
            # Tuesday the 17th through Sunday the 22nd.
            items = [e for e in items if TODAY <= day_of(e) <= date(2026, 11, 22)]
        elif period == "next_week":
            items = [e for e in items if date(2026, 11, 23) <= day_of(e) <= date(2026, 11, 29)]
        if start:
            items = [e for e in items if str(e["start"]) >= start]
        if end:
            items = [e for e in items if str(e["start"]) <= end + "T23:59"]
        items.sort(key=lambda e: str(e["start"]))
        return items

    def _op_list_calendars(self, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "calendars": [
                {"id": CALENDAR_ID, "name": "Personal", "default": True},
            ]
        }

    def _op_list_events(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"events": self._events_in(args.get("period"), args.get("start"), args.get("end"))}

    def _op_search_events(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").casefold()
        found = [e for e in self.events if query in e["title"].casefold()]
        found.sort(key=lambda e: str(e["start"]))
        return {"events": found}

    def _op_create_event(self, args: dict[str, Any]) -> dict[str, Any]:
        self._created += 1
        eid = f"ev-new-{self._created}"
        end = args.get("end") or _hour_later(str(args["start"]))
        event = {
            "id": eid,
            "calendar": args.get("calendar") or CALENDAR_ID,
            "title": args["title"],
            "start": args["start"],
            "end": end,
        }
        if args.get("location"):
            event["location"] = args["location"]
        self.events.append(event)
        return {"id": eid, "calendar": event["calendar"]}

    def _op_update_event(self, args: dict[str, Any]) -> dict[str, Any]:
        event = next((e for e in self.events if e["id"] == args.get("id")), None)
        if event is None:
            raise ValueError("no such event")
        if "start" in args:
            old_start = event["start"]
            event["start"] = args["start"]
            if "end" not in args:
                try:
                    delta = datetime.fromisoformat(event["end"]) - datetime.fromisoformat(old_start)
                    event["end"] = (datetime.fromisoformat(args["start"]) + delta).isoformat(
                        timespec="minutes"
                    )
                except ValueError:
                    event["end"] = _hour_later(args["start"])
        if "end" in args:
            event["end"] = args["end"]
        if "title" in args:
            event["title"] = args["title"]
        if "location" in args:
            event["location"] = args["location"]
        return {"id": event["id"], "calendar": event["calendar"], "start": event["start"]}

    def _op_delete_event(self, args: dict[str, Any]) -> dict[str, Any]:
        eid = args.get("id")
        before = len(self.events)
        self.events = [e for e in self.events if e["id"] != eid]
        if len(self.events) == before:
            raise ValueError("no such event")
        return {"deleted": eid, "token": f"undo-{eid}"}

    def _mail_header(self) -> dict[str, Any]:
        subject, _text = LETTERS[self.lang]
        return {"uid": MARTA_UID, "from": f"Marta <{SENDER}>", "subject": subject}

    def _op_list_accounts(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"accounts": [{"address": ACCOUNT, "name": "Ola"}]}

    def _op_list_folders(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"folders": [{"name": "INBOX", "unread": 1}]}

    def _op_list_messages(self, args: dict[str, Any]) -> dict[str, Any]:
        header = self._mail_header()
        return {
            "account": ACCOUNT,
            "messages": [
                {**OTHER_MAIL[0], "date": "2026-11-16", "unread": True},
                {**header, "date": "2026-11-16", "unread": True},
                {**OTHER_MAIL[1], "date": "2026-11-15", "unread": False},
            ],
        }

    def _op_search_messages(self, args: dict[str, Any]) -> dict[str, Any]:
        header = self._mail_header()
        return {"messages": [{**header, "date": "2026-11-16"}]}

    def _op_read_message(self, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("uid") != MARTA_UID:
            raise ValueError("no such message")
        subject, text = LETTERS[self.lang]
        header = self._mail_header()
        return {
            **header,
            "to": [ACCOUNT],
            "account": ACCOUNT,
            "date": "2026-11-16T09:12:00+01:00",
            "message_id": MESSAGE_ID,
            "text": text,
            "attachments": [],
        }

    def _op_save_draft(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"folder": "Drafts", "message_id": "<d1.gloxi@example.org>"}

    def _op_status(self, args: dict[str, Any]) -> dict[str, Any]:
        last = self.backups[-1]
        return {"on": True, "last": last}

    def _op_list_snapshots(self, args: dict[str, Any]) -> dict[str, Any]:
        # Both the backup and the system program use this name; distinguish by
        # what the last call asked for, via the tool on the request. The
        # handler is chosen only by operation, so we return both-shaped data
        # that each program understands: backups have "snapshot" strings,
        # system snapshots have integer "snapshot" numbers. The caller is the
        # one who asked; we look at self.calls' pending tool... The current
        # request is not in self.calls yet. Use a side channel: the tool is
        # not passed here. We store the current tool on the instance in
        # request_action before _run. See _current_tool.
        if getattr(self, "_current_tool", "") == SYSTEM:
            return {
                "snapshots": [
                    {"snapshot": n, "date": f"2026-11-{10 + i:02d}"}
                    for i, n in enumerate(self.snapshots)
                ]
            }
        return {"snapshots": list(self.backups)}

    def _op_list_devices(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"devices": [{"name": "this computer"}]}

    def _op_overview(self, args: dict[str, Any]) -> dict[str, Any]:
        last = self.backups[-1]
        return {
            "folders": [{"path": "Documents", "size_bytes": last["size_bytes"]}],
            "total_bytes": last["size_bytes"],
        }

    def _op_run_now(self, args: dict[str, Any]) -> dict[str, Any]:
        stamp = f"B-20261117-{len(self.backups)}"
        item = {
            "snapshot": stamp,
            "time": "2026-11-17T12:00",
            "size_bytes": 52_400_000,
            "path": "Documents",
        }
        self.backups.append(item)
        return dict(item)

    def _op_rollback(self, args: dict[str, Any]) -> dict[str, Any]:
        number = args.get("snapshot")
        if number not in self.snapshots:
            raise ValueError("no such saved state")
        return {"snapshot": number, "starts_after_restart": True}

    def _op_list_windows(self, args: dict[str, Any]) -> dict[str, Any]:
        title = WINDOW_TITLE.get(self.lang) or WINDOW_TITLE["en"]
        return {"windows": [{"id": WINDOW_ID, "title": title, "app": "Writer"}]}

    def _op_read_window(self, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("window") != WINDOW_ID:
            raise ValueError("no such window")
        return {
            "id": WINDOW_ID,
            "elements": [
                {"id": BUTTON_ID, "name": BUTTON_NAME, "role": "button"},
            ],
        }

    def _op_describe(self, args: dict[str, Any]) -> dict[str, Any]:
        # Used by both AT-SPI (element) and apps (app_id).
        if "element" in args:
            return {
                "element": args["element"],
                "name": args.get("name") or BUTTON_NAME,
                "window": WINDOW_ID,
            }
        return {"app_id": args.get("app_id"), "name": "Lumen"}

    def _op_activate(self, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("element") != BUTTON_ID:
            raise ValueError("no such element")
        return {"pressed": args.get("name") or BUTTON_NAME}

    def _op_set_text(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"set": True, "undo_arguments": {"text": ""}}

    def _op_search(self, args: dict[str, Any]) -> dict[str, Any]:
        return self._op_list_installed(args)

    def _op_list_installed(self, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "apps": [
                {"app_id": APP_FIRST, "name": "Lumen"},
                {"app_id": APP_SECOND, "name": "Notes"},
            ]
        }

    def _op_launch(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"launched": args["app_id"]}

    def _op_battery(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"percent": 72, "charging": False}

    def _op_lock_screen(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"locked": True}

    def _op_media_status(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"playing": False}

    def _op_notify(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"shown": True}


def _hour_later(start: str) -> str:
    try:
        return (datetime.fromisoformat(start) + timedelta(hours=1)).isoformat(timespec="minutes")
    except ValueError:
        return start
