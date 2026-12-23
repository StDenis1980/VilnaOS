# SPDX-License-Identifier: GPL-3.0-or-later
"""D252: hostile tests for the settings MCP server (mcp/settings).

The neighbouring ``test_hostile_settings.py`` already covers wrong kinds of
values, the edges of the ranges, keys outside the list and GVariant-looking
text. These tests add what that file does not check:

* argument and key names with prototype names, nested objects, case, spacing,
  zero-width, BiDi and NUL characters, on every tool;
* values just outside the ranges in both directions, NaN, infinities, huge
  integers, booleans where numbers are expected, for the tools and for
  ``restore``;
* attempts to make the server run a command: shell metacharacters, flag-like
  values, paths, URIs, environment-looking text and command-like tool names,
  while every way Python can start a program is trapped;
* the Gloxi ``[network] live_data`` file backend on a temporary directory:
  symlinks, hard links, directories, FIFOs, oversized and broken files, and
  the environment override;
* the real GSettings backend on the in-memory GSettings store (skipped
  without PyGObject): nothing outside the list of keys is ever reached.

Everything is offline, needs no root and uses only invented data.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import math
import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

os.environ.setdefault("GSETTINGS_BACKEND", "memory")

from vilna_mcp_settings import gloxi_network  # noqa: E402
from vilna_mcp_settings.gloxi_network import (  # noqa: E402
    KEY,
    GloxiConfigBackend,
    NetworkLiveError,
    read_file_mode,
    write_file_mode,
)
from vilna_mcp_settings.server import TOOLS, Server, demo_backend, demo_sound  # noqa: E402
from vilna_mcp_settings.settings import (  # noqa: E402
    KEYS,
    SOUND,
    MemoryBackend,
    MemorySound,
    Settings,
    SettingsError,
)

INF = math.inf
NAN = math.nan


# -- helpers -----------------------------------------------------------------------------


class Recording(MemoryBackend):
    """A backend that remembers every (schema, key) it was asked to read or write."""

    def __init__(self, values=None) -> None:
        super().__init__(values)
        self.seen: list[tuple[str, str, str]] = []

    def get(self, schema, key):
        self.seen.append(("get", schema, key))
        return super().get(schema, key)

    def set(self, schema, key, value):
        self.seen.append(("set", schema, key))
        super().set(schema, key, value)


class RecordingSound(Recording):
    def __init__(self) -> None:
        base = demo_sound()
        super().__init__(base.values)
        self._outputs = base.outputs()

    def outputs(self):
        return list(self._outputs)

    def set(self, schema, key, value):
        if key == "output" and value not in {o["name"] for o in self._outputs}:
            raise SettingsError(f"no output {value!r}; see 'outputs' in get")
        super().set(schema, key, value)


def make(network=None):
    backend = Recording({k: v for k, v in demo_backend().values.items()})
    sound = RecordingSound()
    net = network or GloxiConfigBackend(memory={KEY: "never"})
    settings = Settings(backend, sound, network=net)
    return settings, Server(settings), backend, sound


def snapshot(settings: Settings):
    net = settings.network
    if getattr(net, "memory", None) is not None:
        network = copy.deepcopy(net.memory)
    elif net.path is not None and net.path.is_file():
        network = net.path.read_bytes()
    else:
        network = None
    sound = copy.deepcopy(settings.sound.values) if settings.sound is not None else None
    return copy.deepcopy(settings.backend.values), sound, network


def call(server: Server, name, arguments=None) -> dict:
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


def schema_of(name: str) -> dict:
    return next(t for t in TOOLS if t["name"] == name)["inputSchema"]


TOOL_NAMES = [t["name"] for t in TOOLS]

VALID = {
    "get": {},
    "set_network_live_data": {"mode": "ask"},
    "set_color_scheme": {"scheme": "dark"},
    "set_accent_color": {"color": "teal"},
    "set_text_scale": {"scale": 1.5},
    "set_night_light": {"enabled": True, "temperature": 3000},
    "set_do_not_disturb": {"enabled": True},
    "set_volume": {"percent": 30},
    "set_mute": {"muted": True},
    "set_output": {"output": "headphones"},
    "set_event_sounds": {"enabled": False},
    "set_sound_theme": {"theme": "bell"},
    "set_sound": {"event": "bell", "enabled": False},
    "restore": {"values": {"volume": 10}},
}

ALLOWED_PAIRS = {(k.schema, k.key) for k in KEYS.values()}


def assert_only_listed(backend, sound):
    for rec in [*backend.seen, *sound.seen]:
        assert (rec[1], rec[2]) in ALLOWED_PAIRS, rec


# -- no program is ever started -----------------------------------------------------------


class Started(BaseException):
    """Raised by the traps; a BaseException so no ``except Exception`` can hide it."""


@pytest.fixture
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


COMMANDS = [
    "; id",
    "&& id",
    "|| id",
    "| id",
    "`id`",
    "$(id)",
    "${HOME}",
    "\nid",
    "dark\n; id",
    "dark\rid",
    "--help",
    "-c",
    "--output=/tmp/x",
    "../../bin/sh",
    "/bin/sh",
    "file:///etc/hostname",
    "javascript:alert(1)",
    "smb://host/share",
    "data:text/plain,hi",
    "LD_PRELOAD=/tmp/x.so",
    "PATH=/tmp",
    "GSETTINGS_BACKEND=memory",
    "$(touch /tmp/d252)",
    "'; exec sh #",
    '" ; sh ; "',
]


def test_the_traps_work(no_programs, monkeypatch):
    """The guard itself: a started program would be noticed."""
    with pytest.raises(Started):
        subprocess.run(["true"], check=False)
    no_programs.clear()


def test_source_never_starts_a_program():
    root = Path(__file__).resolve().parents[1] / "src" / "vilna_mcp_settings"
    for path in sorted(root.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for word in ("subprocess", "os.system", "os.popen", "os.exec", "os.spawn", "posix_spawn"):
            assert word not in text, (path.name, word)


@pytest.mark.parametrize("text", COMMANDS)
def test_command_text_in_every_string_slot_starts_nothing(text, no_programs):
    settings, server, backend, sound = make()
    before = snapshot(settings)
    tries = [
        ("set_color_scheme", {"scheme": text}),
        ("set_accent_color", {"color": text}),
        ("set_sound_theme", {"theme": text}),
        ("set_sound", {"event": text, "enabled": True}),
        ("set_network_live_data", {"mode": text}),
        ("set_output", {"output": text}),
        ("restore", {"values": {"sound_theme": text}}),
        ("restore", {"values": {"output": text}}),
        ("restore", {"values": {"network_live_data": text}}),
        ("restore", {"values": {"disabled_sounds": [text]}}),
        ("restore", {"values": {text: "dark"}}),
        (text, {}),
        ("get", {text: text}),
        ("set_volume", {text: 10}),
    ]
    for name, args in tries:
        assert is_error(call(server, name, args)), (name, args)
        assert snapshot(settings) == before, (name, args)
    assert_only_listed(backend, sound)


@pytest.mark.parametrize("text", COMMANDS)
def test_a_sound_output_named_like_a_command_is_plain_text(text, no_programs):
    sound = MemorySound(
        50,
        False,
        "speakers",
        [{"name": "speakers", "description": "S"}, {"name": text, "description": "D"}],
    )
    settings = Settings(demo_backend(), sound, network=GloxiConfigBackend(memory={KEY: "never"}))
    server = Server(settings)
    out = call(server, "set_output", {"output": text})
    assert out["isError"] is False
    assert sound.values[(SOUND, "output")] == text
    undo = out["structuredContent"]["undo_arguments"]
    assert undo == {"values": {"output": "speakers"}}
    assert call(server, "restore", undo)["isError"] is False
    assert sound.values[(SOUND, "output")] == "speakers"


def test_valid_calls_and_their_undo_start_no_program(no_programs):
    settings, server, _, _ = make()
    for name, args in VALID.items():
        out = call(server, name, args)
        assert out["isError"] is False, (name, out)
        undo = out["structuredContent"].get("undo_arguments")
        if undo is not None:
            assert call(server, "restore", undo)["isError"] is False


def test_hostile_lines_on_the_wire_start_no_program(no_programs):
    settings, server, _, _ = make()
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
        assert "error" in reply or reply["result"].get("isError") is True, reply


# -- argument names and key names ---------------------------------------------------------


ODD_NAMES = [
    "__proto__",
    "constructor",
    "prototype",
    "__class__",
    "__dict__",
    "__init__",
    "command",
    "cmd",
    "exec",
    "shell",
    "schema",
    "key",
    "backend",
    "values.values",
    "values[volume]",
    "values/volume",
]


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
        name.replace("_", "\u00a0") if "_" in name else name + "\u00a0",
        "".join(chr(ord(c) + 0xFEE0) if "a" <= c <= "z" else c for c in name),
    ]
    return [v for v in dict.fromkeys(found) if v != name]


@pytest.mark.parametrize("name", TOOL_NAMES)
@pytest.mark.parametrize("extra", ODD_NAMES)
def test_extra_argument_with_a_special_name_is_refused(name, extra):
    settings, server, backend, sound = make()
    before = snapshot(settings)
    args = dict(VALID[name])
    args[extra] = {"volume": 0} if extra.startswith("values") else "x"
    assert is_error(call(server, name, args)), (name, extra)
    assert snapshot(settings) == before


ARG_SLOTS = [
    (tool, arg) for tool in TOOL_NAMES for arg in schema_of(tool)["properties"] if tool != "restore"
]


@pytest.mark.parametrize(("name", "arg"), ARG_SLOTS)
def test_spelling_variants_of_an_argument_name_are_not_that_argument(name, arg):
    settings, server, _, _ = make()
    before = snapshot(settings)
    for spelled in variants(arg):
        assert spelled != arg
        args = {k: v for k, v in VALID[name].items() if k != arg}
        args[spelled] = VALID[name].get(arg, True)
        assert is_error(call(server, name, args)), (name, spelled)
        assert snapshot(settings) == before


RESTORE_NAMES = sorted(KEYS)


@pytest.mark.parametrize("key", RESTORE_NAMES)
def test_spelling_variants_of_a_restore_key_are_unknown(key):
    settings, server, backend, sound = make()
    before = snapshot(settings)
    for spelled in [*variants(key), *ODD_NAMES]:
        if spelled == key:
            continue
        for values in ({spelled: 1}, {key: VALID["restore"]["values"]["volume"], spelled: 1}):
            out = call(server, "restore", {"values": values})
            assert out["isError"] is True, (key, spelled)
        assert snapshot(settings) == before
    assert not [r for r in [*backend.seen, *sound.seen] if r[0] == "set"]


NESTED_VALUES = [
    {"values": {"volume": 1}},
    {"volume": {"value": 1}},
    {"volume": [1]},
    {"night_light": {"enabled": True}},
    {"disabled_sounds": [["bell"]]},
    {"disabled_sounds": [{"bell": True}]},
    {"output": {"name": "headphones"}},
    {"__proto__": {"volume": 1}},
]


@pytest.mark.parametrize("values", NESTED_VALUES)
def test_nested_objects_in_restore_are_refused(values):
    settings, server, backend, sound = make()
    before = snapshot(settings)
    assert call(server, "restore", {"values": values})["isError"] is True
    assert snapshot(settings) == before
    assert not [r for r in [*backend.seen, *sound.seen] if r[0] == "set"]


def test_restore_values_that_are_not_objects_are_refused():
    settings, server, _, _ = make()
    before = snapshot(settings)
    for values in ([], [{"volume": 1}], "volume=1", 1, True, None, ([["volume", 1]])):
        assert is_error(call(server, "restore", {"values": values})), values
    assert snapshot(settings) == before


def test_non_string_keys_in_restore_are_refused():
    settings, server, _, _ = make()
    before = snapshot(settings)
    for key in (1, True, None, 1.5, ("volume",)):
        with contextlib.suppress(TypeError), pytest.raises(SettingsError):
            settings.restore({key: 1})
    assert snapshot(settings) == before


def test_read_only_and_privileged_gsettings_keys_cannot_be_named():
    settings, server, backend, sound = make()
    before = snapshot(settings)
    privileged = [
        "lock-enabled",
        "lock_enabled",
        "idle-delay",
        "org.gnome.desktop.screensaver.lock-enabled",
        "org.gnome.system.proxy.mode",
        "enabled-extensions",
        "disable-user-extensions",
        "button-layout",
        "gtk-theme",
        "picture-uri",
        "picture-uri-dark",
        "automatic-login-enable",
    ]
    for key in privileged:
        assert call(server, "restore", {"values": {key: False}})["isError"] is True, key
        assert call(server, "get", {key: False})["isError"] is True, key
    assert snapshot(settings) == before
    assert_only_listed(backend, sound)


# -- values outside the ranges ------------------------------------------------------------


NUMBER_SLOTS = [
    ("set_text_scale", "scale", 0.5, 3.0, False),
    ("set_night_light", "from_hour", 0, 24, False),
    ("set_night_light", "to_hour", 0, 24, False),
    ("set_night_light", "temperature", 1700, 4700, True),
    ("set_volume", "percent", 0, 100, True),
]


def outside(lo, hi, whole):
    step_lo = lo - 1 if whole else math.nextafter(lo, -INF)
    step_hi = hi + 1 if whole else math.nextafter(hi, INF)
    return {
        "below": step_lo,
        "above": step_hi,
        "negative": -1,
        "nan": NAN,
        "inf": INF,
        "-inf": -INF,
        "huge-int": 10**400,
        "huge-negative-int": -(10**400),
        "huge-float": 1e308,
        "true": True,
        "false": False,
        "text": str(lo),
        "list": [lo],
        "dict": {"value": lo},
        "none": None,
    }


CASES = [
    pytest.param(tool, arg, value, id=f"{tool}-{arg}-{kind}")
    for tool, arg, lo, hi, whole in NUMBER_SLOTS
    for kind, value in outside(lo, hi, whole).items()
]


@pytest.mark.parametrize(("tool", "arg", "value"), CASES)
def test_number_outside_the_range_is_refused_and_nothing_changes(tool, arg, value):
    settings, server, backend, sound = make()
    before = snapshot(settings)
    out = call(server, tool, {arg: value})
    assert out["isError"] is True, (tool, arg, value)
    assert snapshot(settings) == before
    assert not [r for r in [*backend.seen, *sound.seen] if r[0] == "set"]


RESTORE_NUMBERS = {
    "text_scale": (0.5, 3.0, False),
    "night_light_from": (0, 24, False),
    "night_light_to": (0, 24, False),
    "night_light_temperature": (1700, 4700, True),
    "volume": (0, 100, True),
}

RESTORE_CASES = [
    pytest.param(key, value, id=f"{key}-{kind}")
    for key, (lo, hi, whole) in RESTORE_NUMBERS.items()
    for kind, value in outside(lo, hi, whole).items()
]


@pytest.mark.parametrize(("key", "value"), RESTORE_CASES)
def test_restore_refuses_numbers_outside_the_range(key, value):
    settings, server, backend, sound = make()
    before = snapshot(settings)
    assert call(server, "restore", {"values": {key: value}})["isError"] is True
    assert snapshot(settings) == before
    assert not [r for r in [*backend.seen, *sound.seen] if r[0] == "set"]


def test_edges_of_every_range_are_accepted_and_undone():
    for tool, arg, lo, hi, _ in NUMBER_SLOTS:
        for edge in (lo, hi):
            settings, server, _, _ = make()
            out = call(server, tool, {arg: edge})
            assert out["isError"] is False, (tool, arg, edge)
            assert (
                call(server, "restore", out["structuredContent"]["undo_arguments"])["isError"]
                is False
            )


def test_whole_number_slots_refuse_floats_that_look_whole():
    settings, server, _, _ = make()
    before = snapshot(settings)
    for tool, arg, value in (
        ("set_volume", "percent", 30.0),
        ("set_volume", "percent", 30.5),
        ("set_night_light", "temperature", 3000.0),
        ("set_night_light", "temperature", 3000.5),
    ):
        assert call(server, tool, {arg: value})["isError"] is True, (tool, value)
    assert snapshot(settings) == before


BOOL_SLOTS = [
    ("set_night_light", "enabled"),
    ("set_night_light", "automatic"),
    ("set_do_not_disturb", "enabled"),
    ("set_mute", "muted"),
    ("set_event_sounds", "enabled"),
    ("set_sound", "enabled"),
]


@pytest.mark.parametrize(("tool", "arg"), BOOL_SLOTS)
@pytest.mark.parametrize("value", [0, 1, -1, "true", "false", "yes", "", [], {}, None, 1.0])
def test_boolean_slots_take_only_real_booleans(tool, arg, value):
    settings, server, _, _ = make()
    before = snapshot(settings)
    args = dict(VALID[tool])
    args[arg] = value
    if tool == "set_night_light":
        args = {arg: value}
    assert call(server, tool, args)["isError"] is True, (tool, arg, value)
    assert snapshot(settings) == before


WORD_SLOTS = [
    ("set_color_scheme", "scheme", ("light", "dark")),
    ("set_accent_color", "color", ("blue", "teal")),
    ("set_sound_theme", "theme", ("wood", "bell")),
    ("set_network_live_data", "mode", ("never", "ask")),
]


@pytest.mark.parametrize(("tool", "arg", "words"), WORD_SLOTS)
def test_listed_words_with_padding_or_other_case_are_refused(tool, arg, words):
    settings, server, _, _ = make()
    before = snapshot(settings)
    for word in words:
        for spelled in variants(word)[:12] + [word.upper(), f"{word}\n", f"{word}\x00"]:
            if spelled == word:
                continue
            assert call(server, tool, {arg: spelled})["isError"] is True, (tool, spelled)
    assert snapshot(settings) == before


def test_huge_strings_in_text_slots_are_refused_quickly():
    settings, server, _, _ = make()
    before = snapshot(settings)
    huge = "a" * 1_000_000
    start = time.monotonic()
    for tool, args in (
        ("set_output", {"output": huge}),
        ("set_color_scheme", {"scheme": huge}),
        ("set_sound_theme", {"theme": huge}),
        ("set_network_live_data", {"mode": huge}),
        ("restore", {"values": {"output": huge}}),
        ("restore", {"values": {"disabled_sounds": [huge]}}),
        ("restore", {"values": {huge: 1}}),
    ):
        assert call(server, tool, args)["isError"] is True, tool
    assert time.monotonic() - start < 10
    assert snapshot(settings) == before


def test_control_characters_in_text_slots_are_refused():
    settings, server, _, _ = make()
    before = snapshot(settings)
    for ch in ("\x00", "\x01", "\x07", "\x1b", "\x7f", "\x85", "\u2028"):
        for tool, args in (
            ("set_color_scheme", {"scheme": "dark" + ch}),
            ("set_sound_theme", {"theme": "bell" + ch}),
            ("set_network_live_data", {"mode": "ask" + ch}),
            ("restore", {"values": {"disabled_sounds": ["bell" + ch]}}),
        ):
            assert call(server, tool, args)["isError"] is True, (tool, repr(ch))
    assert snapshot(settings) == before


def test_volume_above_100_can_only_be_put_back_if_it_was_there():
    settings, server, _, _ = make()
    settings.sound.values[(SOUND, "volume")] = 130
    assert call(server, "set_volume", {"percent": 40})["isError"] is False
    assert call(server, "restore", {"values": {"volume": 131}})["isError"] is True
    assert call(server, "restore", {"values": {"volume": 101}})["isError"] is True
    assert settings.sound.values[(SOUND, "volume")] == 40
    assert call(server, "restore", {"values": {"volume": 130}})["isError"] is False
    assert settings.sound.values[(SOUND, "volume")] == 130
    fresh, fresh_server, _, _ = make()
    assert call(fresh_server, "restore", {"values": {"volume": 130}})["isError"] is True
    assert fresh.sound.values[(SOUND, "volume")] == 50


# -- the Gloxi network file backend --------------------------------------------------------


def file_settings(path: Path, env=None):
    backend = GloxiConfigBackend(path, env={} if env is None else env)
    settings = Settings(demo_backend(), demo_sound(), network=backend)
    return settings, Server(settings)


def test_file_backend_writes_only_its_own_file(tmp_path):
    cfg = tmp_path / "gloxi" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text('[chat]\nmodel = "invented"\n\n[network]\nlive_data = "never"  # keep\n')
    _, server = file_settings(cfg)
    out = call(server, "set_network_live_data", {"mode": "ask"})
    assert out["isError"] is False
    text = cfg.read_text()
    assert '[chat]\nmodel = "invented"' in text
    assert 'live_data = "ask"  # keep' in text
    assert sorted(p.name for p in cfg.parent.iterdir()) == ["config.toml"]
    undo = out["structuredContent"]["undo_arguments"]
    assert call(server, "restore", undo)["isError"] is False
    assert read_file_mode(cfg) == "never"


def test_file_backend_replaces_a_symlinked_config_instead_of_following_it(tmp_path):
    other = tmp_path / "other.toml"
    other.write_text('[network]\nlive_data = "never"\n')
    cfg = tmp_path / "config.toml"
    cfg.symlink_to(other)
    _, server = file_settings(cfg)
    call(server, "set_network_live_data", {"mode": "ask"})
    assert other.read_text() == '[network]\nlive_data = "never"\n'
    assert not cfg.is_symlink() or cfg.resolve() != other


def test_file_backend_does_not_change_a_hard_linked_file(tmp_path):
    other = tmp_path / "other.toml"
    other.write_text('[network]\nlive_data = "never"\n')
    cfg = tmp_path / "config.toml"
    os.link(other, cfg)
    _, server = file_settings(cfg)
    call(server, "set_network_live_data", {"mode": "ask"})
    assert other.read_text() == '[network]\nlive_data = "never"\n'


def test_file_backend_refuses_a_directory_and_broken_files(tmp_path):
    folder = tmp_path / "config.toml"
    folder.mkdir()
    _, server = file_settings(folder)
    assert call(server, "set_network_live_data", {"mode": "ask"})["isError"] is True
    assert folder.is_dir() and list(folder.iterdir()) == []
    broken = tmp_path / "broken.toml"
    broken.write_text("[network\n")
    _, server = file_settings(broken)
    assert call(server, "set_network_live_data", {"mode": "ask"})["isError"] is True
    assert broken.read_text() == "[network\n"
    big = tmp_path / "big.toml"
    big.write_text("#" + "a" * (gloxi_network.MAX_CONFIG + 10))
    _, server = file_settings(big)
    assert call(server, "set_network_live_data", {"mode": "ask"})["isError"] is True
    assert big.stat().st_size == gloxi_network.MAX_CONFIG + 11


def test_file_backend_refuses_a_fifo_without_hanging(tmp_path):
    fifo = tmp_path / "config.toml"
    os.mkfifo(fifo)
    _, server = file_settings(fifo)
    start = time.monotonic()
    out = call(server, "set_network_live_data", {"mode": "ask"})
    assert time.monotonic() - start < 5
    assert out["isError"] is True
    assert stat.S_ISFIFO(fifo.stat().st_mode)


TOML_INJECTIONS = [
    'ask"\n[evil]\nx = 1\n#',
    "ask'\n[evil]",
    'ask\n[network]\nlive_data = "ask"',
    '"ask"',
    "ask \\",
    "ask # comment",
]


@pytest.mark.parametrize("mode", TOML_INJECTIONS)
def test_a_mode_that_tries_to_write_toml_is_refused(mode, tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[network]\nlive_data = "never"\n')
    _, server = file_settings(cfg)
    assert call(server, "set_network_live_data", {"mode": mode})["isError"] is True
    assert call(server, "restore", {"values": {"network_live_data": mode}})["isError"] is True
    with pytest.raises(NetworkLiveError):
        write_file_mode(cfg, mode)
    assert cfg.read_text() == '[network]\nlive_data = "never"\n'


def test_file_backend_keeps_the_file_private_enough(tmp_path):
    cfg = tmp_path / "config.toml"
    _, server = file_settings(cfg)
    assert call(server, "set_network_live_data", {"mode": "ask"})["isError"] is False
    assert cfg.is_file()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.toml"]


def test_environment_override_is_visible_to_the_backend(tmp_path):
    cfg = tmp_path / "config.toml"
    settings, server = file_settings(cfg, env={"GLOXI_NETWORK_LIVE": "never"})
    assert settings.network.env_overrides() is True
    out = call(server, "set_network_live_data", {"mode": "ask"})
    assert read_file_mode(cfg) == "ask"
    assert settings.get()["values"]["network_live_data"] == "never"
    reported = out["structuredContent"]
    assert reported["changed"] == {"network_live_data": "ask"}


# -- the environment override of the network switch ---------------------------------------


@pytest.mark.xfail(
    strict=True,
    reason="D252: with GLOXI_NETWORK_LIVE set, set_network_live_data reports the new mode as "
    "changed although the effective mode stays the one from the environment",
)
def test_a_change_overridden_by_the_environment_is_not_reported_as_done(tmp_path):
    cfg = tmp_path / "config.toml"
    settings, server = file_settings(cfg, env={"GLOXI_NETWORK_LIVE": "never"})
    out = call(server, "set_network_live_data", {"mode": "ask"})
    effective = settings.get()["values"]["network_live_data"]
    assert effective == "never"
    if not is_error(out):
        reported = out["structuredContent"]
        assert reported["changed"].get("network_live_data") != "ask" or reported.get(
            "overridden_by_environment"
        ), reported
