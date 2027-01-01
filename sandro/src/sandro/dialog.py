# SPDX-License-Identifier: GPL-3.0-or-later
"""Sandro's confirmation window (GTK 4 + libadwaita), run as its own process.

    python -m sandro.dialog < question.json   →   prints the answer

Sandro starts this process for each question (``confirm.Dialog``), so the
window belongs to Sandro and not to Gloxi: the model can neither change its
text nor press its buttons through Gloxi. Enter presses the safest button
for the level (:func:`default_choice`); closing the window or the timeout
means "deny".

Every program of the same user can reach the window through accessibility
(AT-SPI), which Orca needs. So the allow buttons count only a real press,
from the keyboard or the pointer (``real_input``, docs/adr/0029); an AT-SPI
«click» on them does nothing. "Deny" needs no such care.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable

from sandro import real_input
from sandro.confirm import (
    agent_reason,
    agent_text,
    asked_by_agent,
    content_heading,
    content_lines,
    own_question,
    own_text,
    readable_resource,
    source_label,
    undo_note,
)
from sandro.i18n import _

_UNDO_REASON = re.compile(r"Undo action ([A-Za-z0-9_-]{1,64})")


def shown_reason(reason: object) -> str:
    """The reason as the window shows it: Sandro's own "Undo action <id>" in the
    interface language, whatever else is the model's words."""
    text = str(reason)
    m = _UNDO_REASON.fullmatch(text)
    return _("Undo an earlier change") if m else text


CONSENT_SOUND = "x-vilna-sandro-consent"


