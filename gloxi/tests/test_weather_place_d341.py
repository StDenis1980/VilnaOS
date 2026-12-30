# SPDX-License-Identifier: GPL-3.0-or-later
"""D341 (#967): gloxid cannot read the person's weather place; the window hands it on.

The person's settings are a fake gi that tells the two sides apart by thread:
the test's main thread is the person's window and reads the invented home;
every other thread is gloxid, which sees no settings, as under ProtectHome=yes
and gloxi-%i. The real gloxid Service and the window's RemoteController talk
over a Unix socket with a fake local model. No PyGObject, no bubblewrap, no
network and no root.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import types
from pathlib import Path

import pytest
from test_service import Running, raw_exchange

from gloxi import saved_place
from gloxi.tools import _with_saved_place

HERE = Path(__file__).resolve().parent
GLOXI_UNIT = HERE.parent / "systemd" / "gloxi@.service"
REPO = HERE.parent.parent
WEATHER_SRC = REPO / "mcp" / "weather" / "src"

PLACE = "Neriva"
LAT, LON = 41.3, 2.1
OTHER = ("Tavela", -12.4, 70.2)


class Settings:
    def __init__(self, base: Path) -> None:
        self.home = base / "person-home"
        self.file = self.home / ".config" / "dconf" / "user"
        self.file.parent.mkdir(parents=True)
        self.service_hidden = False
        self.service_reads = 0
        self.sent: list[dict] = []
        self.pick(PLACE, LAT, LON)

    def pick(self, name: str, lat: float, lon: float) -> None:
        self.home.mkdir(exist_ok=True)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps([name, lat, lon]), encoding="utf-8")

    def hide_home(self) -> None:
        self.home.rename(self.home.with_name("person-home-hidden"))

    def read(self) -> tuple:
        if self.service_hidden and threading.current_thread() is not threading.main_thread():
            self.service_reads += 1
            return ("", 0.0, 0.0)
        try:
            return tuple(json.loads(self.file.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return ("", 0.0, 0.0)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    state = Settings(tmp_path)
    schema = types.SimpleNamespace(has_key=lambda key: key == saved_place.LOCATION_KEY)
    gio = types.SimpleNamespace(
        SettingsSchemaSource=types.SimpleNamespace(
            get_default=lambda: types.SimpleNamespace(lookup=lambda sid, recursive: schema)
        ),
        Settings=types.SimpleNamespace(
            new=lambda sid: types.SimpleNamespace(
                get_value=lambda key: types.SimpleNamespace(unpack=state.read)
            )
        ),
    )
    gi = types.ModuleType("gi")
    gi.require_version = lambda name, version: None  # type: ignore[attr-defined]
    repository = types.ModuleType("gi.repository")
    repository.Gio = gio  # type: ignore[attr-defined]
    gi.repository = repository  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repository)
    forget = getattr(saved_place, "forget_handed", None)
    if forget is not None:
        forget()
    yield state
    if forget is not None:
        forget()


def as_service(fn):
    """Run fn in another thread, as gloxid does."""
    box: dict = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001 - passed on to the test thread
            box["error"] = e

    t = threading.Thread(target=run)
    t.start()
    t.join(10)
    assert not t.is_alive()
    if "error" in box:
        raise box["error"]
    return box["value"]


def service_weather() -> tuple:
    """What gloxid would send to the weather server for a call with no place."""

    def call() -> tuple:
        filled, town = _with_saved_place("{}")
        return saved_place.read(), json.loads(filled), town

    return as_service(call)


@pytest.fixture
def service(tmp_path, settings, monkeypatch):
    r = Running(tmp_path)
    original = r.service._handlers["chat.submit"]

    def record(params):
        settings.sent.append(dict(params))
        return original(params)

    monkeypatch.setitem(r.service._handlers, "chat.submit", record)
    yield r
    r.close()


def submit_window(remote) -> bool:
    end = time.monotonic() + 10
    while remote.busy and time.monotonic() < end:
        time.sleep(0.02)
    accepted = remote.submit("hello")
    while remote.busy and time.monotonic() < end:
        time.sleep(0.02)
    return accepted


def raw_submit(r, **extra) -> dict:
    answers = raw_exchange(
        r.path,
        {"id": 1, "method": "chat.submit", "params": {"text": "hello", **extra}},
    )
    return answers[0]


def weather_answer(arguments: dict) -> list[tuple[float, float]]:
    """Send the arguments to the real weather server with a fake forecast transport."""
    if WEATHER_SRC.is_dir() and str(WEATHER_SRC) not in sys.path:
        sys.path.insert(0, str(WEATHER_SRC))
    weather_client = pytest.importorskip("vilna_mcp_weather.client")
    geocode = pytest.importorskip("vilna_mcp_weather.geocode")
    from urllib.parse import parse_qs, urlsplit

    from vilna_mcp_weather.server import Server

    asked: list[tuple[float, float]] = []

    class Transport:
        def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
            q = parse_qs(urlsplit(url).query)
            asked.append((float(q["latitude"][0]), float(q["longitude"][0])))
            raise weather_client.TransportError("no_network")

    # gloxid passes the coordinates on; the weather service itself sees no settings.
    resolver = geocode.Geocoder(
        enabled=True,
        zone="Europe/Madrid",
        zone_tab="ES\t+4024-00341\tEurope/Madrid",
    )
    client = weather_client.Client(Transport(), resolver=resolver, use_cache=False)
    answer = as_service(lambda: Server(client).call("weather_now", arguments))
    assert answer["isError"] is False, answer
    return asked


def test_gloxid_runs_as_its_own_user_with_the_home_hidden():
    if not GLOXI_UNIT.is_file():
        pytest.skip("the package build has no systemd units here")
    unit = GLOXI_UNIT.read_text(encoding="utf-8")
    assert "\nProtectHome=yes\n" in unit
    assert "\nUser=gloxi-%i\n" in unit
    assert "\nEnvironment=HOME=/var/lib/gloxi/%i\n" in unit


def test_the_person_session_reads_the_picked_place(settings):
    assert saved_place.read() == (PLACE, LAT, LON)


def test_with_the_home_hidden_the_picked_place_is_not_read(settings):
    settings.hide_home()
    assert saved_place.read() is None
    filled, town = _with_saved_place("{}")
    assert json.loads(filled) == {}
    assert town == ""
    assert weather_answer(json.loads(filled)) == [(40.4, -3.7)]


def test_a_client_that_hands_nothing_leaves_gloxid_without_the_place(service, settings):
    settings.service_hidden = True
    assert service_weather() == (None, {}, "")
    assert raw_submit(service)["result"]["accepted"] is True
    assert service_weather() == (None, {}, "")
    # The person's own session still sees the place.
    assert saved_place.read() == (PLACE, LAT, LON)


def test_the_window_hands_the_place_and_gloxid_uses_it(service, settings):
    settings.service_hidden = True
    remote, _view = service.client()
    # Before sending: the window sees the place, gloxid does not.
    assert saved_place.read() == (PLACE, LAT, LON)
    assert service_weather() == (None, {}, "")

    assert submit_window(remote)
    assert settings.sent[-1]["weather_place"] == [PLACE, LAT, LON]

    # The person's home is gone entirely: only what was handed on can remain.
    settings.hide_home()
    place, filled, town = service_weather()
    assert place == (PLACE, LAT, LON)
    assert filled == {"latitude": LAT, "longitude": LON}
    assert town == PLACE
    assert weather_answer(filled) == [(LAT, LON)]


def test_each_message_hands_the_current_place(service, settings):
    settings.service_hidden = True
    remote, _view = service.client()
    assert submit_window(remote)
    assert service_weather()[0] == (PLACE, LAT, LON)

    settings.pick(*OTHER)
    assert submit_window(remote)
    assert settings.sent[-1]["weather_place"] == list(OTHER)
    assert service_weather()[0] == OTHER

    settings.pick("", 0.0, 0.0)
    assert submit_window(remote)
    assert settings.sent[-1]["weather_place"] is None
    assert service_weather() == (None, {}, "")


def test_the_panel_can_hand_the_place_over_the_socket(service, settings):
    settings.service_hidden = True
    assert service_weather() == (None, {}, "")
    answer = raw_submit(service, weather_place=[PLACE, LAT, LON])
    assert answer["result"]["accepted"] is True
    place, filled, town = service_weather()
    assert (place, filled, town) == (
        (PLACE, LAT, LON),
        {"latitude": LAT, "longitude": LON},
        PLACE,
    )


def test_a_client_without_the_field_keeps_the_handed_place(service, settings):
    settings.service_hidden = True
    assert raw_submit(service, weather_place=list(OTHER))["result"]["accepted"] is True
    assert raw_submit(service)["result"]["accepted"] is True
    assert service_weather()[0] == OTHER


@pytest.mark.parametrize(
    "bad",
    ["Neriva", [PLACE, LAT], [PLACE, 200, 0], {"name": PLACE}, 7, [PLACE, True, 0], None],
)
def test_a_malformed_or_empty_handed_place_does_not_stop_the_message(service, settings, bad):
    settings.service_hidden = True
    assert raw_submit(service, weather_place=[PLACE, LAT, LON])["result"]["accepted"] is True
    assert raw_submit(service, weather_place=bad)["result"]["accepted"] is True
    assert service_weather() == (None, {}, "")
    # Handed as none: gloxid does not fall back to any settings either.
    assert saved_place.read() is None


def test_an_explicit_place_is_not_replaced_by_the_handed_one(service, settings):
    settings.service_hidden = True
    assert raw_submit(service, weather_place=[PLACE, LAT, LON])["result"]["accepted"] is True
    assert service_weather()[0] == (PLACE, LAT, LON)
    raw = json.dumps({"place": "Tavela"})
    assert as_service(lambda: _with_saved_place(raw)) == (raw, "")


def test_the_panel_sends_the_picked_place_with_submit():
    panel = REPO / "shell-extension" / "vilna@stdenis1980.github.io" / "gloxiPanel.js"
    if not panel.is_file():
        pytest.skip("the package build has no Shell extension")
    source = panel.read_text(encoding="utf-8")
    start = source.index("async _submit() {")
    body = source[start : source.index("catch (e)", start)]
    assert "'chat.submit'" in body
    assert "weather_place: pickedWeatherPlace()" in body
