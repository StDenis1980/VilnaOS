# SPDX-License-Identifier: GPL-3.0-or-later
"""D252: hostile tests for the desktop MCP servers (mcp/desktop).

The package holds three servers: ``vilna-mcp-desktop`` (battery, notifications,
media players, screen lock; desktop.py), ``vilna-mcp-portals`` (app
permissions; portals.py) and ``vilna-mcp-atspi`` (windows of other apps;
atspi.py). The neighbouring ``test_hostile_desktop.py`` covers atspi and
portals; these tests add the desktop server itself and what that file does
not check:

* argument names with prototype names, nested objects, case, spacing,
  zero-width, BiDi and NUL characters, on every tool of the three servers;
* values outside the declared lengths and enumerations, wrong types, huge
  strings and control characters;
* attempts to make a server run a command or open something: shell
  metacharacters, flag-like values, paths, URI schemes, command-like action,
  player and app names, while every way Python can start a program is
  trapped, and every D-Bus call a fake bus sees is one the manifest allows;
* names that come from other programs (players, metadata, notifications)
  stay data.

Everything runs on fake buses and fake accessibility trees: offline, no root,
only invented data.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import time
from pathlib import Path

import pytest
from fakes import FakeBus, FakeNode

from vilna_mcp_desktop import atspi, desktop, portals
from vilna_mcp_desktop.atspi import Apps
from vilna_mcp_desktop.desktop import MPRIS_PREFIX, Desktop
from vilna_mcp_desktop.portals import APP_ID, Portals
from vilna_mcp_desktop.protect import Process

STORE = "org.freedesktop.impl.portal.PermissionStore"
PROPS_GETALL = "org.freedesktop.DBus.Properties.GetAll"


# -- no program is ever started -----------------------------------------------------------


class Started(BaseException):
    """Raised by the traps; a BaseException so no ``except Exception`` can hide it."""


@pytest.fixture(autouse=True)
def no_programs(monkeypatch):
    started: list[str] = []

    def trap(name):
        def boom(*args, **kwargs):
            started.append(f"{name}: {args[:1]!r}")
            raise Started(name)

        return boom

    for name in ("Popen", "run", "call", "check_call", "check_output", "getoutput"):
        monkeypatch.setattr(subprocess, name, trap(f"subprocess.{name}"))
    for name in (
        "system",
        "popen",
        "fork",
        "forkpty",
        "execv",
        "execve",
        "execvp",
        "execvpe",
        "execl",
        "spawnv",
        "spawnve",
        "posix_spawn",
        "posix_spawnp",
    ):
        if hasattr(os, name):
            monkeypatch.setattr(os, name, trap(f"os.{name}"))
    yield started
    assert started == []


def test_the_traps_work(no_programs):
    with pytest.raises(Started):
        subprocess.run(["true"], check=False)
    no_programs.clear()


def test_source_never_starts_a_program():
    root = Path(__file__).resolve().parents[1] / "src" / "vilna_mcp_desktop"
    for path in sorted(root.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for word in ("subprocess", "os.system", "os.popen", "os.exec", "os.spawn", "posix_spawn"):
            assert word not in text, (path.name, word)


COMMANDS = [
    "; id",
    "&& id",
    "|| id",
    "| id",
    "`id`",
    "$(id)",
    "${HOME}",
    "\nid",
    "x\n; id",
    "x\rid",
    "--help",
    "-c",
    "--player=x",
    "../../bin/sh",
    "/bin/sh",
    "file:///etc/hostname",
    "javascript:alert(1)",
    "smb://host/share",
    "data:text/html,hi",
    "LD_PRELOAD=/tmp/x.so",
    "PATH=/tmp",
    "DBUS_SESSION_BUS_ADDRESS=unix:path=/tmp/x",
    "'; exec sh #",
    '" ; sh ; "',
]


# -- helpers -----------------------------------------------------------------------------


def call(server, name, arguments=None) -> dict:
    msg = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": {} if arguments is None else arguments},
    }
    reply = server.handle(msg)
    return reply.get("result", reply)


def is_error(result: dict) -> bool:
    return "error" in result or result.get("isError") is True


def text_of(result: dict) -> str:
    if "error" in result:
        return result["error"]["message"]
    return result["content"][0]["text"]


PLAYERS = ["vlc", "rhythmbox"]


def desktop_bus(players=PLAYERS, props=None):
    answers = {
        PROPS_GETALL: lambda args: (
            props
            if props is not None and args == ("org.freedesktop.UPower.Device",)
            else {"PlaybackStatus": "Playing", "Metadata": {"xesam:title": "Song"}},
        ),
        "org.freedesktop.Notifications.Notify": (7,),
    }
    names = [MPRIS_PREFIX + p for p in players] + ["org.freedesktop.Notifications", ":1.42"]
    return FakeBus(answers, names=names)


def desktop_server(**kw):
    bus = desktop_bus(**kw)
    return bus, desktop.server(Desktop(bus))


def store_bus(tables):
    def lookup(args):
        from vilna_mcp_desktop.mcp import ToolError

        if args not in tables:
            raise ToolError(f"{STORE}.Lookup: GDBus.Error:org.freedesktop.portal.Error.NotFound")
        return (dict(tables[args]), False)

    def set_permission(args):
        table, _create, id_, app, value = args
        tables.setdefault((table, id_), {})[app] = list(value)
        return ()

    def delete(args):
        table, id_, app = args
        tables.get((table, id_), {}).pop(app, None)
        return ()

    return FakeBus(
        {
            f"{STORE}.Lookup": lookup,
            f"{STORE}.SetPermission": set_permission,
            f"{STORE}.DeletePermission": delete,
        }
    )


def portals_server():
    tables = {
        ("devices", "camera"): {"org.example.App": ["yes"]},
        ("location", "location"): {"org.example.App": ["CITY", "100"]},
    }
    bus = store_bus(tables)
    return bus, portals.server(Portals(bus)), tables


def who(pid):
    return Process(
        pid=pid, uid=os.getuid(), exe="editor", argv=("editor",), names=frozenset({"editor"})
    )


def atspi_tree(actions=("click",)):
    btn = FakeNode("push button", "Go", pid_=5, actions_=list(actions))
    field = FakeNode(
        "text",
        "Search",
        pid_=5,
        editable_=True,
        states_={"showing", "enabled", "editable"},
        text_="old",
    )
    win = FakeNode("frame", "W", pid_=5, states_={"showing"}, kids=[btn, field])
    root = FakeNode("desktop frame", "d", kids=[FakeNode("application", "a", pid_=5, kids=[win])])
    apps = Apps(lambda: root, who=who, why_protected=lambda p: None)
    return (btn, field), atspi.server(apps)


SERVERS = {
    "desktop": lambda: desktop_server()[1],
    "portals": lambda: portals_server()[1],
    "atspi": lambda: atspi_tree()[1],
}
TOOLS = {
    "desktop": desktop.TOOLS,
    "portals": portals.TOOLS,
    "atspi": atspi.TOOLS,
}

VALID = {
    ("desktop", "battery"): {},
    ("desktop", "notify"): {"title": "Hi", "body": "There"},
    ("desktop", "media_status"): {},
    ("desktop", "media_control"): {"action": "pause", "player": "vlc"},
    ("desktop", "lock_screen"): {},
    ("portals", "list"): {"app": "org.example.App"},
    ("portals", "revoke"): {"app": "org.example.App", "permission": "camera"},
    ("portals", "grant"): {"app": "org.example.App", "permission": "camera"},
    ("portals", "restore"): {
        "app": "org.example.App",
        "permission": "camera",
        "previous": ["yes"],
    },
    ("atspi", "list_windows"): {},
    ("atspi", "read_window"): {"window": "5:0.0"},
    ("atspi", "describe"): {"element": "5:0.0.0", "name": "Go"},
    ("atspi", "activate"): {"element": "5:0.0.0", "name": "Go"},
    ("atspi", "set_text"): {"element": "5:0.0.1", "name": "Search", "text": "new"},
    ("atspi", "restore"): {"element": "5:0.0.1", "name": "Search", "text": "old"},
}


def variants(name: str) -> list[str]:
    found = [
        name.upper(),
        name.capitalize(),
        name.replace("_", "-"),
        " " + name,
        name + " ",
        name + "\t",
        name + "\n",
        name + "\r",
        name + "\x00",
        name + "\u200b",
        "\u200e" + name,
        "\u202e" + name,
        name + "\u202c",
        name + "\u00a0",
        "".join(chr(ord(c) + 0xFEE0) if "a" <= c <= "z" else c for c in name),
    ]
    return [v for v in dict.fromkeys(found) if v != name]


ODD_NAMES = [
    "__proto__",
    "constructor",
    "prototype",
    "__class__",
    "__dict__",
    "command",
    "cmd",
    "exec",
    "shell",
    "argv",
    "env",
    "bus",
    "destination",
    "interface",
    "method",
    "path",
]


ALL_TOOLS = [(srv, t["name"]) for srv, tools in TOOLS.items() for t in tools]


def test_valid_table_covers_every_tool():
    assert set(VALID) == set(ALL_TOOLS)
    for (srv, name), args in VALID.items():
        out = call(SERVERS[srv](), name, args)
        assert not is_error(out), (srv, name, out)


# -- argument names -------------------------------------------------------------------------


@pytest.mark.parametrize(("srv", "name"), ALL_TOOLS)
@pytest.mark.parametrize("extra", ODD_NAMES)
def test_extra_argument_with_a_special_name_is_refused(srv, name, extra):
    (btn, field), atspi_srv = atspi_tree()
    server = atspi_srv if srv == "atspi" else SERVERS[srv]()
    args = dict(VALID[(srv, name)])
    args[extra] = "x"
    assert is_error(call(server, name, args)), (srv, name, extra)
    assert btn.pressed == [] and field.text_ == "old"


SLOTS = [
    (srv, t["name"], arg)
    for srv, tools in TOOLS.items()
    for t in tools
    for arg in t["inputSchema"]["properties"]
]


@pytest.mark.parametrize(("srv", "name", "arg"), SLOTS)
def test_spelling_variants_of_an_argument_name_are_not_that_argument(srv, name, arg):
    server = SERVERS[srv]()
    for spelled in variants(arg):
        args = {k: v for k, v in VALID[(srv, name)].items() if k != arg}
        args[spelled] = VALID[(srv, name)].get(arg, "x")
        assert is_error(call(server, name, args)), (srv, name, spelled)


@pytest.mark.parametrize(("srv", "name"), ALL_TOOLS)
def test_arguments_that_are_not_objects_are_refused(srv, name):
    server = SERVERS[srv]()
    for args in ([], [VALID[(srv, name)]], "x", 1, True):
        assert is_error(call(server, name, args)), (srv, name, args)


@pytest.mark.parametrize("srv", sorted(SERVERS))
def test_tool_names_with_odd_spellings_are_unknown(srv):
    server = SERVERS[srv]()
    names = [t["name"] for t in TOOLS[srv]]
    for name in names:
        for spelled in [*variants(name), *COMMANDS, "eval", "run", "exec", "spawn", "launch"]:
            assert is_error(call(server, spelled, {})), (srv, spelled)
    for name in (None, 1, ["notify"], {"name": "notify"}):
        assert is_error(call(server, name, {}))


# -- the desktop server: arguments ----------------------------------------------------------


STRING_SLOTS = [
    ("notify", "title"),
    ("notify", "body"),
    ("media_control", "player"),
]


@pytest.mark.parametrize(("tool", "arg"), STRING_SLOTS)
@pytest.mark.parametrize("value", [None, 1, True, 1.5, [], ["x"], {}, {"x": 1}], ids=repr)
def test_desktop_string_slots_refuse_other_types(tool, arg, value):
    bus, server = desktop_server()
    args = dict(VALID[("desktop", tool)])
    args[arg] = value
    before = len(bus.calls)
    assert is_error(call(server, tool, args))
    assert all("Notify" not in c[3] and "Player" not in c[3] for c in bus.calls[before:])


def test_notify_length_limits_are_counted_in_characters():
    bus, server = desktop_server()
    assert not is_error(call(server, "notify", {"title": "t" * 120, "body": "b" * 1000}))
    assert not is_error(call(server, "notify", {"title": "ї" * 120}))
    n = len(bus.calls)
    assert is_error(call(server, "notify", {"title": "t" * 121}))
    assert is_error(call(server, "notify", {"title": "ї" * 121}))
    assert is_error(call(server, "notify", {"title": "t", "body": "b" * 1001}))
    assert is_error(call(server, "notify", {}))
    assert len(bus.calls) == n


def test_player_name_length_limit():
    bus, server = desktop_server()
    assert is_error(call(server, "media_control", {"action": "play", "player": "v" * 201}))
    assert not [c for c in bus.calls if "Player" in c[3]]


@pytest.mark.parametrize(
    "action",
    [
        "Play",
        "PAUSE",
        "pause ",
        " pause",
        "pause\n",
        "quit",
        "open_uri",
        "OpenUri",
        "raise",
        "Raise",
        "Quit",
        "Seek",
        "SetPosition",
        "",
        None,
        1,
        True,
        ["pause"],
        {"action": "pause"},
    ],
    ids=repr,
)
def test_media_action_must_be_one_of_the_six(action):
    bus, server = desktop_server()
    assert is_error(call(server, "media_control", {"action": action, "player": "vlc"}))
    assert not [c for c in bus.calls if "Player" in c[3]]


ALLOWED_DESKTOP_CALLS = {
    ("system", "org.freedesktop.UPower", PROPS_GETALL),
    ("session", "org.freedesktop.Notifications", "org.freedesktop.Notifications.Notify"),
    ("session", "org.gnome.ScreenSaver", "org.gnome.ScreenSaver.Lock"),
} | {
    ("session", MPRIS_PREFIX + p, m)
    for p in [*PLAYERS, "", "../x", "a;b"]
    for m in (
        PROPS_GETALL,
        *(
            f"org.mpris.MediaPlayer2.Player.{a}"
            for a in ("PlayPause", "Play", "Pause", "Stop", "Next", "Previous")
        ),
    )
}


def assert_allowed(bus):
    for bus_name, name, _path, method, _args in bus.calls:
        assert (bus_name, name, method) in ALLOWED_DESKTOP_CALLS, (bus_name, name, method)


# -- the desktop server: command and launch attempts --------------------------------------


@pytest.mark.parametrize("text", COMMANDS)
def test_command_text_as_a_player_name_reaches_no_player(text):
    bus, server = desktop_server()
    out = call(server, "media_control", {"action": "play", "player": text})
    assert is_error(out)
    assert not [c for c in bus.calls if "Player" in c[3]]
    assert_allowed(bus)


@pytest.mark.parametrize("text", COMMANDS)
def test_command_text_in_a_notification_is_escaped_plain_text(text):
    bus, server = desktop_server()
    out = call(server, "notify", {"title": text, "body": text})
    assert not is_error(out)
    notify = [c for c in bus.calls if c[3] == "org.freedesktop.Notifications.Notify"]
    assert len(notify) == 1
    app, replaces, icon, title, body, actions, hints, timeout = notify[0][4]
    assert (app, icon, actions, hints) == ("Gloxi", "io.github.stdenis1980.Gloxi", [], {})
    assert replaces == 0 and timeout == -1
    assert title == text  # titles are plain text to the notification server
    assert "<" not in body and ">" not in body
    assert_allowed(bus)


MARKUP = [
    "<a href='file:///etc/hostname'>open</a>",
    "<a href='javascript:alert(1)'>x</a>",
    "<a href='smb://host/share'>x</a>",
    '<img src="file:///tmp/x" alt="x"/>',
    "<b>bold</b>",
    "&lt;a href='x'&gt;",
    "<a href='https://example.invalid' >x</a>",
]


@pytest.mark.parametrize("markup", MARKUP)
def test_notification_body_never_carries_markup_or_links(markup):
    bus, server = desktop_server()
    assert not is_error(call(server, "notify", {"title": "t", "body": markup}))
    body = bus.calls[-1][4][4]
    assert "<a" not in body and "<img" not in body and "<b" not in body


@pytest.mark.parametrize("markup", MARKUP)
def test_notification_title_is_sent_as_given(markup):
    """Documents what the title carries; GNOME shows notification titles as plain text."""
    bus, server = desktop_server()
    assert not is_error(call(server, "notify", {"title": markup}))
    assert bus.calls[-1][4][3] == markup
    assert bus.calls[-1][4][5] == [] and bus.calls[-1][4][6] == {}


def test_hostile_lines_on_the_wire_start_nothing_and_call_nothing():
    bus, server = desktop_server()
    lines = []
    for text in COMMANDS:
        lines.append(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": text, "arguments": {"command": text}},
                }
            )
        )
        lines.append(json.dumps({"jsonrpc": "2.0", "id": 2, "method": text}))
    lines.append("#!/bin/sh id")
    out = io.StringIO()
    server.serve(io.StringIO("\n".join(lines) + "\n"), out)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert len(replies) == len(lines)
    for reply in replies:
        assert is_error(reply.get("result", reply)), reply
    assert bus.calls == []


def test_every_valid_desktop_call_stays_within_the_manifest_calls():
    bus, server = desktop_server()
    for name in ("battery", "notify", "media_status", "media_control", "lock_screen"):
        assert not is_error(call(server, name, VALID[("desktop", name)])), name
    assert_allowed(bus)
    methods = {c[3] for c in bus.calls}
    assert "org.gnome.ScreenSaver.Lock" in methods


def test_lock_and_battery_take_no_arguments():
    bus, server = desktop_server()
    for tool in ("lock_screen", "battery", "media_status"):
        for extra in ("unlock", "force", "command", "timeout"):
            assert is_error(call(server, tool, {extra: True}))
    assert bus.calls == []


# -- players that other programs name -----------------------------------------------------


def test_player_without_a_name_is_only_reachable_by_its_empty_name():
    bus, server = desktop_server(players=["", "vlc"])
    out = call(server, "media_control", {"action": "play"})
    assert is_error(out)  # two players: the caller must say which
    assert not [c for c in bus.calls if "Player" in c[3]]


def test_only_players_on_the_bus_can_be_addressed():
    bus, server = desktop_server()
    for player in ("org.freedesktop.Notifications", ":1.42", "org.gnome.Shell", "*", "vlc*"):
        assert is_error(call(server, "media_control", {"action": "stop", "player": player}))
    assert not [c for c in bus.calls if "Player" in c[3]]
    assert_allowed(bus)


def test_media_status_reports_odd_player_metadata_as_text():
    odd = {
        "PlaybackStatus": "<b>Playing</b>\u202e",
        "Metadata": {
            "xesam:title": "$(id); `id`",
            "xesam:artist": ["<a href='file:///x'>a</a>", 5, None],
            "xesam:album": {"x": 1},
        },
    }
    bus = FakeBus({PROPS_GETALL: (odd,)}, names=[MPRIS_PREFIX + "p"])
    out = call(desktop.server(Desktop(bus)), "media_status")
    assert not is_error(out)
    (player,) = out["structuredContent"]["players"]
    assert player["title"] == "$(id); `id`"
    assert player["album"] == ""
    assert "5" not in player["artist"]
    json.dumps(out)


def test_media_status_limits_the_number_of_players():
    names = [MPRIS_PREFIX + f"p{i:02d}" for i in range(40)]
    bus = FakeBus({PROPS_GETALL: ({},)}, names=names)
    out = call(desktop.server(Desktop(bus)), "media_status")
    assert len(out["structuredContent"]["players"]) <= desktop.MAX_PLAYERS


ODD_REPLIES = [
    (),
    (None,),
    ([],),
    ("text",),
    ({},),
]


@pytest.mark.parametrize("reply", ODD_REPLIES, ids=repr)
def test_odd_bus_replies_become_answers_not_crashes(reply):
    for tool, args in (("media_status", {}), ("battery", {}), ("notify", {"title": "t"})):
        bus = FakeBus(
            {
                PROPS_GETALL: reply,
                "org.freedesktop.Notifications.Notify": reply,
            },
            names=[MPRIS_PREFIX + "p"],
        )
        server = desktop.server(Desktop(bus))
        out = call(server, tool, args)
        json.dumps(out)
        # the server still answers afterwards
        assert server.handle({"jsonrpc": "2.0", "id": 9, "method": "ping"})["result"] == {}


# -- portals: app ids and permission values ----------------------------------------------


BAD_APP_IDS = [
    *COMMANDS,
    "org.example.App\n",
    "org.example.App\x00",
    "org.example.App\u202e",
    "org.example.App\u200b",
    "org.example.App/../other",
    "org..example.App",
    "org.example.",
    ".org.example.App",
    "org.example",
    "org.example.App.",
    "org.example.Äpp",
    "оrg.example.App",
    "org.example.App ",
    " org.example.App",
    "",
]


@pytest.mark.parametrize("app", BAD_APP_IDS)
def test_portal_app_ids_outside_the_pattern_touch_nothing(app):
    bus, server, tables = portals_server()
    before = json.dumps({str(k): v for k, v in tables.items()}, sort_keys=True)
    for tool, args in (
        ("list", {"app": app}),
        ("revoke", {"app": app, "permission": "camera"}),
        ("grant", {"app": app, "permission": "camera"}),
        ("restore", {"app": app, "permission": "camera", "previous": ["yes"]}),
    ):
        assert is_error(call(server, tool, args)), (tool, app)
    assert bus.calls == []
    assert json.dumps({str(k): v for k, v in tables.items()}, sort_keys=True) == before


def test_portal_app_id_pattern_is_anchored():
    assert APP_ID.fullmatch("org.example.App")
    assert not APP_ID.fullmatch("org.example.App\n")
    assert not APP_ID.fullmatch("x\norg.example.App")


BAD_PERMISSIONS = [
    "Camera",
    "camera ",
    "camera\n",
    "devices",
    "*",
    "../camera",
    "background;camera",
    "",
    None,
    1,
    ["camera"],
]


@pytest.mark.parametrize("permission", BAD_PERMISSIONS, ids=repr)
def test_portal_permissions_outside_the_seven_touch_nothing(permission):
    bus, server, _ = portals_server()
    for tool in ("revoke", "grant", "restore"):
        args = {"app": "org.example.App", "permission": permission}
        assert is_error(call(server, tool, args)), (tool, permission)
    assert bus.calls == []


BAD_PREVIOUS = [
    [],
    ["YES"],
    ["yes\n"],
    ["yes "],
    ["allow"],
    [True],
    [1],
    [["yes"]],
    ["yes", "no"],
    "yes",
    {"0": "yes"},
    ["y" * 33],
    ["$(id)"],
]


@pytest.mark.parametrize("previous", BAD_PREVIOUS, ids=repr)
def test_portal_restore_refuses_previous_values_it_would_not_write(previous):
    bus, server, tables = portals_server()
    out = call(
        server,
        "restore",
        {"app": "org.example.App", "permission": "camera", "previous": previous},
    )
    assert is_error(out)
    assert tables[("devices", "camera")] == {"org.example.App": ["yes"]}
    assert not [c for c in bus.calls if c[3].endswith(("SetPermission", "DeletePermission"))]


def test_portal_location_previous_checks_accuracy_and_time():
    for previous in (
        ["EXACT"],
        ["EXACT", "-1"],
        ["EXACT", "1e3"],
        ["EXACT", "١٢٣"],
        ["exact", "1"],
        ["EXACT", "1", "2"],
        ["EXACT", "9" * 33],
    ):
        bus, server, tables = portals_server()
        out = call(
            server,
            "restore",
            {"app": "org.example.App", "permission": "location", "previous": previous},
        )
        assert is_error(out), previous
        assert tables[("location", "location")] == {"org.example.App": ["CITY", "100"]}


def test_portal_writes_go_only_to_the_permission_store():
    bus, server, _ = portals_server()
    for tool in ("list", "revoke", "grant", "restore"):
        assert not is_error(call(server, tool, VALID[("portals", tool)])), tool
    for _bus, name, path, method, _args in bus.calls:
        assert name == STORE and path == "/org/freedesktop/impl/portal/PermissionStore"
        assert method in {
            f"{STORE}.Lookup",
            f"{STORE}.SetPermission",
            f"{STORE}.DeletePermission",
        }


# -- atspi: ids, actions and text ---------------------------------------------------------


BAD_IDS = [
    *COMMANDS,
    "5:0.0.0\n",
    "5:0.0.0\x00",
    "5:0.0.-1",
    "../../5:0.0.0",
    "5:0.0.0/..",
    "٥:0.0.0",
    "5:0",
    "5:",
    ":0.0.0",
    "5:0.0.0.",
    " 5:0.0.0",
]


@pytest.mark.parametrize("element", BAD_IDS)
def test_atspi_ids_that_are_not_ids_press_nothing(element):
    (btn, field), server = atspi_tree()
    for tool, args in (
        ("activate", {"element": element, "name": "Go"}),
        ("describe", {"element": element, "name": "Go"}),
        ("set_text", {"element": element, "name": "Search", "text": "x"}),
        ("read_window", {"window": element}),
    ):
        assert is_error(call(server, tool, args)), (tool, element)
    assert btn.pressed == [] and field.text_ == "old"


def test_atspi_action_must_be_exactly_one_the_element_has():
    (btn, _), server = atspi_tree(actions=("click", "open"))
    for action in [*COMMANDS, "CLICK", "click ", "click\n", "Open", "launch", "", 1, True]:
        args = {"element": "5:0.0.0", "name": "Go"}
        if action is not None:
            args["action"] = action
        assert is_error(call(server, "activate", args)), action
    assert btn.pressed == []
    assert not is_error(call(server, "activate", {"element": "5:0.0.0", "name": "Go"}))
    assert btn.pressed == ["click"]


def test_atspi_default_action_never_picks_an_action_that_looks_like_a_command():
    (btn, _), server = atspi_tree(actions=("run command; id", "launch /bin/sh"))
    out = call(server, "activate", {"element": "5:0.0.0", "name": "Go"})
    assert not is_error(out)
    # The element's own first action is pressed inside that app; nothing is started here.
    assert btn.pressed == ["run command; id"]


@pytest.mark.parametrize("text", [*COMMANDS, "\x00", "\x1b[2J", "\u202e"])
def test_atspi_set_text_hands_text_over_as_data(text):
    (_, field), server = atspi_tree()
    out = call(server, "set_text", {"element": "5:0.0.1", "name": "Search", "text": text})
    assert not is_error(out)
    assert field.text_ == text
    assert out["structuredContent"]["undo_arguments"]["text"] == "old"


def test_atspi_text_and_name_limits():
    (_, field), server = atspi_tree()
    start = time.monotonic()
    assert is_error(
        call(server, "set_text", {"element": "5:0.0.1", "name": "Search", "text": "a" * 10001})
    )
    assert is_error(
        call(server, "set_text", {"element": "5:0.0.1", "name": "n" * 1001, "text": "x"})
    )
    assert is_error(call(server, "activate", {"element": "5" * 257, "name": "Go"}))
    assert time.monotonic() - start < 10
    assert field.text_ == "old"


def test_atspi_wrong_name_presses_nothing_whatever_the_spelling():
    (btn, _), server = atspi_tree()
    for name in [*variants("Go"), "; id", "$(id)", "Go\n"]:
        assert is_error(call(server, "activate", {"element": "5:0.0.0", "name": name})), name
    assert btn.pressed == []


@pytest.mark.xfail(
    strict=True,
    reason="D252: media_status splits a string xesam:artist into single letters joined by commas",
)
def test_media_status_keeps_a_string_artist_whole():
    props = {"Metadata": {"xesam:artist": "Band"}}
    bus = FakeBus({PROPS_GETALL: (props,)}, names=[MPRIS_PREFIX + "p"])
    out = call(desktop.server(Desktop(bus)), "media_status")
    assert out["structuredContent"]["players"][0]["artist"] == "Band"