def play_consent_sound(which=shutil.which, popen=subprocess.Popen, enabled=None) -> bool:
    """The Vilna sound theme's signal that Sandro is asking (sounds/).

    Played once through libcanberra's canberra-gtk-play, which follows the
    chosen theme and its switched-off sounds; GNOME's switch for all event
    sounds is checked here because that program ignores it. Without the
    program (outside Vilna) nothing plays. Never blocks the window and
    never touches stdout, where the answer goes. Returns whether it played.
    """
    program = which("canberra-gtk-play")
    if program is None:
        return False
    try:
        on = event_sounds_on() if enabled is None else enabled()
    except Exception:  # noqa: BLE001 - a sound must never stop the question
        on = True
    if not on:
        return False
    with contextlib.suppress(OSError):
        popen(
            [program, "-i", CONSENT_SOUND, "-d", "Sandro"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    return False


def event_sounds_on() -> bool:
    from gi.repository import Gio

    source = Gio.SettingsSchemaSource.get_default()
    if source is None or source.lookup("org.gnome.desktop.sound", True) is None:
        return True
    return Gio.Settings.new("org.gnome.desktop.sound").get_boolean("event-sounds")


def translated_raises(question: dict) -> list[str]:
    """Reasons for the higher level, in the window's language.

    sandrod sends them untranslated with their message ids (``raises_i18n``);
    Sandro-lite translates them itself and sends only ``raises``.
    """
    structured = question.get("raises_i18n")
    if not isinstance(structured, list):
        return [str(r) for r in question.get("raises", [])]
    out = []
    for r in structured:
        args = {
            k: "; ".join(_(str(x)) for x in v) if isinstance(v, list) else v
            for k, v in (r.get("args") or {}).items()
        }
        try:
            out.append(_(r["msgid"]).format(**args))
        except (KeyError, IndexError, ValueError):
            out.append(str(r.get("msgid", "")))
    return out


MAX_CONTENT_LINES = 40


def content_text(question: dict) -> str | None:
    """The exact arguments of an R4 action, as the person will read them.

    The system ``sandrod`` sends them as ``content`` for every R4 question:
    "allow" there means "allow exactly this", so the text must be visible.
    """
    if "content" not in question or question["content"] is None:
        return None
    content = question["content"]
    if isinstance(content, dict):
        lines = content_lines(content)
    else:
        lines = json.dumps(content, ensure_ascii=False, indent=2).splitlines()
    if len(lines) > MAX_CONTENT_LINES:
        lines = [*lines[:MAX_CONTENT_LINES], "…"]
    return "\n".join(lines)


DIALOG_ID = "io.github.stdenis1980.Sandro.Dialog"


def application_id(env) -> str:
    """A Flatpak may only use names under its own id (Gloxi bundles Sandro-lite)."""
    flatpak = env.get("FLATPAK_ID")
    return f"{flatpak}.SandroDialog" if flatpak else DIALOG_ID


NOT_REAL = (
    "Press the button yourself, with the keyboard or the mouse: Sandro does not take presses "
    "from other programs."
)

# Enter or space on a button the window itself focused (ADR 0029).
TAB_FIRST = "Press Tab first, then Enter, or click the button with the mouse."

# R4 only: a program that made its own keyboard or mouse can press for the
# person, and the window cannot tell (docs/adr/0029).
NOT_VIRTUAL = (
    "A virtual keyboard or mouse is running ({names}). Sandro cannot tell your press from a "
    "program's, so it takes no press for this action. Close the program that made it and ask again."
)

LABELS = {
    "once": "Allow once",
    "session": "Allow while in use (until 30 min idle)",
    "always": "Always allow",
}  # translated when shown

# A "yes" to a folder is kept (folders.json), so the button must not say "once"
# (#1030).
FOLDER_ALLOW = "Allow this folder"
FOLDER_KEPT = "Gloxi keeps this access after a restart."


def asks_folder(question: dict) -> bool:
    return (question.get("tool"), question.get("operation")) == (
        "org.vilna.mcp.files",
        "allow_folder",
    )


def choice_label(question: dict, choice: str) -> str:
    """The words on an allow button (in English; translated when shown)."""
    return FOLDER_ALLOW if choice == "once" and asks_folder(question) else LABELS[choice]


# Titles the system sandrod sends already filled in, in English (#1032).
FILLED_TITLES = {
    "allow_folder": ("Let Gloxi work in the folder {folder}", "folder"),
    "enable": ("Let Gloxi use this program: {program}", "program"),
}


def title_text(question: dict) -> str:
    """Gloxi's question in the person's language."""
    summary = str(question.get("summary", ""))
    template, name = FILLED_TITLES.get(str(question.get("operation", "")), ("", ""))
    start = template.partition("{")[0]
    if start and summary.startswith(start):
        return _(template).format(**{name: summary[len(start) :]})
    return _(summary)


# The level as a chip: text and colour together (brief, scheme 10.6).
RISK_LABELS = {
    "R0": "No questions",
    "R1": "Only reads your data",
    "R2": "A change you can undo",
    "R3": "Hard to undo",
    "R4": "You cannot undo this",
}  # translated when shown

# A shape for each level, so the chip reads without colour: the Sandro shield
# with no, one, two or three dots, and a full shield for R4. The Vilna icons
# (docs/design/icons/system), shipped in data/icons/hicolor (style.icon_dir).
RISK_ICONS = {
    "R0": "vilna-risk-0-symbolic",
    "R1": "vilna-risk-1-symbolic",
    "R2": "vilna-risk-2-symbolic",
    "R3": "vilna-risk-3-symbolic",
    "R4": "vilna-risk-4-symbolic",
}


def risk_level(question: dict) -> str:
    """The level as shown; anything unknown is shown as the strictest, R4."""
    level = str(question.get("level", "")).strip().upper()
    return level if level in RISK_LABELS else "R4"


def risk_label(question: dict) -> str:
    """The chip's words, which must not contradict the line about undoing.

    An R4 change that can be undone (a return of the system to a saved state)
    is R4 because it is big, not because it is lost: the chip said "cannot be
    undone" above "Can be undone." (laptop, 2026-11-26). The same for R3: a
    file change raised by untrusted content read "hard to undo" above "Can be
    undone." (laptop, 2026-12-28)."""
    level = risk_level(question)
    if level == "R4" and question.get("undoable"):
        return _("Big change, you can undo it")
    if level == "R3" and question.get("undoable"):
        return _("Take care, you can undo it")
    return _(RISK_LABELS[level])


def suspicious(question: dict) -> bool:
    """Untrusted content took part in this request (Keros, brief scheme 10.7)."""
    return bool(question.get("taint_sources"))


def shown_choices(question: dict) -> list[str]:
    """The allow buttons, in order. "Deny" is always there.

    Sandro already limits the choices by level; the window may only narrow
    them further: with suspicious content or at R4 only "Allow once" stays,
    so a single click never grants more than this one action. "Always allow"
    is offered only up to R2.
    """
    choices = [c for c in question.get("choices", []) if c in LABELS]
    if suspicious(question) or risk_level(question) == "R4":
        choices = [c for c in choices if c == "once"]
    if risk_level(question) not in ("R0", "R1", "R2"):
        choices = [c for c in choices if c != "always"]
    return choices


def default_choice(question: dict) -> str:
    """The button Enter presses: the safest one for the level (design wave 2).

    Up to R2 the change can be undone, so Enter allows it once; from R3, with
    suspicious content or without "Allow once" Enter denies. The irreversible
    allow button of R4 is never the default.
    """
    if (
        risk_level(question) in ("R0", "R1", "R2")
        and not suspicious(question)
        and "once" in shown_choices(question)
    ):
        return "once"
    return "deny"


def needs_acknowledgement(question: dict) -> bool:
    """R4: "allow" stays off until the person ticks that they read the plan."""
    return risk_level(question) == "R4"


# The window appears on its own, maybe under a click or a key already on the
# way. So a press counts only after this pause.
SETTLE_SECONDS = 0.6

# Held together with another key, so not a sign of typing (Shift+Tab).
_MODIFIERS = ("Shift_", "Control_", "Alt_", "Meta_", "Super_", "ISO_Level")


class Settle:
    """Has the person had time to see the window?

    The pause starts again each time the window gets the keyboard, and while
    keys of ordinary typing keep arriving: somebody writing elsewhere neither
    allows nor denies by a stray Enter or space. The pointer on "Deny" and
    closing the window work at once.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.restart()

    def restart(self) -> None:
        self.since = self.clock()

    def ready(self) -> bool:
        return self.clock() - self.since >= SETTLE_SECONDS

    def swallows(self, keyname: str | None) -> bool:
        """A key arrived: must the window drop it?"""
        name = keyname or ""
        if name in real_input.PRESS_KEYS:
            if self.ready():
                return False
            self.restart()
            return True
        if name not in real_input.FOCUS_KEYS and not name.startswith(_MODIFIERS):
            self.restart()
        return False


class SettledInput(real_input.RealInput):
    """Real presses, minus those made before the window had settled."""

    def __init__(self, settle: Settle) -> None:
        super().__init__(settle.clock)
        self.settle = settle
        self._early: set[int] = set()
        self._unfocused: set[int] = set()

    def key_pressed(self, target: object, keyname: str | None) -> None:
        if keyname in real_input.PRESS_KEYS and not self._focus_ours.get(id(target), False):
            self._unfocused.add(id(target))
        else:
            self._unfocused.discard(id(target))
        super().key_pressed(target, keyname)

    def needs_tab(self, target: object) -> bool:
        """Was it the person's Enter on a focus they did not move? Asked once."""
        if id(target) in self._unfocused:
            self._unfocused.discard(id(target))
            return True
        return False

    def pointer_pressed(self, target: object) -> None:
        if self.settle.ready():
            self._early.discard(id(target))
            super().pointer_pressed(target)
        else:
            self._early.add(id(target))
            self._pressed.pop(id(target), None)

    def was_early(self, target: object) -> bool:
        """Was the last pointer press on ``target`` too early? Asked once."""
        if id(target) in self._early:
            self._early.discard(id(target))
            return True
        return False


def spoken_facts(lines: list[str]) -> str:
    """The window's description for a screen reader. The question is in its name,
    so it is not said again here."""
    return ". ".join(part.strip().rstrip(".") for part in lines if part.strip()) + "."


def main() -> int:
    try:
        question = json.loads(sys.stdin.read())
    except ValueError:
        print("failed")
        return 1
    if not isinstance(question, dict):
        print("failed")
        return 1
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, GLib, Gtk, Pango

    from sandro import style, virtual_input
    from sandro.risk_chip import risk_chip

    # Until the person answers: a window that never showed is no "no" of
    # theirs (VM check 2026-11-24: it was logged as denied_user).
    answer = ["failed"]
    from gi.repository import Gio

    # One window per question: never ask the bus for a name (NON_UNIQUE).
    # The id must still sit under the app's own id inside a Flatpak.
    app = Adw.Application(
        application_id=application_id(os.environ),
        flags=Gio.ApplicationFlags.NON_UNIQUE,
    )

    def finish(value: str) -> None:
        answer[0] = value
        app.quit()

    def narrow(label: Gtk.Label) -> Gtk.Label:
        # Long paths and lines wrap anywhere instead of widening the window.
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_max_width_chars(60)
        return label

    def text(value: str, *classes: str, selectable: bool = False) -> Gtk.Label:
        label = Gtk.Label(label=value, xalign=0, wrap=True, selectable=selectable)
        for c in classes:
            label.add_css_class(c)
        return label

    def build(app: Adw.Application) -> None:
        style.install()
        level = risk_level(question)
        # A dialog to the screen reader: Orca reads the question when the window
        # opens, not only the button that has the focus.
        own = own_question(str(question.get("tool", ""))) or question.get("own_undo") is True
        agent = not own and asked_by_agent(str(question.get("summary", "")), question.get("agent"))
        asked = (
            own_text(str(question.get("summary", "")))
            if own
            else agent_text(str(question.get("summary", "")))
            if agent
            else title_text(question)
        )
        # The question is in the window's name, which a screen reader says
        # when the window gets the focus.
        win = Adw.Window(
            application=app,
            title=f"{_('Sandro: permission')}. {asked}",
            modal=True,
            accessible_role=Gtk.AccessibleRole.ALERT_DIALOG,
        )
        win.set_default_size(480, -1)
        win.connect("close-request", lambda *_: finish("deny") or False)
        settle = Settle()
        gate = SettledInput(settle)
        early_keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        early_keys.connect(
            "key-pressed",
            lambda _c, keyval, _code, _state: settle.swallows(Gdk.keyval_name(keyval)),
        )
        win.add_controller(early_keys)
        win.connect("map", lambda *_: settle.restart())
        win.connect("notify::is-active", lambda w, _p: w.is_active() and settle.restart())
        real_input.watch_window(win, gate)

        def escape(_c, keyval, _code, _state) -> bool:
            if Gdk.keyval_name(keyval) != "Escape":
                return False
            finish("deny")  # "no", like closing the window
            return True

        no_keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        no_keys.connect("key-pressed", escape)
        win.add_controller(no_keys)
        virtual = virtual_input.devices() if level == "R4" else []

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.add_css_class("vilna-sheet")
        box.add_css_class(level.lower())
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(inner, f"set_margin_{side}")(20)
        box.append(inner)

        # 1. Who asks.  2. What and how risky: the chip has text, not only colour.
        who = Gtk.Box(spacing=6)
        mark = Gtk.Image.new_from_icon_name("sandro-symbolic")  # Dmytro Sizmin's sign
        mark.set_pixel_size(16)
        mark.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)  # the words say it
        who.append(mark)
        who.append(
            text(
                _("Sandro asks for your permission")
                if own or agent
                else _("Gloxi asks for permission"),
                "vilna-requester",
            )
        )
        inner.append(who)
        head = Gtk.Box(spacing=10)
        title = text(asked, "title-3")
        title.set_hexpand(True)
        head.append(title)
        chip = risk_chip(level, risk_label(question))
        chip.set_valign(Gtk.Align.START)
        head.append(chip)
        inner.append(head)

        # 3. Why: the model's words, shown as such.
        why = (
            agent_reason(question.get("reason", ""))
            if agent
            else (_("Reason: ") if own else _("Why, as Gloxi says: "))
            + shown_reason(
                _(str(question.get("reason", ""))) if own else question.get("reason", "")
            )
        )
        inner.append(narrow(text(why, selectable=True)))

        # 4. What changes and whether it can be undone.
        facts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        facts.add_css_class("vilna-facts")
        resources = question.get("resources") or []
        if resources:
            listing = "\n".join(f"• {readable_resource(str(r))}" for r in resources[:10])
            if len(resources) > 10:
                listing += "\n" + _("… and {n} more").format(n=len(resources) - 10)
            facts.append(narrow(text(listing, selectable=True)))
        notes = undo_note(level, question.get("undoable"))
        riskier = _("Take care: {why}.")
        notes += [riskier.format(why=w) for w in translated_raises(question)]
        if asks_folder(question):
            notes.insert(0, _(FOLDER_KEPT))
        facts.append(text("\n".join(notes), "dim-label"))
        content = content_text(question)
        if content is not None:
            facts.append(text(content_heading(question.get("content")), "heading"))
            facts.append(narrow(text(content, "monospace", selectable=True)))
        win.update_property(
            [Gtk.AccessibleProperty.DESCRIPTION],
            [
                spoken_facts(
                    [
                        why,
                        *(readable_resource(str(r)) for r in resources[:10]),
                        *notes,
                        *(content or "").splitlines(),
                    ],
                )
            ],
        )
        # Many files or a long list of arguments must not push the buttons off the
        # screen: the facts scroll, the answer stays in view.
        scroller = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True,
            max_content_height=320,
        )
        scroller.set_child(facts)
        inner.append(scroller)

        # 5. Suspicious content (Keros): its own block, noticeable, no panic.
        if suspicious(question):
            warning = Gtk.Box(spacing=10)
            warning.add_css_class("vilna-warning")
            icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
            icon.set_valign(Gtk.Align.START)
            warning.append(icon)
            words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            words.append(text(_("Suspicious content"), "title"))
            sources = ", ".join(source_label(str(s)) for s in question["taint_sources"])
            words.append(
                narrow(
                    text(
                        _(
                            "This request contains text from {src}. "
                            "It may be trying to steer Gloxi."
                        ).format(src=sources)
                    )
                )
            )
            words.append(text(_("Allow only if you asked for this yourself.")))
            warning.append(words)
            inner.append(warning)

        # 6. Buttons: Enter presses the safest one for the level (default_choice).
        allow_buttons: list[Gtk.Button] = []
        not_real = text(_(NOT_REAL), "dim-label")
        not_real.set_visible(False)
        if virtual:
            names = ", ".join(sorted(set(virtual))[:3])
            not_real.set_label(_(NOT_VIRTUAL).format(names=names))
            not_real.set_visible(True)

        def say_why_not(label: Gtk.Label) -> bool:
            # From the window: a label's own announce() reached no screen reader.
            # Without a session bus GTK segfaults here, and there is no reader.
            if os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
                priority = Gtk.AccessibleAnnouncementPriority.HIGH
                label.get_root().announce(label.get_label(), priority)
            return False  # once

        def allow(button: Gtk.Button, choice: str) -> None:
            # Too soon to have been read: nothing happens, the next press counts.
            if gate.was_early(button):
                return
            # A press sent by a program over AT-SPI is not the person's answer.
            if not virtual and gate.allows(button):
                finish(choice)
            else:
                if not virtual and gate.needs_tab(button):
                    not_real.set_label(_(TAB_FIRST))
                elif not virtual:
                    not_real.set_label(_(NOT_REAL))
                not_real.set_visible(True)
                if hasattr(not_real, "announce"):  # GTK 4.14+
                    # A moment later: the label has just been shown and is not
                    # in the accessibility tree yet, and Orca said nothing.
                    GLib.timeout_add(200, say_why_not, not_real)

        default = deny = Gtk.Button(label=_("Deny"))
        if needs_acknowledgement(question):
            ack = Gtk.CheckButton(label=_("I have read what will be done"))
            ack.connect(
                "toggled",
                lambda b: [x.set_sensitive(b.get_active() and not virtual) for x in allow_buttons],
            )
            inner.append(ack)
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        deny.connect("clicked", lambda *_: finish("deny"))
        buttons.append(deny)
        for choice in shown_choices(question):
            b = Gtk.Button(label=_(choice_label(question, choice)))
            b.connect("clicked", lambda b, c=choice: allow(b, c))
            real_input.guard(b, gate)
            if choice == default_choice(question):
                default = b
            if level == "R4":
                b.add_css_class("vilna-danger")
            if needs_acknowledgement(question) or virtual:
                b.set_sensitive(False)
            allow_buttons.append(b)
            buttons.append(b)
        inner.append(not_real)
        inner.append(buttons)

        win.set_content(box)
        default.add_css_class("suggested-action")
        win.set_default_widget(default)
        # Over another program's focus (the Gloxi panel is the Shell) Orca may
        # say only the button that has the focus, not the window it is in: the
        # question goes with that button too (#1115).
        default.update_property(
            [Gtk.AccessibleProperty.DESCRIPTION],
            [
                spoken_facts(
                    [
                        asked,
                        *(readable_resource(str(r)) for r in resources[:10]),
                        *notes,
                        *(content or "").splitlines(),
                    ]
                )
            ],
        )
        default.grab_focus()
        win.present()
        play_consent_sound()

    app.connect("activate", build)
    app.run([])
    print(answer[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
