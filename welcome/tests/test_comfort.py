# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from vilna_welcome import comfort

SCALE = (comfort.INTERFACE, "text-scaling-factor")
CURSOR = (comfort.INTERFACE, "cursor-size")
ZOOM = (comfort.FILES, "default-zoom-level")
DEFAULTS = {
    SCALE: 1.0,
    CURSOR: 24,
    (comfort.INTERFACE, "locate-pointer"): False,
    (comfort.MOUSE, "double-click"): 400,
    (comfort.KEYBOARD, "delay"): 500,
    (comfort.KEYBOARD, "repeat-interval"): 30,
    (comfort.INTERFACE, "overlay-scrolling"): True,
    ZOOM: "medium",
    (comfort.A11Y, "always-show-universal-access-status"): False,
    (comfort.INTERFACE, "clock-show-weekday"): False,
}


class Memory:
    def __init__(self, own=None, missing=(), broken=None):
        self.own = dict(own or {})
        self.missing, self.broken = set(missing), broken

    def get(self, schema, key):
        if (schema, key) in self.missing:
            return None
        return self.own.get((schema, key), DEFAULTS[(schema, key)])

    def user(self, schema, key):
        return self.own.get((schema, key))

    def set(self, schema, key, value):
        if (schema, key) == self.broken:
            raise comfort.ComfortError("locked")
        self.own[(schema, key)] = value

    def reset(self, schema, key):
        self.own.pop((schema, key), None)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))


def test_off_returns_the_persons_values_and_leaves_unset_keys_unset():
    before = {SCALE: 1.1, CURSOR: 32}
    settings = Memory(before)
    comfort.turn_on(settings)
    assert settings.own[SCALE] > 1.1 and settings.own[CURSOR] > 32
    comfort.turn_on(settings)  # again: must not remember our values as theirs
    assert comfort.turn_off(settings) == []
    assert settings.own == before
    assert not comfort.is_on()


def test_a_bigger_value_of_the_person_is_never_made_smaller():
    before = {SCALE: 1.5, CURSOR: 96, ZOOM: "extra-large"}
    settings = Memory(before)
    comfort.turn_on(settings)
    assert {k: settings.own[k] for k in before} == before
    comfort.turn_off(settings)
    assert settings.own == before


def test_what_the_person_changed_while_on_stays_and_is_named():
    settings = Memory()
    comfort.turn_on(settings)
    settings.own[CURSOR] = 64
    settings.reset(*SCALE)  # "Large Text" off in the top bar's menu
    assert comfort.turn_off(settings) == ["Bigger pointer"]
    assert settings.own == {CURSOR: 64}


def test_a_failed_change_leaves_everything_as_it_was():
    settings = Memory({SCALE: 1.1}, broken=(comfort.INTERFACE, "overlay-scrolling"))
    with pytest.raises(comfort.ComfortError):
        comfort.turn_on(settings)
    assert settings.own == {SCALE: 1.1}
    assert not comfort.is_on()


def test_a_system_without_files_still_gets_the_rest():
    settings = Memory(missing=[ZOOM])
    comfort.turn_on(settings)
    assert SCALE in settings.own and ZOOM not in settings.own


def test_a_damaged_state_file_can_still_be_switched_off():
    comfort.state_file().write_text("{", encoding="utf-8")
    settings = Memory({SCALE: 1.25})
    assert comfort.turn_off(settings) == []
    assert settings.own == {SCALE: 1.25}
    assert not comfort.is_on()
