# SPDX-License-Identifier: GPL-3.0-or-later
"""The Sandro confirmation screen (GTK 4 + libadwaita), run as its own process.

    vilna-installer-confirm --plan PATH [--window] [--demo empty|windows]

What it checks and sets is in ``confirm``; this is the window. It reads one
JSON object on standard input (``{"recovery_key": …}`` when the installer
already showed a key, so going back and forth keeps the same key) and prints
one line on standard output (``confirm.answer``).

``ask`` is how the installer opens it: the conversation and the classic
wizard call it after «Check and confirm the plan»; the installer stays in
the same process, so the passwords in its ``Vault`` are still there for the
engine.

Every program of the same user can reach this window through accessibility
(AT-SPI), which Orca needs (docs/adr/0029-sandro-real-input.md). So:

- «Install» counts only a real press on it, from the keyboard or the
  pointer (``real_input``); a «click» sent over AT-SPI does nothing.
- The recovery key is drawn (``KeyView``), not a label: accessibility
  software gets only its name, not the letters. «Read the key aloud» says
  it through speech-dispatcher (``speech``), again only on a real press.
- The QR code and the file on a USB stick (``keysave``) also come only from
  a real press.
- Two groups are typed back into password fields, which do not give their
  text to accessibility software either.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk  # noqa: E402

from vilna_installer import (  # noqa: E402
    a11y,
    confirm,
    encryption,
    keysave,
    layout_hint,
    precheck,
    real_input,
    speech,
    start,
    style,
)
from vilna_installer import conversation as conv  # noqa: E402
from vilna_installer.vault import Vault  # noqa: E402

APP_ID = "io.github.stdenis1980.VilnaInstaller.Confirm"

CSS = """
.vilna-loss { color: @vilna_red_text; }
.vilna-sandro { opacity: 0.75; }
"""

ICONS = {
    "erase": "user-trash-symbolic",
    "shrink": "go-down-symbolic",
    "use": "drive-harddisk-symbolic",
    "create": "list-add-symbolic",
    "manual": "drive-harddisk-symbolic",
    "keep": "emblem-ok-symbolic",
}


class KeyView(Gtk.Widget):
    """The recovery key, drawn: accessibility software sees only ``name``.

    A Gtk.Label would give its text to every program on the accessibility
    bus (AT-SPI Text); a plain widget that draws a Pango layout has no text
    there, only the accessible name set here. Two rows of four groups, each
    with its dash (the disk prompt takes the key only with them) and its
    number above, small, for «type groups 3 and 6».
    """

    COLUMNS = 4
    GAP = 16  # between groups
    ROW_GAP = 8

    def __init__(self, groups: list[str], name: str) -> None:
        super().__init__(accessible_role=Gtk.AccessibleRole.IMG)
        last = len(groups) - 1
        self._groups = [g + ("-" if i < last else "") for i, g in enumerate(groups)]
        self.add_css_class("vilna-key")
        self.set_halign(Gtk.Align.START)
        self.update_property([Gtk.AccessibleProperty.LABEL], [name])

    def _cells(self):
        cells = []
        for i, group in enumerate(self._groups):
            number = self.create_pango_layout("")
            number.set_markup(f'<span size="60%">{i + 1}</span>')
            cells.append((number, self.create_pango_layout(group)))
        width = max(text.get_pixel_size()[0] for _n, text in cells)
        height = sum(layout.get_pixel_size()[1] for layout in cells[0])
        return cells, width, height

    def do_measure(self, orientation, _for_size):
        cells, width, height = self._cells()
        rows = (len(cells) + self.COLUMNS - 1) // self.COLUMNS
        if orientation == Gtk.Orientation.HORIZONTAL:
            size = self.COLUMNS * width + (self.COLUMNS - 1) * self.GAP
        else:
            size = rows * height + (rows - 1) * self.ROW_GAP
        return size, size, -1, -1

    def do_snapshot(self, snapshot) -> None:
        cells, width, height = self._cells()
        color = self.get_color()
        faint = color.copy()
        faint.alpha *= 0.7
        for i, (number, text) in enumerate(cells):
            row, column = divmod(i, self.COLUMNS)
            x, y = column * (width + self.GAP), row * (height + self.ROW_GAP)
            for layout, ink in ((number, faint), (text, color)):
                snapshot.save()
                snapshot.translate(Graphene.Point().init(x, y))
                snapshot.append_layout(layout, ink)
                snapshot.restore()
                y += layout.get_pixel_size()[1]


class QrView(Gtk.Widget):
    """A QR code, black on white in either theme: cameras expect it so."""

    SQUARE = 6

    def __init__(self, matrix: list[list[bool]], name: str) -> None:
        super().__init__(accessible_role=Gtk.AccessibleRole.IMG)
        self._matrix = matrix
        self.set_halign(Gtk.Align.START)
        self.update_property([Gtk.AccessibleProperty.LABEL], [name])

    def do_measure(self, _orientation, _for_size):
        size = len(self._matrix) * self.SQUARE
        return size, size, -1, -1

    def do_snapshot(self, snapshot) -> None:
        black, white = Gdk.RGBA(), Gdk.RGBA()
        black.parse("black")
        white.parse("white")
        side = len(self._matrix) * self.SQUARE
        snapshot.append_color(white, Graphene.Rect().init(0, 0, side, side))
        for y, row in enumerate(self._matrix):
            for x, dark in enumerate(row):
                if dark:
                    square = Graphene.Rect().init(
                        x * self.SQUARE, y * self.SQUARE, self.SQUARE, self.SQUARE
                    )
                    snapshot.append_color(black, square)


def _text(label: str) -> Gtk.Label:
    return Gtk.Label(label=label, xalign=0, wrap=True)


def _row(title: str, subtitle: str | None = None, icon: str | None = None) -> Adw.ActionRow:
    row = Adw.ActionRow(title=GLib.markup_escape_text(title), title_lines=0, subtitle_lines=0)
    if subtitle:
        row.set_subtitle(GLib.markup_escape_text(subtitle))
    # The screen reader reads the value with the title (the plan's «Disk: Erase…»).
    a11y.describe(row, subtitle)
    if icon:
        row.add_prefix(Gtk.Image(icon_name=icon, accessible_role=Gtk.AccessibleRole.PRESENTATION))
    return row


class ConfirmWindow(Adw.ApplicationWindow):
    def __init__(
        self,
        app: Adw.Application,
        plan_path: Path,
        machine,
        *,
        key: str | None,
        stage: str,
        tpm: bool | None,
        finish: Callable[[confirm.Outcome], None],
    ) -> None:
        # A dialog to the screen reader: Orca reads its text when it opens, not
        # only the field that has the focus.
        super().__init__(application=app, accessible_role=Gtk.AccessibleRole.DIALOG)
        self.plan_path, self.machine, self.stage = plan_path, machine, stage
        self.finish = finish
        self.shown_at = time.monotonic()
        self.key_ok = False
        self.gate = real_input.RealInput()
        self.voice = speech.Voice()
        real_input.watch_window(self, self.gate)
        _ = confirm.texts_for(confirm.plans.load(plan_path))
        self._ = _
        start.gtk_language(_.code)
        checked = confirm.check(plan_path, machine, _, stage=stage, tpm=tpm)
        self.seen = checked.plan
        self.summary = checked.summary
        self.encrypted = confirm.encrypted(checked.plan)
        self.key = key if key and encryption.RECOVERY_RE.match(key) else encryption.recovery_key()
        self.set_title(f"{_(confirm.SANDRO)}: {_(confirm.TITLE)}")
        self.set_default_size(900, 820)
        self.connect("close-request", self._on_close)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22)
        for side in ("top", "bottom"):
            getattr(page, f"set_margin_{side}")(24)
        for side in ("start", "end"):
            getattr(page, f"set_margin_{side}")(16)

        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        title = Gtk.Label(label=_(confirm.TITLE), xalign=0, wrap=True)
        title.add_css_class("title-1")
        title.set_accessible_role(Gtk.AccessibleRole.LABEL)
        head.append(title)
        head.append(Gtk.Label(label=_(confirm.LEAD), xalign=0, wrap=True))
        sandro = Gtk.Box(spacing=8)
        sandro.append(Gtk.Image(icon_name="security-high-symbolic"))
        note = Gtk.Label(label=_(confirm.FROM_SANDRO), xalign=0, wrap=True)
        note.add_css_class("caption")
        sandro.append(note)
        sandro.add_css_class("vilna-sandro")
        head.append(sandro)
        page.append(head)

        s = self.summary
        self.problems = Adw.PreferencesGroup(
            title=_(confirm.PROBLEMS_HEAD), description=_(confirm.PROBLEMS_LEAD)
        )
        for text in s.problems:
            self.problems.add(_row(text, icon="dialog-warning-symbolic"))
        self.problems.set_visible(bool(s.problems))
        page.append(self.problems)

        disks = Adw.PreferencesGroup(title=_(confirm.DISKS), description=s.disk or "")
        for change in s.changes:
            row = _row(change.text, icon=ICONS.get(change.action))
            if change.loses_data:
                row.add_css_class("vilna-loss")
            disks.add(row)
        disks.set_visible(bool(s.changes))
        page.append(disks)

        if s.computer:
            computer = Adw.PreferencesGroup(title=_(precheck.HEAD))
            for item in s.computer:
                icon = "dialog-warning-symbolic" if item.warning else "dialog-information-symbolic"
                computer.add(_row(item.text, icon=icon))
            page.append(computer)

        if s.warnings:
            warn = Adw.PreferencesGroup(title=_(confirm.WARNINGS_HEAD))
            for text in s.warnings:
                warn.add(_row(text, icon="dialog-information-symbolic"))
            page.append(warn)

        self.survey = checked.survey
        self.entry: Gtk.Entry | None = None
        self.entries: dict[int, Gtk.Entry] = {}
        self.saved: Gtk.CheckButton | None = None
        self.usb_disk: str | None = None  # the stick the key was written to
        if self.encrypted and s.ready:
            page.append(self._key_group())

        plan_group = Adw.PreferencesGroup(title=_(confirm.PLAN_HEAD))
        for line in s.lines:
            plan_group.add(_row(line.title, line.text or _(conv.NOT_DECIDED)))
        page.append(plan_group)

        self.understand: Gtk.CheckButton | None = None
        if s.erases and s.ready:
            label = confirm.tick_label(s, _)
            self.understand = Gtk.CheckButton(label=label)
            # Partition names make it long: it wraps, so the window keeps its width.
            words = self.understand.get_last_child()
            if isinstance(words, Gtk.Label):
                words.set_wrap(True)
                words.set_xalign(0)
            self.understand.connect("toggled", lambda *_a: self._update())
            page.append(self.understand)

        clamp = Adw.Clamp(maximum_size=760, child=page)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(clamp)

        self.back = Gtk.Button(label=_(confirm.BACK))
        self.back.add_css_class("pill")
        self.back.connect("clicked", lambda *_a: self._go_back())
        self.install = Gtk.Button(
            label=_(confirm.INSTALL if s.erases else confirm.INSTALL_KEEP), sensitive=False
        )
        self.install.add_css_class("pill")
        self.install.add_css_class("destructive-action" if s.erases else "suggested-action")
        self.install.connect("clicked", self._on_install)
        real_input.guard(self.install, self.gate)
        self.install.set_visible(s.ready)
        self.waiting = Gtk.Label(label=_(confirm.WAIT), visible=s.ready)
        self.waiting.add_css_class("dim-label")
        bar = Gtk.Box(spacing=12, halign=Gtk.Align.END)
        for side in ("top", "bottom", "start", "end"):
            getattr(bar, f"set_margin_{side}")(14)
        bar.append(self.waiting)
        bar.append(self.back)
        bar.append(self.install)

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=_(confirm.TITLE), subtitle=_(confirm.SANDRO)))
        header.pack_start(style.theme_button(_))
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(scroll)
        view.add_bottom_bar(bar)
        self.set_content(view)
        self.set_default_widget(self.back)
        GLib.timeout_add(confirm.ARM_SECONDS * 1000, self._arm)
        GLib.idle_add(self._focus_first)

    def _key_group(self) -> Gtk.Widget:
        _ = self._
        group = Adw.PreferencesGroup(
            title=_(confirm.KEY_HEAD), description=_(confirm.key_lead(self.seen))
        )
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.append(_text(_(confirm.KEY_LOSS)))
        box.append(KeyView(encryption.groups(self.key), _(confirm.KEY_HIDDEN)))
        box.append(_text(_(confirm.KEY_EXACT)))
        box.append(_text(_(confirm.KEY_SAVE)))

        # One under another: the labels are long in some languages.
        ways = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, halign=Gtk.Align.START)
        self.aloud: Gtk.Button | None = None
        if self.voice.available():
            self.aloud = self._way(ways, _(confirm.KEY_ALOUD), self._on_aloud)
        self.usb = self._way(ways, _(confirm.KEY_USB), self._on_usb)
        matrix = keysave.qr_matrix(self.key)
        self.qr: QrView | None = None
        self.qr_button: Gtk.Button | None = None
        if matrix:
            self.qr_button = self._way(ways, _(confirm.KEY_QR), self._on_qr)
            self.qr = QrView(matrix, _(confirm.KEY_QR_NAME))
            self.qr.set_visible(False)
        box.append(ways)
        self.usb_note = _text("")
        self.usb_note.set_visible(False)
        box.append(self.usb_note)
        if self.qr:
            box.append(self.qr)

        asked = confirm.pick_groups(len(encryption.groups(self.key)))
        box.append(_text(_(confirm.KEY_TYPE).format(first=asked[0] + 1, second=asked[1] + 1)))
        fields = Gtk.Box(spacing=12)
        for index in asked:
            # A password field: its text does not go to accessibility software.
            entry = Gtk.PasswordEntry(show_peek_icon=True, width_chars=12)
            entry.add_css_class("monospace")
            name = _(confirm.KEY_FIELD).format(n=index + 1)
            entry.update_property([Gtk.AccessibleProperty.LABEL], [name])
            entry.connect("changed", lambda _e, i=index: self._on_key(i))
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            number = Gtk.Label(
                label=str(index + 1), xalign=0, accessible_role=Gtk.AccessibleRole.PRESENTATION
            )
            column.append(number)
            column.append(entry)
            fields.append(column)
            self.entries[index] = entry
        self.entry = self.entries[asked[0]]
        box.append(fields)
        # Right under the field, at its left edge, in the window's colours (layout_hint.py).
        box.append(layout_hint.hint(_))
        self.key_note = Gtk.Label(xalign=0, wrap=True)
        box.append(self.key_note)
        self.saved = Gtk.CheckButton(label=_(confirm.KEY_TICK))
        self.saved.connect("toggled", lambda *_a: self._update())
        box.append(self.saved)
        group.add(box)
        return group

    def _way(self, box: Gtk.Box, label: str, action: Callable) -> Gtk.Button:
        """One way to keep or hear the key: only on a real press (ADR 0029)."""
        button = Gtk.Button(label=label, halign=Gtk.Align.START)

        def pressed(_b) -> None:
            if not self.gate.allows(button):
                self._not_real()
                return
            action()

        button.connect("clicked", pressed)
        real_input.guard(button, self.gate)
        box.append(button)
        return button

    def _say_usb(self, text: str) -> None:
        self.usb_note.set_label(text)
        self.usb_note.set_visible(True)
        a11y.announce(self.usb_note, text)

    def _on_usb(self) -> None:
        _ = self._
        try:
            # Looked at now: the stick may have been plugged in a moment ago.
            survey = confirm.machines.survey(self.machine.disks())
        except confirm.machines.MachineError:
            survey = {"disks": []}
        allowed = keysave.usb_devices(self.seen, survey)
        sticks = [s for s in self.sticks() if s[0] in allowed]
        if not sticks:
            self._say_usb(_(confirm.USB_NONE))
            return
        if len({allowed[device] for device, _name, _dir in sticks}) > 1:
            self._say_usb(_(confirm.USB_MANY))
            return
        device, name, directory = sticks[0]
        try:
            path = keysave.write(directory, self.key, _(confirm.USB_HEADING))
        except OSError:
            self._say_usb(_(confirm.USB_FAILED))
            return
        self.usb_disk = allowed[device]
        text = _(confirm.USB_SAVED).format(name=name, file=path.name)
        # A stick that was not there when the plan was made has to go before
        # the install: the plan is checked against the disks as they were.
        if self.usb_disk not in {d.get("id") for d in self.survey.get("disks", [])}:
            text += " " + _(confirm.USB_OUT).format(button=self.install.get_label())
        self._say_usb(text)

    def sticks(self) -> list[tuple[str, str, Path]]:
        """Mounted, writable volumes: (device name, name shown, folder)."""
        found = []
        for mount in Gio.VolumeMonitor.get().get_mounts():
            volume = mount.get_volume()
            device = volume.get_identifier("unix-device") if volume else None
            folder = mount.get_root().get_path()
            if device and folder and os.access(folder, os.W_OK):
                found.append((Path(device).name, mount.get_name(), Path(folder)))
        return found

    def _on_qr(self) -> None:
        shown = not self.qr.get_visible()
        self.qr.set_visible(shown)
        self.qr_button.set_label(self._(confirm.KEY_QR_HIDE if shown else confirm.KEY_QR))

    def _on_aloud(self) -> None:
        spoken = self._(confirm.KEY_SPOKEN).format(key=encryption.spoken(self.key))
        self.voice.say(spoken, self._.code)

    def _not_real(self) -> None:
        """A press that came from a program, not from the person: say what to do."""
        self.waiting.set_label(self._(confirm.NOT_REAL))
        self.waiting.set_visible(True)
        a11y.announce(self.waiting, self.waiting.get_label())

    def _focus_first(self) -> bool:
        (self.entry or self.back).grab_focus()
        return False

    def _arm(self) -> bool:
        self.waiting.set_visible(False)
        self._update()
        return False

    def _armed(self) -> bool:
        return time.monotonic() - self.shown_at >= confirm.ARM_SECONDS

    def _on_key(self, index: int) -> None:
        _ = self._
        right = {
            i: encryption.check_group(self.key, entry.get_text(), i)
            for i, entry in self.entries.items()
        }
        self.key_ok = all(right.values())
        entry = self.entries[index]
        typed = encryption.normalize(entry.get_text())
        before = self.key_note.get_label()
        if self.key_ok:
            self.key_note.set_label(_(confirm.KEY_OK))
        elif not right[index] and len(typed) >= encryption.GROUP:
            self.key_note.set_label(_(confirm.KEY_WRONG).format(n=index + 1))
        else:
            self.key_note.set_label("")
        note = self.key_note.get_label()
        # Read with the field when it has the focus again, and said once when it changes.
        a11y.describe(entry, note)
        if note and note != before:
            a11y.announce(entry, note)
        self._update()

    def ready(self) -> bool:
        if not self.summary.ready or not self._armed():
            return False
        if self.encrypted and not (self.key_ok and self.saved.get_active()):
            return False
        return not (self.understand is not None and not self.understand.get_active())

    def _update(self) -> None:
        self.install.set_sensitive(self.ready())

    def _on_install(self, *_args) -> None:
        if not self.gate.allows(self.install):
            self._not_real()
            return
        if not self.ready():
            return
        if self._stick_still_in():
            note = self._(confirm.USB_OUT).format(button=self.install.get_label())
            self._say_usb(note)
            self.waiting.set_label(note)
            self.waiting.set_visible(True)
            return
        try:
            digest = confirm.confirm(
                self.plan_path,
                self.machine,
                seen=self.seen,
                key_typed_back=self.key_ok,
                stage=self.stage,
            )
        except (confirm.NotConfirmed, confirm.plans.PlanError, confirm.machines.MachineError):
            self.problems.add(_row(self._(confirm.CHANGED), icon="dialog-warning-symbolic"))
            self.problems.set_visible(True)
            self.install.set_sensitive(False)
            self.install.set_visible(False)
            return
        key = self.key if self.encrypted else None
        self.voice.close()
        self.finish(confirm.Outcome(True, digest, key))

    def _stick_still_in(self) -> bool:
        """The stick the key went to was plugged in after the plan was made, and still is."""
        if self.usb_disk in {None, *(d.get("id") for d in self.survey.get("disks", []))}:
            return False
        try:
            now = confirm.machines.survey(self.machine.disks())
        except confirm.machines.MachineError:
            return False  # the check below says what is wrong
        return self.usb_disk in {d.get("id") for d in now["disks"]}

    def _go_back(self) -> None:
        # The key goes back too: shown once, it stays the same if the person returns.
        self.voice.close()
        self.finish(confirm.Outcome(False, recovery_key=self.key if self.encrypted else None))

    def _on_close(self, *_args) -> bool:
        self._go_back()
        return False


class ConfirmApp(Adw.Application):
    def __init__(self, args: argparse.Namespace, given: dict[str, Any]) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.args, self.given = args, given
        self.outcome = confirm.Outcome(False)
        self.done = False

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        style.install()
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def finish(self, outcome: confirm.Outcome) -> None:
        if self.done:
            return
        self.done = True
        self.outcome = outcome
        self.quit()

    def do_activate(self) -> None:
        win = self.get_active_window()
        if win is None:
            tpm = True if self.args.demo else encryption.tpm_can_seal()
            win = ConfirmWindow(
                self,
                self.args.plan,
                confirm.machine_for(self.args.demo),
                key=self.given.get("recovery_key"),
                stage=self.args.stage,
                tpm=tpm,
                finish=self.finish,
            )
        if not self.args.window:
            win.fullscreen()
        win.present()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vilna-installer-confirm")
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--window", action="store_true", help="a window, not the whole screen")
    p.add_argument("--demo", choices=("empty", "windows"), help="a synthetic computer")
    p.add_argument("--stage", choices=("alpha", "beta"), default="alpha")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)
    given: dict[str, Any] = {}
    if not sys.stdin.isatty():
        try:
            data = json.loads(sys.stdin.read() or "{}")
            given = data if isinstance(data, dict) else {}
        except ValueError:
            given = {}
    app = ConfirmApp(args, given)
    GLib.set_application_name("Sandro")
    app.run([sys.argv[0]])
    print(confirm.answer(app.outcome), flush=True)
    return 0 if app.outcome.confirmed else 1


# --- from the installer ---------------------------------------------------------------


def ask(
    parent: Gtk.Window,
    plan_path: Path,
    vault: Vault,
    on_done: Callable[[confirm.Outcome], None],
    *,
    demo: str | None = None,
    window: bool = False,
    stage: str = "alpha",
) -> None:
    """Open the Sandro screen and call ``on_done`` with its answer; the parent waits.

    A confirmed answer puts the recovery key into ``vault`` for the engine.
    """
    argv = confirm.command(plan_path, demo=demo, window=window, stage=stage)
    parent.set_sensitive(False)
    try:
        proc = Gio.Subprocess.new(
            argv, Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE
        )
    except GLib.Error as e:
        print(f"vilna-installer: the Sandro screen did not start: {e.message}", file=sys.stderr)
        parent.set_sensitive(True)
        on_done(confirm.Outcome(False))
        return
    given = {}
    if vault.peek("recovery_key"):
        given["recovery_key"] = vault.peek("recovery_key")

    def done(p: Gio.Subprocess, result: Gio.AsyncResult) -> None:
        try:
            _ok, out, _err = p.communicate_utf8_finish(result)
        except GLib.Error:
            out = ""
        outcome = confirm.parse(out or "")
        if outcome.recovery_key:
            vault.put("recovery_key", outcome.recovery_key)
        parent.set_sensitive(True)
        on_done(outcome)

    proc.communicate_utf8_async(json.dumps(given), None, done)


if __name__ == "__main__":
    sys.exit(main())
