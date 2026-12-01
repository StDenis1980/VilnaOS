# SPDX-License-Identifier: GPL-3.0-or-later
"""The conversation window: the plan on the left, chat with Gloxi on the right.

    vilna-installer-chat [--plan PATH] [--window] [--demo empty|windows]

image/docs/installer.md, sections 1–3. The plan is always visible, and the
person can change any part of it with «Change», which takes the conversation
back to that step. Passwords are typed into protected fields of this window
(``Gtk.PasswordEntry``; the Vilna Shell extension switches them to the
Latin layout), never into the chat: the plan gets ``"entered"`` and the
secret stays in this process's memory (``Secrets``) for the installation
engine.

«Check and confirm the plan» opens the Herkos confirmation screen
(``confirm_window.ask``) from this same process, so the secrets are still in
its ``Vault`` for the engine. Exit status: 0 when the person confirmed the
plan there (the installation engine, step 13, comes next), 3 for «Without
the assistant» (the classic wizard goes on with the same plan; inside
``vilna-installer`` it opens in the same program instead), 1 when the window
was closed.

A manual layout is made in the classic wizard's partition editor; the chat
offers it in a card when Gloxi saved the manual layout.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402
from vilna_mcp_installer import plan as plans  # noqa: E402

from vilna_installer import (  # noqa: E402
    a11y,
    confirm_window,
    install_window,
    layout_hint,
    start,
    style,
    summary,
)
from vilna_installer import conversation as conv  # noqa: E402
from vilna_installer.vault import Vault  # noqa: E402

APP_ID = "io.github.stdenis1980.VilnaInstaller.Chat"
EXIT_CONFIRM, EXIT_CLOSED, EXIT_WIZARD = 0, 1, 3
MIN_PASSWORD = 8
# How long after the chat grows it keeps going to its end while the layout settles.
FOLLOW_SECONDS = 0.5

CSS = """
.vilna-chat { background-color: @view_bg_color; }
.vilna-bubble { padding: 10px 14px; border-radius: 16px; }
.vilna-gloxi { background-color: alpha(@accent_bg_color, 0.12); border-top-left-radius: 4px; }
.vilna-person { background-color: @accent_bg_color; color: @accent_fg_color;
    border-bottom-right-radius: 4px; }
.vilna-who { font-size: 0.85em; opacity: 0.65; }
.vilna-card { padding: 14px; border-radius: 16px;
    border: 1px solid alpha(@view_fg_color, 0.15); background-color: @card_bg_color; }
.vilna-plan { padding: 16px; background-color: @window_bg_color; }
.vilna-steps-card { padding: 14px; border-radius: 16px; background-color: @card_bg_color; }
.vilna-step-count { font-weight: 800; }
.vilna-steps-bar trough { min-height: 4px; border-radius: 2px;
    background-color: alpha(@view_fg_color, 0.12); }
.vilna-steps-bar progress { min-height: 4px; border-radius: 2px; background-color: @vilna_gold; }
.vilna-group { font-size: 0.75em; font-weight: 800; letter-spacing: 1px; opacity: 0.6;
    margin-top: 10px; }
.vilna-step-row { padding: 5px 8px; border-radius: 10px; }
.vilna-section { font-weight: 700; }
.vilna-value { opacity: 0.75; font-size: 0.9em; }
.vilna-pending { opacity: 0.55; font-style: italic; font-size: 0.9em; }
.vilna-current { background-color: alpha(@accent_bg_color, 0.14); }
.vilna-dot { min-width: 16px; min-height: 16px; border-radius: 999px;
    border: 2px solid alpha(@view_fg_color, 0.35); }
.vilna-dot.done { background-color: @vilna_green; border-color: @vilna_green;
    color: @vilna_on_gold; }
.vilna-dot.now { background-color: @vilna_gold; border-color: @vilna_gold; }
.vilna-divider { font-size: 0.8em; font-weight: 800; letter-spacing: 2px; opacity: 0.7; }
.vilna-seed { min-width: 7px; min-height: 7px; border-radius: 999px;
    background-color: @vilna_gold; }
.vilna-seed.leaf { min-width: 12px; background-color: @vilna_orange; }
.vilna-composer { padding: 6px 6px 6px 14px; border-radius: 999px;
    background-color: @card_bg_color; border: 1px solid alpha(@view_fg_color, 0.15); }
.vilna-composer entry { background: none; box-shadow: none; outline: none; }
/* The rounded bar shows the focus itself, so the entry's square ring does not. */
.vilna-composer:focus-within { border-color: @accent_color;
    box-shadow: 0 0 0 1px @accent_color; }
