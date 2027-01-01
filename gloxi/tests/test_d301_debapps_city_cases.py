#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""D301: an empty data.tar in debapps, and Polish "jutro"/"dzisiaj" in the weather follow-up.

Two known defects of origin/main:

- debapps (vilna_deb.debfile): a data member of size 0 ("data.tar", "data.tar.gz",
  "data.tar.xz", "data.tar.bz2", "data.tar.zst") skips the data check and the package
  is accepted, while dpkg-deb refuses it ("This does not look like a tar archive").
  A valid archive with no files (two zero blocks, 1024 bytes) is a real, if unusual,
  package and stays accepted.
- the weather recipe in gloxi.secretary (the follow-up rules next to gloxi.city_cases):
  Polish "a" is both "and" and, in the preposition list, "in". So "a jutro?" and
  "a dzisiaj?" after a weather answer look like "and in <place>", the previous town is
  lost and the person is asked to name a place; when the model repeats "jutro", the
  place sent to the weather tool is "jutro". A first question such as "pogoda jutro"
  whose model answer repeats the day word sends that day word as the place too.

Everything runs offline: packages are built in a temporary folder, the weather
program is a fake and the model gives canned JSON. Every name is invented.
The tests that need the proposed change carry pytest.mark.xfail(strict=True); the
proposed change removes those marks.

