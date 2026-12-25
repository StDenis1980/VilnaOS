# SPDX-License-Identifier: GPL-3.0-or-later
"""The Sandro screen on a display: nothing is confirmed until the person did all of it.

Needs GTK 4, libadwaita and a display (Xvfb is enough); skipped without them.
"""

import json
import os
import subprocess
import sys
import time

import pytest

# "gi.repository", not "gi": a package can leave gi/overrides without
# PyGObject, and that bare "gi" has no require_version.
pytest.importorskip("gi.repository", exc_type=ImportError)
import gi  # noqa: E402

try:
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib, Gtk
except (ImportError, ValueError):
    pytest.skip("GTK 4 or libadwaita is missing", allow_module_level=True)
if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) or not Gtk.init_check():
    pytest.skip("no display", allow_module_level=True)

from test_confirm import full_plan  # noqa: E402
from vilna_mcp_installer import machine as machines  # noqa: E402
from vilna_mcp_installer import plan as plans  # noqa: E402

from vilna_installer import confirm, confirm_window, encryption  # noqa: E402
from vilna_installer.vault import Vault  # noqa: E402

Adw.init()


def spin(until, seconds=5.0):
    context = GLib.MainContext.default()
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        context.iteration(False)
        time.sleep(0.01)
    return until()


_APP = []


def application():
    """One application for the whole module: a second one cannot register."""
    if not _APP:
        app = Adw.Application()
        app.register(None)
        _APP.append(app)
    return _APP[0]


def screen(path, kind="windows", tpm=True, machine=None):
    app = application()
    got = []
    key = encryption.recovery_key()
    win = confirm_window.ConfirmWindow(
        app,
        path,
        machine or machines.DemoMachine(kind),
        key=key,
        stage="alpha",
        tpm=tpm,
        finish=got.append,
    )
    return win, got, key


def type_back(win, key):
    """What the person does with the key: both groups and the tick."""
    for index, entry in win.entries.items():
        entry.set_text(encryption.groups(key)[index])
    win.saved.set_active(True)


def test_the_install_button_waits_for_the_key_the_tick_and_the_time(tmp_path):
    path = tmp_path / "plan.json"
    full_plan(path)
    win, got, key = screen(path)
    assert win.install.get_visible() and not win.install.get_sensitive()
    assert win.get_default_widget() is win.back  # Enter means «back»
    type_back(win, key)
    win.understand.set_active(True)
    assert not win.install.get_sensitive()  # not before ARM_SECONDS
    assert spin(win.install.get_sensitive, confirm.ARM_SECONDS + 2)
    win.understand.set_active(False)
    assert not win.install.get_sensitive()
    win.understand.set_active(True)
    first, second = win.entries
    win.entries[second].set_text(encryption.groups(key)[first])
    assert not win.install.get_sensitive()
    assert win.key_note.get_label() == win._(confirm.KEY_WRONG).format(n=second + 1)
    win.entries[second].set_text(encryption.groups(key)[second].upper())
    win.saved.set_active(False)
    assert not win.install.get_sensitive()
    win.saved.set_active(True)
    win.gate.pointer_pressed(win.install)  # what a real mouse press tells the gate
    win.install.emit("clicked")
    assert got == [confirm.Outcome(True, confirm.sha256(path), key)]
    plan = plans.load(path)
    assert plan["confirmed_by_user"] is True
    assert plan["disk"]["encryption"]["recovery_key_acknowledged"] is True


def test_a_press_without_real_input_installs_nothing(tmp_path):
    """An AT-SPI «click» emits ``clicked`` with no key or pointer event: ADR 0029."""
    path = tmp_path / "plan.json"
    full_plan(path)
    win, got, key = screen(path)
    type_back(win, key)
    win.understand.set_active(True)
    assert spin(win.install.get_sensitive, confirm.ARM_SECONDS + 2)
    win.install.emit("clicked")
    win.install.activate()  # what GTK does for the AT-SPI action
    spin(lambda: got, 1.0)
    assert got == []
    assert plans.load(path)["confirmed_by_user"] is False
    assert win.waiting.get_visible() and win.waiting.get_label() == win._(confirm.NOT_REAL)


def test_the_key_is_not_given_to_accessibility_software(tmp_path):
    path = tmp_path / "plan.json"
    full_plan(path)
    win, _got, key = screen(path)
    found, labels = [], []

    def walk(w):
        if isinstance(w, confirm_window.KeyView):
            found.append(w)
        if isinstance(w, Gtk.Label):
            labels.append(w.get_label())
        child = w.get_first_child()
        while child is not None:
            walk(child)
            child = child.get_next_sibling()

    walk(win)
    assert len(found) == 1
    assert found[0].get_accessible_role() == Gtk.AccessibleRole.IMG
    letters = encryption.normalize(key)
    assert not any(g in "".join(labels) for g in encryption.groups(key))
    assert letters not in "".join(labels)
    assert isinstance(win.entry, Gtk.PasswordEntry)