/* One question, one card: each answer a row with its hint and a mark. */
.vilna-choice { padding: 10px 14px; border-radius: 12px; }
.vilna-choice-hint { font-size: 0.9em; font-weight: 400; }
.vilna-tag { font-size: 0.8em; font-weight: 700; padding: 3px 10px; border-radius: 999px; }
.vilna-tag.recommended { background-color: alpha(@vilna_green, 0.16); color: @vilna_green_text; }
.vilna-tag.erases { background-color: alpha(@vilna_red, 0.14); color: @vilna_red_text; }
.vilna-answered { opacity: 0.55; }
"""


def _once(fn):
    """For GLib.idle_add: grab_focus returns True, which would run it again forever."""

    def run() -> bool:
        fn()
        return False

    return run


# The protected fields' secrets: one vault for the conversation, the classic
# wizard and the Herkos screen of the same process (vault.py).
Secrets = Vault


def connect_wifi(ssid: str, password: str, *, demo: bool) -> bool:
    """Connect through NetworkManager; the password goes in a private file, never argv."""
    if demo:
        return bool(password)
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    fd, path = tempfile.mkstemp(dir=runtime, prefix=".vilna-wifi-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"802-11-wireless-security.psk:{password}\n")
        name = "Vilna install"
        subprocess.run(
            ["nmcli", "connection", "delete", "id", name], capture_output=True, check=False
        )
        made = subprocess.run(
            [
                "nmcli",
                "connection",
                "add",
                "type",
                "wifi",
                "con-name",
                name,
                "ifname",
                "*",
                "ssid",
                ssid,
                "wifi-sec.key-mgmt",
                "wpa-psk",
            ],
            capture_output=True,
            timeout=30,
            check=False,
        )
        if made.returncode != 0:
            return False
        up = subprocess.run(
            ["nmcli", "--wait", "30", "connection", "up", "id", name, "passwd-file", path],
            capture_output=True,
            timeout=40,
            check=False,
        )
        return up.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        Path(path).unlink(missing_ok=True)


# The plan in the person's words: the same lines in the wizard and on the Herkos screen.
describe = summary.describe


STEP_OF_SECTION = {
    "languages": "languages",
    "network": "network",
    "disk": "disk",
    "encryption": "encryption",
    "user": "user",
    "time": "time",
    "privacy": "privacy",
}
# The section of the plan each step of the conversation is about.
SECTION_OF_STEP = {
    **{step: section for section, step in STEP_OF_SECTION.items()},
    "survey": "disk",
    "old_files": "disk",
    "old_encrypted": "disk",
}

# The steps panel groups the plan as the designer's «Розмова встановлення» does.
GROUP_INTRO = "Getting to know each other"
GROUP_DISK = "Disk and files"
GROUP_YOU = "You and the system"
GROUPS = (
    (GROUP_INTRO, ("languages", "network")),
    (GROUP_DISK, ("disk", "encryption")),
    (GROUP_YOU, ("user", "time", "privacy")),
)
STEP_OF = "Step {n} of {total}"
INSTALLATION = "Installation"
CONVERSATION = "Conversation with Gloxi"  # the chat's name for the screen reader
TEXTS = (GROUP_INTRO, GROUP_DISK, GROUP_YOU, STEP_OF, INSTALLATION, CONVERSATION)
OWLS = Path(__file__).resolve().parent / "data" / "owl"


def owl_file(state: str, dark: bool) -> Path:
    """Dmytro Sizmin's Gloxi owl in one state (docs/design/owl-states/, CC-BY-SA-4.0)."""
    return OWLS / f"gloxi-owl-{state}-{'dark' if dark else 'light'}.svg"


