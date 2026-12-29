# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from vilna_welcome import __main__, state


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))


def new_account():
    state.marker().parent.mkdir()
    state.marker().touch()


def test_cards_are_due_for_a_new_account_until_seen():
    new_account()
    assert state.due("olena")
    state.seen()
    assert not state.due("olena")


def test_an_account_from_before_the_package_gets_no_window():
    assert __main__.main(["--first-login"]) == 0
    assert not state.due("olena")


def test_never_on_the_login_screen_or_first_boot_setup():
    new_account()
    assert not state.due("gdm")
    assert not state.due("gnome-initial-setup")
