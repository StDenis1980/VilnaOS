# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from vilna_welcome import __main__, state


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


def test_cards_are_due_until_seen():
    assert state.due("olena")
    state.seen()
    assert not state.due("olena")


def test_never_on_the_login_screen_or_first_boot_setup():
    assert not state.due("gdm")
    assert not state.due("gnome-initial-setup")


def test_first_login_after_skip_opens_nothing():
    state.seen()
    assert __main__.main(["--first-login"]) == 0


def test_a_home_that_cannot_be_written_is_not_an_error(tmp_path):
    (tmp_path / "config").write_text("not a folder")
    state.seen()
    assert state.due("olena")