class ChatWindow(Adw.ApplicationWindow):
    def __init__(
        self,
        app: Adw.Application,
        conversation: conv.Conversation | None,
        plan_path: Path,
        *,
        demo: bool,
        starting: Callable[[], conv.Conversation | None] | None = None,
        demo_kind: str | None = None,
    ) -> None:
        super().__init__(application=app)
        self.conversation = conversation
        self.plan_path = plan_path
        self.demo = demo
        # the synthetic computer, for the Herkos screen and the wizard too
        self.demo_kind = demo_kind or ("empty" if demo else None)
        self.secrets = Vault()
        self.confirmed: confirm_window.confirm.Outcome | None = None
        plan = plans.load(plan_path)
        code = (plan.get("ui") or {}).get("language", "en")
        self._ = start.Texts(code if code in start.CODES else "en")
        start.gtk_language(self._.code)
        _ = self._
        self.set_default_size(1280, 800)
        self.set_title(_(start.TITLE))
        self.busy = False
        self.cards: set[str] = set()
        self.choice_card: Gtk.Widget | None = None
        # The last «Change» pressed: a second press (a double click) asks nothing new.
        self.last_change: str | None = None
        talks = conversation is not None or starting is not None

        # Owl images follow the theme (dark or light drawing).
        self.owls: list[tuple[Gtk.Image, str]] = []
        manager = Adw.StyleManager.get_default()
        handler = manager.connect("notify::dark", lambda *_a: self._show_owls())
        self.connect("destroy", lambda *_a: manager.disconnect(handler))
        self.section_shown: str | None = None

        header = Adw.HeaderBar()
        self.heading = Adw.WindowTitle(title=_(start.TITLE))
        header.set_title_widget(self.heading)
        header.pack_start(style.theme_button(_))

        # The chat
        # A group with a name: a scrolled window's own name is not read (GTK 4.14).
        self.list = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            accessible_role=Gtk.AccessibleRole.GROUP,
        )
        a11y.label(self.list, _(CONVERSATION))
        self.list.set_margin_top(18)
        self.list.set_margin_bottom(18)
        self.list.set_margin_start(24)
        self.list.set_margin_end(24)
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.set_child(self.list)
        # Build15.8 (VM, 2026-11-26): after a keyboard layout switch the chat jumped
        # up and the crash report buttons were out of sight. While the chat is at its
        # end, it stays there whatever the layout does; scrolled up by hand, it stays.
        self.at_end = True
        # Build15.30 (VM, 2026-12-01): the layout itself moved the chat back while a
        # new answer grew, and that read as the person scrolling up: the chat stopped
        # at the end of the answer before. For a moment after the chat grows it goes on
        # to its end, whatever the layout does, until the person scrolls.
        self.follow_until = 0.0
        self.follow_tick = 0
        adj = self.scroll.get_vadjustment()
        adj.connect("value-changed", self._on_scrolled)
        adj.connect("notify::upper", self._keep_end)
        adj.connect("notify::page-size", self._keep_end)
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect("scroll", self._person_scrolls)
        self.scroll.add_controller(wheel)
        press = Gtk.GestureClick()
        press.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        press.connect("pressed", self._person_scrolls)
        self.scroll.get_vscrollbar().add_controller(press)
        self.scroll.connect("scroll-child", self._person_scrolls)
        self.scroll.add_css_class("vilna-chat")
        self.entry = Gtk.Entry(hexpand=True, has_frame=False, placeholder_text=_(conv.MESSAGE))
        self.entry.update_property([Gtk.AccessibleProperty.LABEL], [_(conv.MESSAGE)])
        self.entry.connect("activate", self._on_send)
        self.send = Gtk.Button(icon_name="go-up-symbolic", tooltip_text=_(conv.SEND))
        self.send.update_property([Gtk.AccessibleProperty.LABEL], [_(conv.SEND)])
        self.send.add_css_class("suggested-action")
        self.send.add_css_class("circular")
        self.send.connect("clicked", self._on_send)
        self.thinking = Gtk.Label(label=_(conv.THINKING), visible=False, xalign=0)
        self.thinking.add_css_class("vilna-pending")
        bar = Gtk.Box(spacing=8, margin_top=8, margin_bottom=16, margin_start=24, margin_end=24)
        bar.add_css_class("vilna-composer")
        # «Back» and Esc: the question before, asked again (designer's P4, item 5).
        self.back = Gtk.Button(label=_(conv.BACK), tooltip_text="Esc")
        self.back.add_css_class("flat")
        self.back.add_css_class("pill")
        self.back.connect("clicked", self._on_back)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        bar.append(self.entry)
        bar.append(self.back)
        bar.append(self.send)
        chat = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        chat.append(self.scroll)
        thinking = Gtk.Box(margin_start=24)
        thinking.append(self.thinking)
        chat.append(thinking)
        chat.append(bar)

        # The plan, as the steps of the installation (designer's P4, item 49)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, width_request=340)
        panel.set_hexpand(False)
        panel.add_css_class("vilna-plan")
        steps = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=4,
            accessible_role=Gtk.AccessibleRole.GROUP,
        )
        a11y.label(steps, _(conv.PLAN))
        steps.add_css_class("vilna-steps-card")
        top = Gtk.Box(spacing=10)
        self.owl = self._owl("waiting", 36)
        top.append(self.owl)
        self.step_count = Gtk.Label(xalign=0, hexpand=True)
        self.step_count.add_css_class("vilna-step-count")
        top.append(self.step_count)
        steps.append(top)
        self.progress = Gtk.ProgressBar(margin_top=6, margin_bottom=2)
        self.progress.add_css_class("vilna-steps-bar")
        self.progress.update_property([Gtk.AccessibleProperty.LABEL], [_(conv.PLAN)])
        steps.append(self.progress)
        self.rows: dict[str, tuple[Gtk.Box, Gtk.Label]] = {}
        self.dots: dict[str, Gtk.Box] = {}
        for group, keys in GROUPS:
            label = Gtk.Label(label=_(group).upper(), xalign=0)
            label.add_css_class("vilna-group")
            steps.append(label)
            for key in keys:
                name = conv.SECTIONS[key]
                row = Gtk.Box(spacing=10)
                row.add_css_class("vilna-step-row")
                dot = Gtk.Box(valign=Gtk.Align.START, margin_top=2)
                dot.add_css_class("vilna-dot")
                row.append(dot)
                self.dots[key] = dot
                texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
                head = Gtk.Label(label=_(name), xalign=0)
                head.add_css_class("vilna-section")
                value = Gtk.Label(xalign=0, wrap=True)
                texts.append(head)
                texts.append(value)
                row.append(texts)
                change = Gtk.Button(label=_(conv.CHANGE), valign=Gtk.Align.CENTER)
                change.add_css_class("flat")
                change.update_property(
                    [Gtk.AccessibleProperty.LABEL], [f"{_(conv.CHANGE)}: {_(name)}"]
                )
                change.connect("clicked", self._on_change, key)
                change.set_visible(talks)  # «Change» talks to Gloxi
                row.append(change)
                steps.append(row)
                self.rows[key] = (row, value)
        scroll_steps = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll_steps.set_child(steps)
        panel.append(scroll_steps)
        self.confirm = Gtk.Button(label=_(conv.CHECK_PLAN), visible=False, margin_top=8)
        self.confirm.add_css_class("vilna-go")
        self.confirm.add_css_class("pill")
        self.confirm.connect("clicked", self._on_confirm)
        panel.append(self.confirm)
        without = Gtk.Button(halign=Gtk.Align.START, margin_top=6)
        without_box = Gtk.Box(spacing=8)
        without_box.append(Gtk.Image(icon_name="edit-undo-symbolic"))
        without_box.append(Gtk.Label(label=_(start.WITHOUT)))
        without.set_child(without_box)
        without.add_css_class("flat")
        without.connect("clicked", lambda *_a: self._without())
        panel.append(without)

        body = Gtk.Box()
        body.append(panel)
        body.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        body.append(chat)
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(body)
        self.set_content(view)

        self._show_plan(plan, None)
        self._ready(False)
        self.waking: Gtk.Widget | None = None
        self.closed = False
        self.connect("close-request", self._on_close)
        if not talks:
            self._say(_(conv.NO_MODEL))
        else:
            if starting is not None:
                # Starting the tools reads Python from the USB stick while the model
                # loads from it too: seconds on a live image. The window shows first
                # and says Gloxi is waking up, so it never stops answering.
                self._show_waking()
            threading.Thread(target=self._wait_for_model, args=(starting,), daemon=True).start()
        GLib.idle_add(_once(self.entry.grab_focus))

    def _on_close(self, *_args) -> bool:
        self.closed = True
        return False

    def _ready(self, ready: bool) -> None:
        self.entry.set_sensitive(ready)
        self.send.set_sensitive(ready)
        self.back.set_sensitive(ready)

    def _wait_for_model(
        self, starting: Callable[[], conv.Conversation | None] | None = None
    ) -> None:
        """The model may still be starting (live image): say so and wait, then begin."""
        conversation = self.conversation
        if starting is not None:
            conversation = starting()
            if conversation is None:
                GLib.idle_add(self._no_model)
                return
            GLib.idle_add(self._attach, conversation)
        if conversation is None:
            return
        if not conversation.model.available():
            if starting is None:  # otherwise the window already says so
                GLib.idle_add(self._show_waking)
            if not conv.wait_ready(conversation.model, stopped=lambda: self.closed):
                GLib.idle_add(self._no_model)
                return
        GLib.idle_add(self._model_ready)

    def _attach(self, conversation: conv.Conversation) -> bool:
        self.conversation = conversation
        return False

    def _show_waking(self) -> bool:
        start.log("waiting for the model")
        self._say(self._(conv.WAKING))
        self.waking = self.list.get_last_child()
        self.thinking.set_visible(True)
        return False

    def _model_ready(self) -> bool:
        start.log("model ready")
        if self.waking is not None:
            self.list.remove(self.waking)
            self.waking = None
        self.thinking.set_visible(False)
        if self.conversation is not None:
            self._show(self.conversation.opening())
            threading.Thread(target=self.conversation.warm, daemon=True).start()
            self._ready(True)
            self.entry.grab_focus()
        return False

    def _no_model(self) -> bool:
        self._set_owl("error")
        self.thinking.set_visible(False)
        self._say(self._(conv.NO_MODEL))
        # The way on is right under the message, and the keyboard is on it.
        go_on = Gtk.Button(label=self._(start.WITHOUT), halign=Gtk.Align.START)
        go_on.add_css_class("suggested-action")
        go_on.add_css_class("pill")
        go_on.connect("clicked", lambda *_a: self._without())
        self.list.append(go_on)
        GLib.idle_add(_once(go_on.grab_focus))
        self.conversation = None
        for row, _value in self.rows.values():
            change = row.get_last_child()
            if isinstance(change, Gtk.Button):
                change.set_visible(False)
        return False

    # showing

    def _owl(self, state: str, size: int) -> Gtk.Image:
        image = Gtk.Image(valign=Gtk.Align.START, pixel_size=size)
        image.set_from_file(str(owl_file(state, Adw.StyleManager.get_default().get_dark())))
        image.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self.owls.append((image, state))
        return image

    def _show_owls(self) -> None:
        dark = Adw.StyleManager.get_default().get_dark()
        for image, state in self.owls:
            image.set_from_file(str(owl_file(state, dark)))

    def _set_owl(self, state: str) -> None:
        """The owl at the top of the steps: waiting, thinking, or something went wrong."""
        self.owls = [(i, s) for i, s in self.owls if i is not self.owl] + [(self.owl, state)]
        self._show_owls()

    def _bubble(self, text: str, mine: bool) -> None:
        label = Gtk.Label(label=text, wrap=True, xalign=0, max_width_chars=60, selectable=False)
        label.add_css_class("vilna-bubble")
        label.add_css_class("vilna-person" if mine else "vilna-gloxi")
        if mine:
            label.set_halign(Gtk.Align.END)
            self.list.append(label)
        else:
            # Gloxi speaks with the owl beside it and its name above, as in the design.
            row = Gtk.Box(spacing=10, halign=Gtk.Align.START)
            row.add_css_class("vilna-gloxi-row")
            row.append(self._owl("waiting", 28))
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            who = Gtk.Label(label="Gloxi", xalign=0)
            who.add_css_class("vilna-who")
            column.append(who)
            label.set_halign(Gtk.Align.START)
            column.append(label)
            row.append(column)
            self.list.append(row)
            # Gloxi's words appear where the focus is not: say them (the chat
            # has no live region in GTK 4).
            a11y.announce(label, text)
        GLib.idle_add(self._scroll_down)

    def _divider(self, section: str) -> None:
        """A small Petrykivka-style divider with the name of the step that begins."""
        row = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, margin_top=6, margin_bottom=2)
        row.add_css_class("vilna-divider-row")
        seeds = Gtk.Box(spacing=3, valign=Gtk.Align.CENTER)
        for leaf in (False, True, False):
            seed = Gtk.Box(valign=Gtk.Align.CENTER)
            seed.add_css_class("vilna-seed")
            if leaf:
                seed.add_css_class("leaf")
            seeds.append(seed)
        row.append(seeds)
        _ = self._
        text = f"{_(INSTALLATION)} · {_(conv.SECTIONS[section])}".upper()
        label = Gtk.Label(label=text)
        label.add_css_class("vilna-divider")
        row.append(label)
        self.list.append(row)

    def _say(self, text: str) -> None:
        self._bubble(text, False)

    def _scroll_down(self) -> bool:
        self.at_end = True
        adj = self.scroll.get_vadjustment()
        adj.set_value(adj.get_upper())
        self._follow_end()
        return False

    def _on_scrolled(self, adj) -> None:
        if time.monotonic() < self.follow_until:
            return  # the layout moving, not the person
        self.at_end = adj.get_value() >= adj.get_upper() - adj.get_page_size() - 2

    def _keep_end(self, adj, _pspec) -> None:
        if self.at_end:
            adj.set_value(adj.get_upper() - adj.get_page_size())
            self._follow_end()

    def _follow_end(self) -> None:
        """Go on to the end on the next frames too: the layout may still move the chat."""
        self.follow_until = time.monotonic() + FOLLOW_SECONDS
        if not self.follow_tick:
            self.follow_tick = self.scroll.add_tick_callback(self._on_follow_tick)

    def _on_follow_tick(self, _widget, _clock) -> bool:
        adj = self.scroll.get_vadjustment()
        end = adj.get_upper() - adj.get_page_size()
        if self.at_end and adj.get_value() < end:
            adj.set_value(end)
        if time.monotonic() < self.follow_until and self.at_end:
            return GLib.SOURCE_CONTINUE
        self.follow_tick = 0
        return GLib.SOURCE_REMOVE

    def _person_scrolls(self, *_args) -> bool:
        """The wheel, the scroll bar or a key: the person decides where the chat is."""
        self.follow_until = 0.0
        return False

    def _show(self, reply: conv.Reply) -> None:
        section = SECTION_OF_STEP.get(reply.step.key or "")
        if section and section != self.section_shown:
            self.section_shown = section
            self._divider(section)
        if reply.text:
            self._say(reply.text)
        self._show_plan(reply.plan, reply.step.key)
        self._settle_choices()
        for need in reply.needs:
            if need not in self.cards:
                self._card(need, reply.plan)
        if reply.choices:
            self._choices(reply.choices)
        GLib.idle_add(self._scroll_down)  # cards come after the bubble

    # one question, one card

    def _choices(self, choices: list[conv.Choice]) -> None:
        """The step's answers under Gloxi's question; a press answers it."""
        _ = self._
        card = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            halign=Gtk.Align.START,
            accessible_role=Gtk.AccessibleRole.GROUP,
        )
        card.add_css_class("vilna-card")
        a11y.label(card, _(conv.CHOICES))
        for choice in choices:
            button = Gtk.Button(halign=Gtk.Align.FILL)
            button.add_css_class("vilna-choice")
            row = Gtk.Box(spacing=12)
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
            title = Gtk.Label(label=choice.title, xalign=0, wrap=True, max_width_chars=48)
            title.add_css_class("vilna-section")
            texts.append(title)
            words = [choice.title]
            if choice.hint:
                hint = Gtk.Label(label=choice.hint, xalign=0, wrap=True, max_width_chars=56)
                hint.add_css_class("vilna-choice-hint")
                texts.append(hint)
                words.append(choice.hint)
            row.append(texts)
            if choice.tag:
                word = _(conv.RECOMMENDED if choice.tag == "recommended" else conv.ERASES)
                tag = Gtk.Label(label=word, valign=Gtk.Align.CENTER)
                tag.add_css_class("vilna-tag")
                tag.add_css_class(choice.tag)
                row.append(tag)
                words.append(word)
            button.set_child(row)
            button.update_property([Gtk.AccessibleProperty.LABEL], [". ".join(words)])
            button.connect("clicked", self._on_choice, choice)
            # VM check of #272 (2026-11-30): Tab reached the answers under the visible
            # part of the chat, and the chat did not follow. It does now.
            focus = Gtk.EventControllerFocus()
            focus.connect("enter", lambda c: self._bring_into_view(c.get_widget()))
            button.add_controller(focus)
            card.append(button)
        self.list.append(card)
        self.choice_card = card

    def _settle_choices(self) -> None:
        """A new turn: the earlier card is history, dimmed and no longer pressable."""
        card, self.choice_card = self.choice_card, None
        if card is not None:
            card.set_sensitive(False)
            card.add_css_class("vilna-answered")

    def _on_choice(self, button, choice: conv.Choice) -> None:
        # An answered card is history: its buttons answer nothing (a second click).
        if self.busy or self.conversation is None or not button.is_sensitive():
            return
        self.last_change = None
        # VM check of #272 (2026-11-30): the pressed button was disabled with the focus
        # on it; the focus went up the chat, the chat followed it, and the next question
        # and its card were out of sight. The message entry takes it first (Build15.11).
        self.entry.grab_focus()
        self._bubble(choice.title, True)
        self._settle_choices()
        self._turn(None, choice=choice.key)

    def _bring_into_view(self, widget: Gtk.Widget) -> None:
        """Scroll the chat just enough that the focused widget is seen."""
        self._person_scrolls()
        ok, bounds = widget.compute_bounds(self.list)
        if not ok:
            return
        adj = self.scroll.get_vadjustment()
        top, bottom = bounds.get_y(), bounds.get_y() + bounds.get_height()
        value, page = adj.get_value(), adj.get_page_size()
        if bottom > value + page:
            adj.set_value(bottom - page)
        elif top < value:
            adj.set_value(top)

    def _on_back(self, *_args) -> None:
        if self.busy or self.conversation is None or self.conversation.previous() is None:
            return
        self.last_change = None
        self._bubble(self._(conv.BACK), True)
        self._turn(None, back=True)

    def _on_key(self, _controller, keyval: int, _code: int, state) -> bool:
        m = Gdk.ModifierType
        mods = m.SHIFT_MASK | m.CONTROL_MASK | m.ALT_MASK
        if keyval != Gdk.KEY_Escape or state & mods:
            return False
        if not self.back.get_sensitive() or self.conversation is None:
            return False
        if self.conversation.previous() is None:
            return False
        self._on_back()
        return True

    def _show_plan(self, plan: dict[str, Any], step: str | None) -> None:
        survey = getattr(getattr(self.conversation, "state", None), "survey", None)
        lines = describe(plan, self._, survey)
        for key, (row, value) in self.rows.items():
            text = lines.get(key)
            value.set_label(text or self._(conv.NOT_DECIDED))
            for css, on in (("vilna-value", bool(text)), ("vilna-pending", not text)):
                (value.add_css_class if on else value.remove_css_class)(css)
            current = SECTION_OF_STEP.get(step or "") == key
            (row.add_css_class if current else row.remove_css_class)("vilna-current")
            dot = self.dots[key]
            for css, on in (("done", bool(text) and not current), ("now", current)):
                (dot.add_css_class if on else dot.remove_css_class)(css)
            mark = dot.get_first_child()
            if bool(text) and not current and mark is None:
                dot.append(Gtk.Image(icon_name="object-select-symbolic", pixel_size=12))
            elif (not text or current) and mark is not None:
                dot.remove(mark)
        decided = sum(1 for key in self.rows if lines.get(key))
        total = len(self.rows)
        keys = list(self.rows)
        now = SECTION_OF_STEP.get(step or "")
        n = keys.index(now) + 1 if now in keys else min(decided + 1, total)
        count = self._(STEP_OF).format(n=n, total=total)
        self.step_count.set_label(count)
        self.heading.set_subtitle(count)
        self.progress.set_fraction(decided / total if total else 0)
        needs = self.conversation.needs() if self.conversation else []
        self.confirm.set_visible("confirm" in needs)

    # protected fields

    def _card(self, need: str, plan: dict[str, Any]) -> None:
        _ = self._
        if need == "confirm":
            return
        if need == "partition_editor":
            self._editor_card()
            return
        if need == "crash_reports":
            self._crash_card(plan)
            return
        self.cards.add(need)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, halign=Gtk.Align.START)
        card.add_css_class("vilna-card")
        user = plan.get("user") or {}
        if need == "wifi_password":
            title = _(conv.WIFI_PASSWORD).format(name=(plan.get("network") or {}).get("wifi"))
        elif need == "user_password":
            username = user.get("username") or ""
            title = _(conv.PASSWORD).format(name=username) if username else _(conv.PASSWORD_ALONE)
        elif need == "pin":
            title = _(conv.PIN)
        else:
            title = _(conv.PASSPHRASE)
        heading = Gtk.Label(label=title, xalign=0)
        heading.add_css_class("vilna-section")
        card.append(heading)
        first = Gtk.PasswordEntry(show_peek_icon=True, width_chars=32)
        first.update_property([Gtk.AccessibleProperty.LABEL], [title])
        card.append(first)
        second = None
        if need != "wifi_password":
            second = Gtk.PasswordEntry(show_peek_icon=True, width_chars=32)
            second.set_property("placeholder-text", _(conv.REPEAT))
            second.update_property([Gtk.AccessibleProperty.LABEL], [_(conv.REPEAT)])
            card.append(second)
        # Right under the fields, at their left edge: it never moves (layout_hint.py).
        card.append(layout_hint.hint(_))
        note = Gtk.Label(label=_(conv.NOT_SEEN), xalign=0, wrap=True)
        note.add_css_class("dim-label")
        card.append(note)
        button = Gtk.Button(
            label=_(conv.CONNECT if need == "wifi_password" else conv.SAVE),
            halign=Gtk.Align.START,
        )
        button.add_css_class("suggested-action")
        card.append(button)
        button.connect("clicked", self._on_secret, need, card, first, second, note)
        first.connect("activate", lambda *_a: button.emit("clicked"))
        self.list.append(card)
        GLib.idle_add(_once(first.grab_focus))

    def _crash_card(self, plan: dict[str, Any]) -> None:
        """Crash reports: the person's own answer, three equal buttons (ADR 0018 section 3).

        Gloxi has no function for it; the answer goes into the plan from here.
        """
        _ = self._
        self.cards.add("crash_reports")
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, halign=Gtk.Align.START)
        card.add_css_class("vilna-card")
        heading = Gtk.Label(label=_(conv.CRASH_QUESTION), xalign=0, wrap=True)
        heading.add_css_class("vilna-section")
        card.append(heading)
        about = Gtk.Label(label=_(conv.CRASH_EXPLAIN), xalign=0, wrap=True, max_width_chars=60)
        card.append(about)
        chosen = (plan.get("privacy") or {}).get("crash_reports")
        for answer, (title, hint) in conv.CRASH_ANSWERS.items():
            row = Gtk.Box(spacing=12)
            # The same look for all three: no answer is suggested.
            button = Gtk.Button(label=_(title), width_request=200)
            button.update_property([Gtk.AccessibleProperty.DESCRIPTION], [_(hint)])
            if answer == chosen:
                button.update_property([Gtk.AccessibleProperty.LABEL], [f"{_(title)} ✓"])
                button.set_label(f"{_(title)} ✓")
            button.connect("clicked", self._on_crash_answer, answer, card)
            note = Gtk.Label(label=_(hint), xalign=0, wrap=True, max_width_chars=44)
            note.add_css_class("dim-label")
            row.append(button)
            row.append(note)
            card.append(row)
        what = Gtk.Expander(label=_(conv.CRASH_WHAT))
        sample = Gtk.Label(label=conv.CRASH_EXAMPLE, xalign=0, selectable=True)
        sample.add_css_class("monospace")
        what.set_child(sample)
        card.append(what)
        self.list.append(card)
        # Build15.30 (VM, 2026-12-01): the focus went to «Send automatically», and one
        # stray Enter after the time question would have answered for the person. No
        # answer is suggested (ADR 0018), so none has the focus: Tab reaches them.
        GLib.idle_add(_once(self.entry.grab_focus))

    def _on_crash_answer(self, _button, answer: str, card) -> None:
        if self.busy:
            return
        plan = plans.load(self.plan_path)
        plans.set_crash_reports(plan, answer)
        plans.save(plan, self.plan_path)
        # What the person chose shows in the chat like a message of theirs.
        self._bubble(self._(conv.CRASH_ANSWERS[answer][0]), True)
        self.list.remove(card)
        self.cards.discard("crash_reports")
        self.last_change = None
        if self.conversation is not None:
            self.conversation.answered("privacy")
        self._turn(None)

    def _editor_card(self) -> None:
        """Manual layout: the partition editor of the classic wizard, opened from the chat."""
        from vilna_installer import wizard, wizard_window

        _ = self._
        self.cards.add("partition_editor")
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, halign=Gtk.Align.START)
        card.add_css_class("vilna-card")
        heading = Gtk.Label(label=_(wizard.PROBLEM_TEXT["manual_needs_editor"]), xalign=0)
        heading.add_css_class("vilna-section")
        card.append(heading)
        button = Gtk.Button(label=_(wizard.OPEN_EDITOR), halign=Gtk.Align.START)
        button.add_css_class("suggested-action")
        card.append(button)
        self.list.append(card)

        def saved() -> None:
            self.list.remove(card)
            self.cards.discard("partition_editor")
            self.last_change = None
            self._turn(None)

        def open_editor(*_args) -> None:
            helper = wizard.Wizard(self.plan_path, wizard.machine_for(self.demo_kind))
            wizard_window.PartitionEditor(helper, _, saved).present(self)

        button.connect("clicked", open_editor)
        GLib.idle_add(_once(button.grab_focus))

    def _on_secret(self, button, need, card, first, second, note) -> None:
        _ = self._
        value = first.get_text()
        if need == "wifi_password":
            ssid = (plans.load(self.plan_path).get("network") or {}).get("wifi", "")
            self._note(note, _(conv.CONNECTING))
            button.set_sensitive(False)

            def work() -> None:
                ok = connect_wifi(ssid, value, demo=self.demo)
                GLib.idle_add(self._secret_done, need, card, note, button, ok, value)

            threading.Thread(target=work, daemon=True).start()
            return
        if need == "pin":
            if not plans.PIN_RE.match(value):
                self._note(note, _(conv.BAD_PIN))
                return
        elif len(value) < MIN_PASSWORD:
            self._note(note, _(conv.SHORT))
            return
        if second is not None and second.get_text() != value:
            self._note(note, _(conv.MISMATCH))
            return
        self._secret_done(need, card, note, button, True, value)

    def _note(self, note: Gtk.Label, text: str) -> None:
        """What went wrong with a protected field: shown under it and said aloud."""
        note.set_label(text)
        a11y.announce(note, text)

    def _secret_done(self, need, card, note, button, ok, value) -> bool:
        _ = self._
        if not ok:
            self._note(note, _(conv.CONNECT_FAILED))
            button.set_sensitive(True)
            return False
        which = {
            "wifi_password": "network",
            "user_password": "user",
            "passphrase": "passphrase",
            "pin": "pin",
        }
        self.secrets.put(which[need], value)
        plan = plans.load(self.plan_path)
        plans.mark_entered(plan, which[need])
        plans.save(plan, self.plan_path)
        # Build15.11 (VM, 2026-11-27): the focus left with the removed field went up the
        # chat, the chat followed it, and the next question and its buttons were out of
        # sight. The message entry under the chat takes it, and the chat goes to its end.
        self.entry.grab_focus()
        self.list.remove(card)
        GLib.idle_add(self._scroll_down)
        self.cards.discard(need)
        self.last_change = None
        self._turn(None, entered=which[need])
        return False

    # the conversation

    def _on_change(self, _button, key: str) -> None:
        if self.conversation is None or self.busy or self.last_change == key:
            return
        self.last_change = key
        # What the person did shows in the chat like a message of theirs.
        self._bubble(f"{self._(conv.CHANGE)}: {self._(conv.SECTIONS[key])}", True)
        self.conversation.goto(STEP_OF_SECTION[key])
        self._turn(None)

    def _on_send(self, *_args) -> None:
        text = self.entry.get_text().strip()
        if not text or self.busy or self.conversation is None:
            return
        self.entry.set_text("")
        self.last_change = None
        self._bubble(text, True)
        self._turn(text)

    def _turn(
        self,
        text: str | None,
        entered: str | None = None,
        *,
        choice: str | None = None,
        back: bool = False,
    ) -> None:
        """A message from the person, an answer pressed on the card, «Back», or None:
        go on after a protected field or «Change»."""
        if self.conversation is None:
            return
        self.busy = True
        self._set_owl("thinking")
        self.thinking.set_visible(True)
        a11y.announce(self.thinking, self.thinking.get_label())
        self.send.set_sensitive(False)
        self.back.set_sensitive(False)
        conversation = self.conversation

        live = not self.demo_kind

        def work() -> None:
            if choice is not None:
                reply = conversation.choose(choice)
            elif back:
                reply = conversation.back() or conversation.resume()
            elif text is not None:
                reply = conversation.send(text)
            else:
                reply = conversation.resume(entered)
            if live:
                start.follow_time_zone(reply.plan)
            GLib.idle_add(self._turn_done, reply)

        threading.Thread(target=work, daemon=True).start()

    def _turn_done(self, reply: conv.Reply) -> bool:
        self.busy = False
        self._set_owl("waiting")
        self.thinking.set_visible(False)
        self.send.set_sensitive(True)
        self.back.set_sensitive(True)
        self._show(reply)
        self.entry.grab_focus()
        return False

    def _without(self) -> None:
        """«Without the assistant»: the classic wizard, in the same program when it can."""
        app = self.get_application()
        if hasattr(app, "open_wizard"):
            app.open_wizard(self, self.secrets)
        else:
            self._finish(EXIT_WIZARD)

    def _on_confirm(self, *_args) -> None:
        """Step 12: the Herkos screen, a separate process; this window waits for it."""
        if self.busy:
            return
        confirm_window.ask(
            self,
            self.plan_path,
            self.secrets,
            self._confirm_done,
            demo=self.demo_kind,
            window=not self.is_fullscreen(),
        )

    def _confirm_done(self, outcome) -> None:
        if outcome.confirmed:
            # Step 13 in this same process: the secrets are still in the vault.
            self.confirmed = outcome
            install_window.start(
                self,
                self.plan_path,
                outcome,
                self.secrets,
                texts=self._,
                demo=bool(self.demo_kind),
                on_end=lambda ok: self._finish(EXIT_CONFIRM if ok else EXIT_CLOSED),
            )
            return
        # Back to the plan: the screen may have changed nothing; show it as it is.
        if self.conversation is not None:
            self.conversation.refresh()
            self._show_plan(self.conversation.plan, self.conversation.current().key)
        self.confirm.grab_focus()

    def _finish(self, code: int) -> None:
        app = self.get_application()
        if app is not None:
            app.exit_code = code  # ChatApp or the first screen's InstallerApp
            app.quit()