def test_the_key_is_read_aloud_only_on_a_real_press(tmp_path):
    path = tmp_path / "plan.json"
    full_plan(path)
    said = []

    class Client:
        def set_language(self, code):
            said.append(("language", code))

        def set_rate(self, _rate):
            pass

        def speak(self, text):
            said.append(text)

        def close(self):
            pass

    win, _got, key = screen(path)
    win.voice = confirm_window.speech.Voice(Client)
    if win.aloud is None:  # no python3-speechd here: the button is not shown
        return
    win.aloud.emit("clicked")
    assert said == []
    win.gate.pointer_pressed(win.aloud)
    win.aloud.emit("clicked")
    assert said[-1].endswith(encryption.spoken(key))


def test_a_plan_that_cannot_be_installed_shows_only_back(tmp_path):
    path = tmp_path / "plan.json"
    full_plan(path)
    win, got, key = screen(path, tpm=False)
    assert win.problems.get_visible()
    assert not win.install.get_visible() and win.entry is None and win.understand is None
    win.back.emit("clicked")
    assert got == [confirm.Outcome(False, recovery_key=key)]
    assert plans.load(path)["confirmed_by_user"] is False


def test_the_key_is_read_letter_by_letter():
    key = encryption.recovery_key()
    spoken = encryption.spoken(key)
    assert len(spoken.split(". ")) == 8 and spoken.count(" ") == 8 * 7 + 7


def test_the_installer_gets_the_answer_and_keeps_the_key(tmp_path):
    """The screen as its own process: closed at once, it answers «back» with its key."""
    path = tmp_path / "plan.json"
    full_plan(path)
    vault = Vault()
    vault.put("recovery_key", encryption.recovery_key())
    argv = confirm.command(path, demo="windows", window=True)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    proc = subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
        text=True,
    )  # fmt: skip
    proc.stdin.write(json.dumps({"recovery_key": vault.peek("recovery_key")}))
    proc.stdin.close()
    time.sleep(3)
    assert proc.poll() is None  # the window is up, waiting for the person
    proc.terminate()  # like closing the window: the answer must still be «back»
    out = proc.stdout.read()
    proc.wait(10)
    outcome = confirm.parse(out)
    assert not outcome.confirmed
    assert plans.load(path)["confirmed_by_user"] is False


def test_the_screen_reader_hears_whether_the_key_group_is_right(tmp_path, monkeypatch):
    """The note under the field changed silently (item 34)."""
    from vilna_installer import a11y

    said = []
    monkeypatch.setattr(a11y, "announce", lambda _widget, text, **_kw: said.append(text))
    path = tmp_path / "plan.json"
    full_plan(path)
    win, _got, key = screen(path)
    first, second = win.entries
    wrong = win._(confirm.KEY_WRONG).format(n=first + 1)
    win.entry.set_text(encryption.groups(key)[second])
    assert said == [wrong]
    win.entry.insert_text("x", -1)  # one more letter, the same note: said once
    assert said == [wrong]
    for index, entry in win.entries.items():
        entry.set_text(encryption.groups(key)[index])
    assert said[-1] == win._(confirm.KEY_OK)
    win.install.emit("clicked")  # not a real press
    assert said[-1] == win._(confirm.NOT_REAL)


def stick_machine(plugged):
    """The demo computer with a second USB stick, for the key, that may be taken out.

    The demo's own stick is the one the live system runs from.
    """
    machine = machines.DemoMachine("windows")
    own = machine.disks()
    stick = machines.Disk("usb-Key_Stick", "sdz", "/dev/sdz", 8 << 30, removable=True)
    machine.disks = lambda: [*own, stick] if plugged[0] else own
    return machine


def test_the_key_goes_to_a_stick_only_on_a_real_press_and_the_stick_comes_out(
    tmp_path, monkeypatch
):
    path = tmp_path / "plan.json"
    full_plan(path)
    plugged = [True]
    machine = stick_machine(plugged)
    # The plan was made and the screen opened without the stick; plugged in afterwards.
    plugged[0] = False
    win, got, key = screen(path, machine=machine)
    plugged[0] = True
    folder = tmp_path / "stick"
    folder.mkdir()
    monkeypatch.setattr(win, "sticks", lambda: [("sdz", "STICK", folder)])
    win.usb.emit("clicked")  # not a real press
    assert not list(folder.iterdir())
    win.gate.pointer_pressed(win.usb)
    win.usb.emit("clicked")
    assert key in (folder / "vilna-recovery-key.txt").read_text()
    out = win._(confirm.USB_OUT).format(button=win.install.get_label())
    assert out in win.usb_note.get_label()

    type_back(win, key)
    win.understand.set_active(True)
    assert spin(win.install.get_sensitive, confirm.ARM_SECONDS + 2)
    win.gate.pointer_pressed(win.install)
    win.install.emit("clicked")
    assert got == [] and win.waiting.get_label() == out  # still in: nothing is confirmed
    assert win.install.get_visible()
    plugged[0] = False
    win.gate.pointer_pressed(win.install)
    win.install.emit("clicked")
    assert got and got[0].confirmed