Run: cd gloxi && PYTHONPATH=src pytest -q tests/test_d301_debapps_city_cases.py
"""

from __future__ import annotations

import bz2
import gzip
import io
import json
import lzma
import sys
import tarfile
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "debapps" / "src"))

# The RPM builds Gloxi without the debapps package next to it.
debfile = pytest.importorskip("vilna_deb.debfile")
_service = pytest.importorskip("vilna_deb.service")
DebApps, OpError = _service.DebApps, _service.OpError


from gloxi import city_cases  # noqa: E402
from gloxi.secretary import Secretary, State, detect  # noqa: E402
from gloxi.tools import (  # noqa: E402
    CALENDAR_TOOL,
    MAIL_TOOL,
    REMINDERS_TOOL,
    WEATHER_TOOL,
    ToolOutcome,
)

# --- debapps: building packages ---------------------------------------------------------

CONTROL = (
    "Package: example\n"
    "Version: 1.2-3\n"
    "Architecture: amd64\n"
    "Maintainer: Example Maker <maker@example.org>\n"
    "Description: An example program\n"
    " It does example things.\n"
)


def tar_of(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def ar(members: list[tuple[str, bytes]]) -> bytes:
    out = bytearray(b"!<arch>\n")
    for name, data in members:
        header = f"{name:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}".encode() + b"`\n"
        assert len(header) == 60
        out += header + data
        if len(data) % 2:
            out += b"\n"
    return bytes(out)


def deb_with_data(name: str, payload: bytes) -> bytes:
    control = lzma.compress(tar_of({"./control": CONTROL.encode()}))
    return ar([("debian-binary", b"2.0\n"), ("control.tar.xz", control), (name, payload)])


def write(tmp_path: Path, blob: bytes) -> Path:
    path = tmp_path / "example.deb"
    path.write_bytes(blob)
    return path


EMPTY_TAR = tar_of({})


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, argv: list[str], on_line: Any = None) -> Any:
        self.calls.append(list(argv))
        raise AssertionError("nothing may run while a package is only read")

    def stop(self) -> None:
        pass


class FakeContainer:
    name = "vilna-debian"

    def __init__(self) -> None:
        self.runner = FakeRunner()
        self.made = False
        self.created = 0


def prepare_refused(tmp_path: Path, path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    box = FakeContainer()
    service = DebApps(
        runner=box.runner,
        container=box,
        env={"HOME": str(home), "PATH": "/nonexistent"},
        machine="x86_64",
        flatpak_roots=[tmp_path / "no-flatpak"],
    )
    with pytest.raises(OpError):
        service.prepare(str(path))
    assert not box.made and box.created == 0 and box.runner.calls == []


# --- debapps: an empty data member is refused -------------------------------------------


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("data.tar", b""),
        ("data.tar.gz", b""),
        ("data.tar.xz", b""),
        ("data.tar.bz2", b""),
        ("data.tar.zst", b""),
    ],
)
def test_an_empty_data_member_is_refused(tmp_path: Path, name: str, payload: bytes) -> None:
    with pytest.raises(debfile.DebError):
        debfile.read(write(tmp_path, deb_with_data(name, payload)))


@pytest.mark.parametrize(
    "name",
    [
        "data.tar",
        "data.tar.gz",
        "data.tar.xz",
    ],
)
def test_preparing_a_package_with_an_empty_data_member_is_refused(
    tmp_path: Path, name: str
) -> None:
    prepare_refused(tmp_path, write(tmp_path, deb_with_data(name, b"")))


def test_an_empty_data_member_is_refused_as_a_damaged_package(tmp_path: Path) -> None:
    # Same sentence as for other data that is not a tar archive.
    path = write(tmp_path, deb_with_data("data.tar", b"not a tar archive at all" * 4))
    with pytest.raises(debfile.DebError) as garbage:
        debfile.read(path)
    empty = write(tmp_path, deb_with_data("data.tar", b""))
    try:
        debfile.read(empty)
    except debfile.DebError as caught:
        assert caught.msgid == garbage.value.msgid
    else:
        pytest.fail("an empty data.tar was accepted")


# --- debapps: real packages stay accepted ------------------------------------------------


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("data.tar", EMPTY_TAR),
        ("data.tar.gz", gzip.compress(EMPTY_TAR, mtime=0)),
        ("data.tar.xz", lzma.compress(EMPTY_TAR)),
        ("data.tar.bz2", bz2.compress(EMPTY_TAR)),
        ("data.tar", b"\0" * 512),
        ("data.tar", tar_of({"./opt/example/bin/example": b"#!/bin/sh\n"})),
        ("data.tar.gz", gzip.compress(tar_of({"./usr/share/example/a": b"a" * 3000}), mtime=0)),
        ("data.tar.xz", lzma.compress(tar_of({"./usr/share/example/b": b"b"}))),
    ],
)
def test_a_real_data_archive_is_still_accepted(tmp_path: Path, name: str, payload: bytes) -> None:
    assert debfile.read(write(tmp_path, deb_with_data(name, payload))).name == "example"


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("data.tar", b"not a tar archive at all" * 4),
        ("data.tar", b"abc"),
        ("data.tar.gz", b"not gzip"),
        ("data.tar.xz", b"not xz"),
        ("data.tar", tar_of({"../etc/example": b"x"})),
        ("data.tar.xz", lzma.compress(tar_of({"./home/example/x": b"x"}))),
    ],
)
def test_a_damaged_or_escaping_data_archive_is_still_refused(
    tmp_path: Path, name: str, payload: bytes
) -> None:
    with pytest.raises(debfile.DebError):
        debfile.read(write(tmp_path, deb_with_data(name, payload)))


# --- weather: fake programs --------------------------------------------------------------

TODAY = date(2026, 12, 16)  # a Wednesday
NOW = datetime(2026, 12, 16, 15, 30)

PROGRAMS = {
    (CALENDAR_TOOL, "list_events"): "calendar_list_events",
    (REMINDERS_TOOL, "set"): "reminders_set",
    (MAIL_TOOL, "list_messages"): "mail_list_messages",
    (WEATHER_TOOL, "weather_now"): "weather_weather_now",
    (WEATHER_TOOL, "weather_forecast"): "weather_weather_forecast",
}
DAY = {
    "date": "2026-12-17",
    "temperature_min_c": 8,
    "temperature_max_c": 15.5,
    "wind_kmh": 12,
    "precipitation_mm": 1.2,
    "weather_code": 2,
}
FORECAST: dict[str, Any] = {
    "available": True,
    "current": {
        "temperature_c": 1.0,
        "feels_like_c": 0.0,
        "weather_code": 2,
        "wind_kmh": 5,
        "precipitation_mm": 0,
        "is_day": 1,
    },
    "days": [{**DAY, "date": "2026-12-" + str(d)} for d in range(16, 32)]
    + [{**DAY, "date": "2027-01-" + format(d, "02")} for d in range(1, 3)],
}


class Tools:
    """Fake programs: records calls, answers with one canned forecast."""

    roots = ("/home/example/Documents",)

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def function_for(self, tool: str, operation: str) -> str | None:
        return PROGRAMS.get((tool, operation))

    def offered(self) -> tuple[str, ...]:
        return ("list", "search", "read")

    def call(self, name: str, raw: str, *, user_turn: int) -> ToolOutcome:
        args = json.loads(raw)
        args.pop("reason", None)
        self.calls.append((name, args))
        return ToolOutcome(
            operation="x",
            path=None,
            status="done",
            code="",
            message="",
            for_model=json.dumps(FORECAST),
            label="x",
            result=FORECAST,
        )


class Model:
    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer = answer
        self.asked = 0

    def __call__(self, messages: list[Any], schema: dict[str, Any]) -> str:
        self.asked += 1
        return json.dumps(self.answer)


def run(
    text: str, model_answer: dict[str, Any], previous: str | None
) -> tuple[str | None, list[Any], int]:
    tools = Tools()
    state = State()
    if previous is not None:
        state.remember("weather", {"place": previous, "days": 0, "ahead": 0})
    model = Model(model_answer)
    secretary = Secretary(
        tools,  # type: ignore[arg-type]
        model,
        today=TODAY,
        user_turn=2 if previous is not None else 1,
        state=state,
        now=lambda: NOW,
    )
    detect(tools, text, state)  # type: ignore[arg-type]
    "".join(secretary.run(text))
    return detect(tools, text, state), [args.get("place") for _, args in tools.calls], model.asked  # type: ignore[arg-type]


# --- weather: Polish "a jutro?" / "a dzisiaj?" keeps the previous town --------------------

PREVIOUS = "Kraków"

FOLLOW_UPS = [
    "a jutro?",
    "a dzisiaj?",
    "a dziś?",
    "A jutro?",
    "A JUTRO?",
    "a dzis?",
    "a jutro",
    "a dzisiaj!",
    "a jutro rano?",
    "a dzisiaj wieczorem?",
    "a dziś wieczorem?",
    "a pojutrze?",
    "a wczoraj?",
    "a przedwczoraj?",
]  # fmt: skip


@pytest.mark.parametrize("text", FOLLOW_UPS)
@pytest.mark.parametrize("echo", ["", "same"])
def test_polish_day_follow_up_keeps_the_previous_town(text: str, echo: str) -> None:
    said = text.strip("aA ?!").strip()
    answer = {"place": said if echo else "", "days": 0}
    _, places, asked = run(text, answer, PREVIOUS)
    assert places == [PREVIOUS], (text, answer, places)
    assert asked == 0, (text, asked)


@pytest.mark.parametrize(
    "text",
    ["a jutro?", "a dzisiaj?", "a dziś?"],
)
def test_polish_day_follow_up_does_not_send_the_day_word_the_model_repeats(text: str) -> None:
    for echoed in ("jutro", "dzisiaj", "dziś"):
        _, places, _ = run(text, {"place": echoed, "days": 0}, PREVIOUS)
        assert echoed not in places, (text, echoed, places)
        assert places == [PREVIOUS], (text, echoed, places)


# --- weather: a first question whose model answer repeats the day word --------------------

FIRST_QUESTIONS = [
    ("pogoda jutro", "jutro"),
    ("Jaka będzie pogoda jutro?", "jutro"),
    ("pogoda dzisiaj", "dzisiaj"),
    ("jaka pogoda dziś", "dziś"),
    ("pogoda pojutrze", "pojutrze"),
    ("pogoda jutro wieczorem", "jutro wieczorem"),
]  # fmt: skip


@pytest.mark.parametrize(("text", "echoed"), FIRST_QUESTIONS)
def test_polish_day_word_repeated_by_the_model_is_not_sent_as_a_place(
    text: str, echoed: str
) -> None:
    _, places, _ = run(text, {"place": echoed, "days": 1}, None)
    assert all(p in (None, "") for p in places), (text, places)


NAMED_TOWN_QUESTIONS = [
    ("pogoda jutro w Gdańsku", "jutro", "Gdańsku"),
    ("pogoda w Krakowie jutro", "jutro", "Krakowie"),
    ("pogoda dzisiaj we Wrocławiu", "dzisiaj", "Wrocławiu"),
    ("jaka pogoda dziś w Poznaniu?", "dziś", "Poznaniu"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("text", "echoed", "town"),
    NAMED_TOWN_QUESTIONS,
)
def test_named_town_is_kept_when_the_model_repeats_the_polish_day_word(
    text: str, echoed: str, town: str
) -> None:
    _, places, _ = run(text, {"place": echoed, "days": 1}, None)
    assert places == [town], (text, places)


# --- weather: what already works stays the same ------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["a na jutro?", "i jutro?", "а завтра?", "and tomorrow?", "a w piątek?", "a w sobotę?"],
)
def test_other_day_follow_ups_still_keep_the_previous_town(text: str) -> None:
    _, places, asked = run(text, {"place": "", "days": 0}, PREVIOUS)
    assert places == [PREVIOUS], (text, places)
    assert asked == 0


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("a w Krakowie?", "Krakowie"),
        ("a we Wrocławiu?", "Wrocławiu"),
        ("a w Łodzi?", "Łodzi"),
        ("a jutro w Gdańsku?", "Gdańsku"),
        ("a dzisiaj w Poznaniu?", "Poznaniu"),
        ("a w Gdańsku jutro?", "Gdańsku"),
    ],
)
def test_follow_up_about_a_town_still_asks_the_model_and_uses_the_town(
    text: str, said: str
) -> None:
    _, places, asked = run(text, {"place": said, "days": 0}, PREVIOUS)
    assert asked == 1
    assert places == [said], (text, places)


@pytest.mark.parametrize("text", ["a Barcelona?", "a València?", "a Girona?"])
def test_follow_up_with_the_preposition_a_still_asks_the_model(text: str) -> None:
    # Catalan and Romanian use "a" as "in": the model is still asked about the place.
    town = text.removeprefix("a ").rstrip("?")
    _, places, asked = run(text, {"place": town, "days": 0}, PREVIOUS)
    assert asked == 1
    assert places == [town], (text, places)


@pytest.mark.parametrize(
    ("text", "place"),
    [
        ("pogoda w Krakowie", "Krakowie"),
        ("pogoda jutro w Krakowie", "Krakowie"),
        ("pogoda w Rano", "Rano"),
        ("weather in Nice", "Nice"),
    ],
)
def test_question_about_a_town_still_sends_the_town(text: str, place: str) -> None:
    _, places, _ = run(text, {"place": place, "days": 0}, None)
    assert places == [place], (text, places)


# --- city_cases: Polish day words are left as written ------------------------------------


@pytest.mark.parametrize(
    "word",
    ["jutro", "dzisiaj", "dziś", "Jutro", "DZISIAJ", "wczoraj", "pojutrze", "jutro rano"],
)
@pytest.mark.parametrize("lang", ["pl", None])
def test_city_cases_leaves_polish_day_words_alone(word: str, lang: str | None) -> None:
    assert city_cases.to_nominative(word, lang=lang, force=True) == word


@pytest.mark.parametrize(
    ("written", "town"),
    [("Krakowie", "Kraków"), ("we Wrocławiu", "Wrocław"), ("w Gdańsku", "Gdańsk")],
)
def test_city_cases_still_restores_polish_towns(written: str, town: str) -> None:
    assert city_cases.to_nominative(written, lang="pl", force=True) == town


def test_city_cases_stays_off_by_default() -> None:
    assert city_cases.enabled({}) is False
    assert city_cases.to_nominative("Krakowie", lang="pl", env={}) == "Krakowie"


def test_this_module_uses_no_network_libraries() -> None:
    source = Path(__file__).read_text(encoding="utf-8")
    for bad in ("url" + "lib.request", "ht" + "tpx", "req" + "uests", "soc" + "ket"):
        assert "import " + bad not in source