class ChatApp(Adw.Application):
    def __init__(self, plan_path: Path, window: bool, demo: str | None) -> None:
        super().__init__(application_id=APP_ID)
        self.plan_path, self.window, self.demo = plan_path, window, demo
        self.exit_code = EXIT_CLOSED
        self.close_tools = lambda: None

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

    def do_activate(self) -> None:
        win = self.get_active_window()
        if win is None:
            try:
                conversation, self.close_tools = conv.start_conversation(
                    self.plan_path, demo=self.demo
                )
            except conv.ToolsError as e:
                print(f"vilna-installer-chat: {e}", file=sys.stderr)
                conversation = None
            win = ChatWindow(
                self, conversation, self.plan_path, demo=bool(self.demo), demo_kind=self.demo
            )
        if not self.window:
            win.fullscreen()
        win.present()

    def do_shutdown(self) -> None:
        self.close_tools()
        Adw.Application.do_shutdown(self)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vilna-installer-chat")
    p.add_argument("--plan", type=Path, default=None, help="the plan the first screen wrote")
    p.add_argument("--window", action="store_true", help="a window, not the whole screen")
    p.add_argument("--demo", choices=("empty", "windows"), help="a synthetic computer")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)
    app = ChatApp(args.plan or start.default_plan_path(), args.window, args.demo)
    GLib.set_application_name("Vilna")
    app.run([sys.argv[0]])
    return app.exit_code


if __name__ == "__main__":
    sys.exit(main())
