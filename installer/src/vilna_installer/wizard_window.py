# SPDX-License-Identifier: GPL-3.0-or-later
"""The classic wizard on the screen (GTK 4 + libadwaita), without the assistant.

    vilna-installer-wizard [--plan PATH] [--window] [--demo empty|windows]

The steps on the left, one step on the right, «Back» and «Next» below.
It writes the same plan as the conversation (``wizard.Wizard``), needs no
model, and works with a keyboard and a screen reader alone: every control
has an accessible name, a new step and every error are announced.

Text that came from outside (disk models, partition labels, Wi-Fi names)
is shown as plain text, never as markup.

Exit status: 0 when the person pressed «Check and confirm the plan» (the
Sandro confirmation screen comes next), 1 when the window was closed.
"""

from __future__ import annotations

import argparse
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, GObject, Gtk  # noqa: E402
from vilna_mcp_installer import machine as machines  # noqa: E402
from vilna_mcp_installer import plan as plans  # noqa: E402

from vilna_installer import (  # noqa: E402
    a11y,
    chat,
    confirm_window,
    install_window,
    layout_hint,
    precheck,
    start,
    style,
)
from vilna_installer import conversation as conv  # noqa: E402
from vilna_installer import wizard as wiz  # noqa: E402
from vilna_installer.vault import Vault  # noqa: E402

APP_ID = "io.github.stdenis1980.VilnaInstaller.Wizard"
EXIT_CONFIRM, EXIT_CLOSED = 0, 1
USES = (None, "efi", "system", "home", "swap")

CSS = """
.vilna-steps { padding: 12px; background-color: @window_bg_color; }
.vilna-step { padding: 8px 12px; border-radius: 10px; }
.vilna-step-current { background-color: alpha(@accent_bg_color, 0.15); font-weight: 700; }
.vilna-step-title { font-weight: 800; font-size: 17pt; }
.vilna-error { color: @vilna_red_text; font-weight: 700; }
"""


def _once(fn: Callable[[], Any]) -> Callable[[], bool]:
    def run() -> bool:
        fn()
        return False

    return run


announce = a11y.announce


def plain_row(cls=Adw.ActionRow, **kwargs: Any) -> Adw.PreferencesRow:
    """A row whose title and subtitle are never read as Pango markup.

    The screen reader reads its subtitle too (``a11y.follow_subtitle``).
    """
    row = cls(**kwargs)
    row.set_use_markup(False)
    if isinstance(row, Adw.ActionRow):
        a11y.follow_subtitle(row)
    return row


def radio_group() -> Gtk.CheckButton:
    """A group leader never shown: a set of one choice still looks and reads as radio."""
    return Gtk.CheckButton()


def radio_row(
    title: str, subtitle: str | None, group: Gtk.CheckButton
) -> tuple[Adw.ActionRow, Gtk.CheckButton]:
    row = plain_row(title=title)
    if subtitle:
        row.set_subtitle(subtitle)
    check = a11y.radio(group, valign=Gtk.Align.CENTER)
    row.add_prefix(check)
    row.set_activatable_widget(check)
    a11y.label(check, title)
    # The subtitle is what the choice means («erases Windows»): read it with
    # the button, also when it changes.
    a11y.follow_subtitle(row, check)
    # One stop per choice, on the radio button, which says its role and state:
    # a focusable row too meant two Tab stops, and the row read neither.
    row.set_focusable(False)
    return row, check


def password_rows(title: str, repeat: str) -> tuple[Adw.PasswordEntryRow, Adw.PasswordEntryRow]:
    first = Adw.PasswordEntryRow(title=title)
    second = Adw.PasswordEntryRow(title=repeat)
    return first, second


class HintRow(Gtk.ListBoxRow):
    """A row that is no stop of its own: Tab goes on through it to the next row.

    A list stops at a row that takes no focus: in the VM (Build12.26) Tab went
    from the passphrase rows to «Back», past «Not encrypted» under the hint.
    """

    __gtype_name__ = "VilnaHintRow"

    def do_focus(self, direction: Gtk.DirectionType) -> bool:
        back = direction in (Gtk.DirectionType.TAB_BACKWARD, Gtk.DirectionType.UP)
        row = self.get_prev_sibling() if back else self.get_next_sibling()
        while row is not None:
            if row.get_visible() and row.child_focus(direction):
                return True
            row = row.get_prev_sibling() if back else row.get_next_sibling()
        return False


def hint_row(texts: Callable[[str], str], under: Gtk.Widget) -> Gtk.ListBoxRow:
    """The keyboard layout right under a password row, at its left edge (layout_hint.py).

    A row of the same list, so it stays where it is while the person types;
    shown and hidden with the row it is under. Tab goes on past it (``HintRow``).
    """
    row = HintRow(activatable=False, selectable=False, focusable=False)
    hint = layout_hint.hint(texts)
    hint.set_margin_start(12)
    hint.set_margin_top(4)
    hint.set_margin_bottom(4)
    row.set_child(hint)
    row.add_css_class("vilna-layout-hint-row")
    under.bind_property("visible", row, "visible", GObject.BindingFlags.SYNC_CREATE)
    return row


def _group(title: str = "", description: str = "") -> Adw.PreferencesGroup:
    group = Adw.PreferencesGroup(title=title)
    if description:
        group.set_description(description)
    return group


class PartitionEditor(Adw.Dialog):
    """Manual layout: what each partition of the disk is for, and new partitions."""

    def __init__(
        self,
        wizard: wiz.Wizard,
        texts: start.Texts,
        on_saved: Callable[[], None],
    ) -> None:
        _ = texts
        super().__init__(title=_(wiz.EDITOR_TITLE), content_width=640, content_height=640)
        self.wizard, self._, self.on_saved = wizard, texts, on_saved
        self.disk = wizard.target() or {}
        self.rows = wiz.editor_rows(wizard.plan, self.disk)

        header = Adw.HeaderBar()
        suggest = Gtk.Button(label=_(wiz.SUGGEST))
        suggest.connect("clicked", self._on_suggest)
        header.pack_start(suggest)
        save = Gtk.Button(label=_(conv.SAVE))
        save.add_css_class("suggested-action")
        save.connect("clicked", self._on_save)
        header.pack_end(save)
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        self.page = Adw.PreferencesPage()
        self.error = Gtk.Label(
            xalign=0, wrap=True, visible=False, accessible_role=Gtk.AccessibleRole.ALERT
        )
        self.error.add_css_class("vilna-error")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.page)
        err = Gtk.Box(margin_start=24, margin_end=24, margin_bottom=12)
        err.append(self.error)
        box.append(err)
        view.set_content(box)
        self.set_child(view)
        self._fill()

    def _uses(self, with_none: bool) -> Gtk.StringList:
        _ = self._
        uses = USES if with_none else USES[1:]
        return Gtk.StringList.new([_(wiz.USE_TEXT[u]) for u in uses])

    def _fill(self) -> None:
        _ = self._
        for group in getattr(self, "_groups", []):
            self.page.remove(group)
        lead = _group(wiz.disk_title(self.disk, _) if self.disk else "", _(wiz.EDITOR_LEAD))
        existing = _group(_(wiz.EXISTING))
        parts = {p["id"]: p for p in self.disk.get("partitions", [])}
        new = _group(_(wiz.NEW_PARTITIONS))
        free = self.disk.get("largest_free", 0)
        new.set_description(
            wiz.no_table(self.disk, _) or _(wiz.FREE).format(size=wiz.size_text(free, _))
        )
        add = Gtk.Button(label=_(wiz.ADD_PARTITION), valign=Gtk.Align.CENTER)
        add.add_css_class("flat")
        add.connect("clicked", self._on_add)
        add.set_sensitive(wiz.no_table(self.disk, _) is None)
        new.set_header_suffix(add)
        number = 0
        for row in self.rows:
            if row.partition is not None:
                self._existing_row(existing, row, parts.get(row.partition, {}))
            else:
                number += 1
                self._new_rows(new, row, number)
        self._groups = [lead, existing, new] if parts else [lead, new]
        for group in self._groups:
            self.page.add(group)

    def _existing_row(self, group, row: wiz.EditorRow, part: dict[str, Any]) -> None:
        _ = self._
        title = wiz.partition_title(part, _)
        combo = plain_row(Adw.ComboRow, title=title, model=self._uses(True))
        combo.set_selected(USES.index(row.use))
        fmt = Adw.SwitchRow(title=_(wiz.FORMAT), active=row.format)
        a11y.label(fmt, f"{_(wiz.FORMAT)}: {title}")

        def sync(*_args: Any) -> None:
            row.use = USES[combo.get_selected()]
            forced = row.use in ("system", "swap")
            if forced:
                fmt.set_active(True)
            fmt.set_visible(row.use is not None)
            fmt.set_sensitive(not forced)
            row.format = fmt.get_active() if row.use is not None else False

        combo.connect("notify::selected", sync)
        fmt.connect("notify::active", sync)
        sync()
        group.add(combo)
        group.add(fmt)

    def _new_rows(self, group, row: wiz.EditorRow, number: int = 1) -> None:
        _ = self._
        # Several new partitions look alike: the screen reader says which one.
        which = _(wiz.NEW_PARTITION).format(n=number)
        combo = Adw.ComboRow(title=_(wiz.USE), model=self._uses(False))
        combo.set_selected(USES.index(row.use) - 1 if row.use else 1)
        a11y.label(combo, f"{which}: {_(wiz.USE)}")
        top = max(self.disk.get("size", 0) // wiz.GiB, 1)
        # A spin button of its own: Adw.SpinRow reads as its number («0.5»), not its title.
        size_row = plain_row(title=_(wiz.SIZE_GIB))
        spin = Gtk.SpinButton.new_with_range(0.5, top, 1)
        spin.set_valign(Gtk.Align.CENTER)
        spin.set_digits(1)
        spin.set_value(round(row.size / wiz.GiB, 1))
        size_row.add_suffix(spin)
        size_row.set_activatable_widget(spin)
        a11y.label(spin, f"{which}: {_(wiz.SIZE_GIB)}")
        remove = Gtk.Button(icon_name="list-remove-symbolic", valign=Gtk.Align.CENTER)
        remove.add_css_class("flat")
        remove.set_tooltip_text(_(wiz.REMOVE))
        a11y.label(remove, f"{_(wiz.REMOVE)}: {which}")
        combo.add_suffix(remove)

        def sync(*_args: Any) -> None:
            row.use = USES[combo.get_selected() + 1]
            row.size = int(spin.get_value() * wiz.GiB)

        combo.connect("notify::selected", sync)
        spin.connect("notify::value", sync)
        remove.connect("clicked", self._on_remove, row)
        sync()
        group.add(combo)
        group.add(size_row)

    def _on_add(self, _button: Gtk.Button) -> None:
        self.rows.append(wiz.new_row(self.rows))
        self._fill()

    def _on_remove(self, _button: Gtk.Button, row: wiz.EditorRow) -> None:
        self.rows.remove(row)
        self._fill()

    def _on_suggest(self, _button: Gtk.Button) -> None:
        self.rows = wiz.editor_suggest(self.disk)
        self._fill()
        problem = wiz.editor_problem(self.rows)
        if problem:
            self._show_error(self._(problem))
        else:
            self.error.set_visible(False)

    def _show_error(self, text: str) -> None:
        self.error.set_label(text)
        self.error.set_visible(True)
        announce(self.error, text)

    def _on_save(self, _button: Gtk.Button) -> None:
        _ = self._
        error = self.wizard.set_partitions(self.rows)
        if error:
            self._show_error(_(error))
            return
        problems = [
            p
            for p in self.wizard.report()["problems"]
            if p["field"].startswith("disk.partitions") or p["code"] == "not_enough_space"
        ]
        if problems:
            self._show_error("\n".join(dict.fromkeys(wiz.problem_text(p, _) for p in problems)))
            return
        self.close()
        self.on_saved()


class WizardWindow(Adw.ApplicationWindow):
    def __init__(
        self,
        app: Adw.Application,
        plan_path: Path,
        machine: machines.Machine,
        *,
        secrets: Vault | None = None,
        demo: str | None = None,
    ) -> None:
        super().__init__(application=app)
        self.wizard = wiz.Wizard(plan_path, machine)
        self.secrets = secrets if secrets is not None else Vault()
        self.demo = demo  # the synthetic computer, for the Sandro screen too
        self.confirmed: confirm_window.confirm.Outcome | None = None
        code = (self.wizard.plan.get("ui") or {}).get("language", "en")
        self._ = start.Texts(code if code in start.CODES else "en")
        start.gtk_language(self._.code)
        _ = self._
        self.set_default_size(1280, 800)
        self.set_title(_(start.TITLE))
        self.commit: Callable[[], str | None] = lambda: None
        self.key = ""

        header = Adw.HeaderBar()
        header.set_title_widget(Gtk.Label(label=_(start.TITLE)))
        header.pack_start(style.theme_button(_))

        self.steps = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.steps.add_css_class("navigation-sidebar")
        self.steps.update_property([Gtk.AccessibleProperty.LABEL], [_(conv.PLAN)])
        self.step_rows: dict[str, tuple[Gtk.ListBoxRow, Gtk.Image]] = {}
        for key in wiz.STEPS:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(spacing=10)
            box.add_css_class("vilna-step")
            done = Gtk.Image(icon_name="object-select-symbolic")
            box.append(done)
            box.append(Gtk.Label(label=_(wiz.section_title(key)), xalign=0))
            row.set_child(box)
            row.key = key
            self.steps.append(row)
            self.step_rows[key] = (row, done)
        self.steps.connect("row-activated", lambda _l, row: self.go(row.key, strict=False))
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=260)
        side.add_css_class("vilna-steps")
        side.append(self.steps)

        self.title = Gtk.Label(
            xalign=0,
            margin_start=24,
            margin_top=18,
            margin_end=24,
            accessible_role=Gtk.AccessibleRole.HEADING,
        )
        self.title.add_css_class("vilna-step-title")
        self.holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        self.error = Gtk.Label(
            xalign=0, wrap=True, visible=False, accessible_role=Gtk.AccessibleRole.ALERT
        )
        self.error.add_css_class("vilna-error")
        self.back = Gtk.Button(label=_(wiz.BACK))
        self.back.add_css_class("pill")
        self.back.connect("clicked", lambda _b: self.step(-1))
        self.next = Gtk.Button(label=_(wiz.NEXT))
        self.next.add_css_class("pill")
        self.next.add_css_class("suggested-action")
        self.next.connect("clicked", lambda _b: self.step(+1))
        bar = Gtk.Box(spacing=10, margin_start=24, margin_end=24, margin_top=8, margin_bottom=18)
        holder = Gtk.Box(hexpand=True)
        holder.append(self.error)
        bar.append(holder)
        bar.append(self.back)
        bar.append(self.next)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        content.append(self.title)
        content.append(self.holder)
        content.append(bar)

        body = Gtk.Box()
        body.append(side)
        body.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        body.append(content)
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(body)
        self.set_content(view)
        self.set_default_widget(self.next)
        self.go(self.wizard.first_open(), strict=False)

    # moving between steps

    def step(self, delta: int) -> None:
        i = wiz.STEPS.index(self.key)
        if delta > 0 and self.key == "summary":
            self._finish()
            return
        target = wiz.STEPS[max(0, min(len(wiz.STEPS) - 1, i + delta))]
        self.go(target, strict=delta > 0)

    def go(self, key: str, *, strict: bool) -> None:
        """Save the step shown, then show ``key``; with ``strict`` an error keeps it here."""
        error = self.commit() if self.key else None
        if error and strict:
            self._show_error(self._(error))
            return
        self.key = key
        self.wizard.seen.add(key)
        _ = self._
        self.error.set_visible(False)
        child = self.holder.get_first_child()
        if child is not None:
            self.holder.remove(child)
        self.focus_first = None  # a page may name the widget that gets the focus
        page, self.commit = getattr(self, f"_page_{key}")()
        page.set_vexpand(True)
        self.holder.append(page)
        number = wiz.STEPS.index(key) + 1
        heading = _(wiz.section_title(key))
        self.title.set_label(heading)
        self.back.set_sensitive(number > 1)
        self.next.set_label(_(conv.CHECK_PLAN) if key == "summary" else _(wiz.NEXT))
        (self.next.add_css_class if key == "summary" else self.next.remove_css_class)("vilna-go")
        self._mark_steps()
        announce(
            self.title,
            _(wiz.STEP_OF).format(number=number, count=len(wiz.STEPS), title=heading),
        )
        target = self.focus_first

        def focus_page() -> None:
            if target is not None and target.get_mapped() and target.grab_focus():
                return
            page.child_focus(Gtk.DirectionType.TAB_FORWARD)

        GLib.idle_add(_once(focus_page))

    def _mark_steps(self) -> None:
        for key, (row, done) in self.step_rows.items():
            current = key == self.key
            box = row.get_child()
            (box.add_css_class if current else box.remove_css_class)("vilna-step-current")
            finished = key != "summary" and self.wizard.done(key)
            done.set_opacity(1.0 if finished else 0.0)
            name = self._(wiz.section_title(key))
            if current:  # the highlight in words: «Step 3 of 9: Disk»
                name = self._(wiz.STEP_OF).format(
                    number=wiz.STEPS.index(key) + 1, count=len(wiz.STEPS), title=name
                )
            a11y.label(row, name + (" ✓" if finished else ""))

    def _show_error(self, text: str) -> None:
        self.error.set_label(text)
        self.error.set_visible(True)
        announce(self.error, text)

    def _finish(self) -> None:
        """The plan is ready: the Sandro screen shows every change and asks for the yes."""
        if self.wizard.to_do():
            self.go("summary", strict=False)
            return
        confirm_window.ask(
            self,
            self.wizard.plan_path,
            self.secrets,
            self._confirm_done,
            demo=self.demo,
            window=not self.is_fullscreen(),
            stage=self.wizard.stage,
        )

    def _confirm_done(self, outcome: confirm_window.confirm.Outcome) -> None:
        if outcome.confirmed:
            # Step 13 in this same process: the secrets are still in the vault.
            self.confirmed = outcome

            def ended(ok: bool) -> None:
                app = self.get_application()
                if app is not None:
                    app.exit_code = EXIT_CONFIRM if ok else EXIT_CLOSED
                    app.quit()

            install_window.start(
                self,
                self.wizard.plan_path,
                outcome,
                self.secrets,
                texts=self._,
                demo=bool(self.demo),
                on_end=ended,
            )
            return
        # Not confirmed: back to the summary, as the plan is now.
        self.go("summary", strict=False)
        self.next.grab_focus()

    # the pages: each returns (widget, commit) where commit saves it into the plan

    def _page(self, *groups: Adw.PreferencesGroup) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage()
        for group in groups:
            page.add(group)
        return page

    def _page_languages(self):
        _ = self._
        order = self.wizard.chosen_languages()
        choices = self.wizard.language_choices()
        group = _group(description=_(wiz.LANGUAGES_LEAD))
        main = plain_row(title=_(wiz.MAIN_LANGUAGE))
        names = dict(choices)
        layouts = self.wizard.keyboards()
        layout_names = {k["code"]: wiz.layout_name(k["name"], _) for k in layouts}
        kbd_row = plain_row(title=_(wiz.KEYBOARDS))
        extra_codes = [None] + [k["code"] for k in layouts]
        extra = Adw.ComboRow(
            title=_(wiz.ANOTHER_KEYBOARD),
            model=Gtk.StringList.new([_(wiz.NONE)] + [layout_names[k["code"]] for k in layouts]),
        )
        if hasattr(extra, "set_enable_search"):
            extra.set_enable_search(True)
        had = (self.wizard.plan.get("locale") or {}).get("keyboards") or []
        derived = wiz.keyboards_for(order)
        chosen_extra = next((k for k in had if k not in derived), None)
        if chosen_extra in extra_codes:
            extra.set_selected(extra_codes.index(chosen_extra))

        def refresh(*_args: Any) -> None:
            main.set_subtitle(names.get(order[0], order[0]) if order else "—")
            kbds = wiz.keyboards_for(order, extra_codes[extra.get_selected()])
            kbd_row.set_subtitle(", ".join(layout_names.get(k, k) for k in kbds))

        for loc, name in choices:
            row = plain_row(title=name)
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=loc in order)
            row.add_prefix(check)
            row.set_activatable_widget(check)
            a11y.label(check, name)
            row.set_focusable(False)  # one Tab stop per language, on the check box

            def toggled(button: Gtk.CheckButton, loc: str = loc) -> None:
                if button.get_active() and loc not in order:
                    order.append(loc)
                elif not button.get_active() and loc in order:
                    order.remove(loc)
                refresh()

            check.connect("toggled", toggled)
            group.add(row)
        extra.connect("notify::selected", refresh)
        summary = _group()
        for row in (main, kbd_row, extra):
            summary.add(row)
        refresh()

        def commit() -> str | None:
            return self.wizard.set_languages(list(order), extra_codes[extra.get_selected()])

        return self._page(summary, group), commit

    def _page_network(self):
        _ = self._
        plan_net = self.wizard.plan.get("network") or {}
        ways = _group(description=_(wiz.NETWORK_LEAD))
        leader = radio_group()
        offline_row, offline = radio_row(_(conv.OFFLINE), None, leader)
        ways.add(offline_row)
        wired = None
        if self.wizard.wired():
            wired_row, wired = radio_row(_(conv.WIRED), None, leader)
            ways.add(wired_row)
        wifi = _group(_(wiz.WIFI_NETWORKS))
        rescan = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER)
        rescan.add_css_class("flat")
        rescan.set_tooltip_text(_(wiz.SCAN_AGAIN))
        rescan.update_property([Gtk.AccessibleProperty.LABEL], [_(wiz.SCAN_AGAIN)])
        wifi.set_header_suffix(rescan)
        password = Adw.PasswordEntryRow(title=_(conv.WIFI_PASSWORD).format(name=""), visible=False)
        connect = Gtk.Button(label=_(conv.CONNECT), valign=Gtk.Align.CENTER)
        connect.add_css_class("suggested-action")
        password.add_suffix(connect)
        password_hint = hint_row(_, password)
        # The password has a group of its own above the list, not after it: under a
        # long list of networks it was out of sight (S7 on KLX, 2026-11-22 and 25).
        secret = _group()
        secret.set_visible(False)
        secret.add(password)
        secret.add(password_hint)
        # The Wi-Fi networks are a group of their own, kept apart from «Without a
        # network» by hand: in one group with it, only the chosen button was a Tab
        # stop and the arrows stopped at the end of the first list, so no Wi-Fi
        # network could be reached from the keyboard.
        wifi_leader = radio_group()
        state: dict[str, Any] = {"rows": [], "checks": [], "chosen": None}
        if wired is not None and plan_net.get("mode") in (None, "wired"):
            # A cable that is in already is the way, as in the talk with Gloxi.
            wired.set_active(True)
        elif plan_net.get("mode") != "wifi":
            offline.set_active(True)

        def connected(ssid: str) -> bool:
            net = self.wizard.plan.get("network") or {}
            return net.get("wifi") == ssid and net.get("secret") == plans.ENTERED

        def live(net: dict[str, Any]) -> bool:
            """The live session is on it already: NetworkManager keeps its password."""
            return bool(net.get("connected"))

        def no_wifi(button: Gtk.CheckButton) -> None:
            if not button.get_active():
                return
            for check in state["checks"]:
                check.set_active(False)
            state["chosen"] = None
            password.set_visible(False)
            secret.set_visible(False)

        offline.connect("toggled", no_wifi)
        if wired is not None:
            wired.connect("toggled", no_wifi)

        def chose(button: Gtk.CheckButton, net: dict[str, Any]) -> None:
            if not button.get_active():
                return
            for way in (offline, wired):
                if way is not None:
                    way.set_active(False)
            state["chosen"] = net
            need = net["secured"] and not connected(net["ssid"]) and not live(net)
            password.set_title(_(conv.WIFI_PASSWORD).format(name=net["ssid"]))
            password.set_visible(need)
            secret.set_visible(need)
            if need:
                GLib.idle_add(_once(password.grab_focus))

        def show(networks: list[dict[str, Any]]) -> bool:
            for row in state["rows"]:
                wifi.remove(row)
            state["rows"], state["checks"] = [], []
            if not networks:
                empty = plain_row(title=_(wiz.NO_WIFI))
                wifi.add(empty)
                state["rows"].append(empty)
            for net in networks:
                # The lock icon in words too: the screen reader does not see the icon.
                sub = " · ".join(
                    [f"{net['signal']} %"]
                    + ([_(wiz.SECURED)] if net["secured"] else [])
                    + ([_(wiz.CONNECTED)] if connected(net["ssid"]) or live(net) else [])
                )
                row, check = radio_row(net["ssid"], sub, wifi_leader)
                if net["secured"]:
                    row.add_suffix(
                        Gtk.Image(
                            icon_name="network-wireless-encrypted-symbolic",
                            accessible_role=Gtk.AccessibleRole.PRESENTATION,
                        )
                    )
                check.connect("toggled", chose, net)
                wifi.add(row)
                state["rows"].append(row)
                state["checks"].append(check)
                if plan_net.get("mode") == "wifi" and plan_net.get("wifi") == net["ssid"]:
                    check.set_active(True)
                elif not plan_net.get("mode") and live(net):
                    # Build12.29 on KLX (2026-11-25): the network the computer was
                    # on looked like all the others; it is the one chosen now.
                    check.set_active(True)
            return False

        def scan(*_args: Any) -> None:
            def work() -> None:
                GLib.idle_add(show, self.wizard.networks())

            threading.Thread(target=work, daemon=True).start()

        def on_connect(*_args: Any) -> None:
            net = state["chosen"]
            if net is None:
                return
            value = password.get_text()
            connect.set_sensitive(False)

            def work() -> None:
                ok = chat.connect_wifi(net["ssid"], value, demo=bool(self.demo))
                GLib.idle_add(done, ok, value)

            threading.Thread(target=work, daemon=True).start()

        def done(ok: bool, value: str) -> bool:
            connect.set_sensitive(True)
            net = state["chosen"]
            if not ok or net is None:
                self._show_error(_(conv.CONNECT_FAILED))
                return False
            self.wizard.set_network("wifi", net["ssid"], True)
            self.wizard.mark_entered("network")
            self.secrets.put("network", value)
            password.set_text("")
            password.set_visible(False)
            secret.set_visible(False)
            self.error.set_visible(False)
            announce(password, _(wiz.CONNECTED))
            self._mark_steps()
            scan()
            return False

        rescan.connect("clicked", scan)
        connect.connect("clicked", on_connect)
        password.connect("entry-activated", on_connect)
        show([])
        scan()

        def commit() -> str | None:
            if offline.get_active():
                return self.wizard.set_network("offline")
            if wired is not None and wired.get_active():
                return self.wizard.set_network("wired")
            net = state["chosen"]
            if net is None:
                return wiz.CHOOSE
            if live(net):
                error = self.wizard.set_network("wifi", net["ssid"], net["secured"])
                if error is None and net["secured"]:
                    self.wizard.mark_entered("network")
                return error
            if net["secured"] and not connected(net["ssid"]):
                return wiz.WIFI_NOT_CONNECTED
            return self.wizard.set_network("wifi", net["ssid"], net["secured"])

        # The first stop is the chosen way, not the refresh button of the Wi-Fi list
        # that Tab found first («Network» step, VM test Build15.30).
        self.focus_first = wired if wired is not None and wired.get_active() else offline
        return self._page(ways, secret, wifi), commit

    def _page_disk(self):
        _ = self._
        disk_plan = self.wizard.plan.get("disk") or {}
        disks = _group(_(wiz.DISKS), _(wiz.DISK_LEAD))
        disk_leader, what_leader = radio_group(), radio_group()
        chosen: dict[str, Any] = {"disk": None}
        what = _group(_(wiz.WHAT_TO_DO))
        replace_row, replace = radio_row(_(wiz.ERASE_AND_INSTALL), None, what_leader)
        manual_row, manual = radio_row(_(conv.MANUAL), _(wiz.MANUAL_HINT), what_leader)
        editor = Gtk.Button(label=_(wiz.OPEN_EDITOR), valign=Gtk.Align.CENTER)
        manual_row.add_suffix(editor)
        what.add(replace_row)
        what.add(manual_row)
        # What the computer is like, before anything is chosen (and written).
        computer = _group(_(precheck.HEAD), _(precheck.LEAD))
        computer_rows: list[Adw.PreferencesRow] = []
        hardware, survey = self.wizard.computer()
        rescan = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER)
        rescan.add_css_class("flat")
        rescan.set_tooltip_text(_(wiz.SCAN_DISKS))
        a11y.label(rescan, _(wiz.SCAN_DISKS))
        disks.set_header_suffix(rescan)
        state: dict[str, Any] = {"survey": survey, "rows": [], "scanning": False}

        def show_computer() -> None:
            for row in computer_rows:
                computer.remove(row)
            computer_rows.clear()
            plan = dict(self.wizard.plan.get("disk") or {})
            disk = chosen["disk"]
            if disk is not None:
                if disk["id"] != plan.get("target"):
                    plan = {"target": disk["id"]}
                if manual.get_active():
                    plan["layout"] = "manual"
                elif replace.get_active():
                    plan["layout"] = "replace"
            for item in precheck.check(hardware, state["survey"], {"disk": plan}, _):
                row = plain_row(title=item.text)
                row.set_title_lines(0)
                icon = "dialog-warning-symbolic" if item.warning else "dialog-information-symbolic"
                row.add_prefix(Gtk.Image(icon_name=icon))
                computer.add(row)
                computer_rows.append(row)

        if disk_plan.get("layout") == "manual":
            manual.set_active(True)
        elif disk_plan.get("layout") == "replace":
            replace.set_active(True)

        def update(*_args: Any) -> None:
            disk = chosen["disk"]
            ok = disk is not None and not disk.get("needs_manual_layout")
            replace_row.set_sensitive(ok)
            if disk is not None and disk.get("needs_manual_layout"):
                replace_row.set_subtitle(_(wiz.PROBLEM_TEXT["needs_manual"]))
                manual.set_active(True)
            elif disk is not None and (lost := wiz.erased_by_replace(disk)):
                replace_row.set_subtitle(_(wiz.WILL_ERASE).format(what=lost))
            else:
                replace_row.set_subtitle("")
            editor.set_sensitive(disk is not None and manual.get_active())
            show_computer()
            parts = (self.wizard.plan.get("disk") or {}).get("partitions")
            same = (
                disk is not None
                and disk["id"] == disk_plan.get("target")
                and disk_plan.get("survey") == state["survey"].get("fingerprint")
            )
            if manual.get_active() and parts and same:
                manual_row.set_subtitle(_(wiz.PARTITIONS_CHOSEN).format(count=len(parts)))
            else:
                manual_row.set_subtitle(_(wiz.MANUAL_HINT))

        def show_disks(target: str | None) -> Gtk.CheckButton | None:
            """List the disks and choose ``target`` again; return its button, else the first.

            Only a person with nothing chosen yet gets the single disk chosen for
            them: when the chosen disk is gone, another one must not take its place
            unasked, as it is the one that would be erased.
            """
            for row in state["rows"]:
                disks.remove(row)
            state["rows"] = []
            chosen["disk"] = None
            found = self.wizard.disks()
            first = picked = None
            for disk in found:
                row, check = radio_row(
                    wiz.disk_title(disk, _), wiz.disk_subtitle(disk, _), disk_leader
                )

                def pick(button: Gtk.CheckButton, disk: dict[str, Any] = disk) -> None:
                    if button.get_active():
                        chosen["disk"] = disk
                        update()

                check.connect("toggled", pick)
                disks.add(row)
                state["rows"].append(row)
                first = first or check
                if picked is None and (
                    disk["id"] == target or (target is None and len(found) == 1)
                ):
                    picked = check
                    check.set_active(True)
            if not found:
                empty = plain_row(title=_(wiz.NO_DISKS))
                disks.add(empty)
                state["rows"].append(empty)
            update()
            return picked or first

        def rescanned() -> bool:
            state["scanning"] = False
            if disks.get_root() is None:  # the person has left the step
                return False
            target = (chosen["disk"] or {}).get("id") or disk_plan.get("target")
            state["survey"] = self.wizard.survey()
            self.error.set_visible(False)
            show_disks(target)
            self._mark_steps()
            found = len(self.wizard.disks())
            announce(
                rescan,
                _(wiz.DISKS_FOUND).format(count=found) if found else _(wiz.NO_DISKS),
            )
            return False

        def look_again(*_args: Any) -> None:
            # Not set_sensitive(False): that would take the keyboard focus away.
            if state["scanning"]:
                return
            state["scanning"] = True

            def work() -> None:
                self.wizard.survey(again=True)
                GLib.idle_add(rescanned)

            threading.Thread(target=work, daemon=True).start()

        rescan.connect("clicked", look_again)
        replace.connect("toggled", update)
        manual.connect("toggled", update)

        def open_editor(*_args: Any) -> None:
            if chosen["disk"] is None:
                return
            error = self.wizard.set_disk(chosen["disk"]["id"], "manual")
            if error:
                self._show_error(_(error))
                return

            def saved() -> None:
                disk_plan.update(self.wizard.plan.get("disk") or {})
                update()
                self._mark_steps()

            PartitionEditor(self.wizard, _, saved).present(self)

        editor.connect("clicked", open_editor)
        # The first stop is a disk, not the refresh button above the list.
        self.focus_first = show_disks(disk_plan.get("target")) or rescan

        def commit() -> str | None:
            disk = chosen["disk"]
            if disk is None:
                return wiz.CHOOSE_DISK
            if not (replace.get_active() or manual.get_active()):
                return wiz.CHOOSE
            layout = "replace" if replace.get_active() else "manual"
            error = self.wizard.set_disk(disk["id"], layout)
            if error:
                return error
            if layout == "manual" and not (self.wizard.plan.get("disk") or {}).get("partitions"):
                return wiz.PROBLEM_TEXT["manual_needs_editor"]
            return None

        return self._page(computer, disks, what), commit

    def _page_encryption(self):
        _ = self._
        enc = ((self.wizard.plan.get("disk") or {}).get("encryption")) or {}
        group = _group(description=_(wiz.ENCRYPTION_LEAD))
        tpm_ok = self.wizard.tpm()
        leader = radio_group()
        tpm_row, tpm = radio_row(
            _(conv.ENCRYPT_TPM), _(wiz.TPM_HINT) if tpm_ok else _(wiz.NO_TPM), leader
        )
        pin_row, pin = radio_row(
            _(conv.ENCRYPT_TPM_PIN), _(wiz.PIN_HINT) if tpm_ok else _(wiz.NO_TPM), leader
        )
        tpm_row.set_sensitive(tpm_ok)
        pin_row.set_sensitive(tpm_ok)
        pin_first, pin_second = password_rows(_(conv.PIN), _(conv.REPEAT))
        pass_row, passphrase = radio_row(_(conv.ENCRYPT_PASS), _(wiz.PASSPHRASE_HINT), leader)
        none_row, none = radio_row(_(conv.NOT_ENCRYPTED), _(wiz.NONE_HINT), leader)
        first, second = password_rows(_(conv.PASSPHRASE), _(conv.REPEAT))
        rows = (tpm_row, pin_row, pin_first, pin_second, hint_row(_, pin_second))
        rows += (pass_row, first, second, hint_row(_, second), none_row)
        for row in rows:
            group.add(row)
        note = _group(description=_(wiz.KEY_NEXT))
        method = enc.get("method") or ("tpm2" if tpm_ok else "passphrase")
        checks = {"tpm2": tpm, "tpm2-pin": pin, "passphrase": passphrase, "none": none}
        checks.get(method, tpm).set_active(True)

        def had(secret: str, method: str) -> bool:
            return enc.get("method") == method and enc.get(secret) == plans.ENTERED

        def update(*_args: Any) -> None:
            for active, rows in ((passphrase, (first, second)), (pin, (pin_first, pin_second))):
                for row in rows:
                    row.set_visible(active.get_active())
            if had("passphrase", "passphrase"):
                first.set_title(f"{_(conv.PASSPHRASE)} · {_(conv.ENTERED_TEXT)}")
            if had("pin", "tpm2-pin"):
                pin_first.set_title(f"{_(conv.PIN)} · {_(conv.ENTERED_TEXT)}")
            note.set_visible(not none.get_active())

        for check in checks.values():
            check.connect("toggled", update)
        update()

        def commit() -> str | None:
            if none.get_active():
                return self.wizard.set_encryption("none")
            if tpm.get_active():
                return self.wizard.set_encryption("tpm2")
            if pin.get_active():
                method, secret, a, b = "tpm2-pin", "pin", pin_first, pin_second
            else:
                method, secret, a, b = "passphrase", "passphrase", first, second
            value = a.get_text()
            if not value and had(secret, method):
                return self.wizard.set_encryption(method)
            if secret == "pin" and not plans.PIN_RE.match(value):
                return conv.BAD_PIN
            if secret == "passphrase" and len(value) < chat.MIN_PASSWORD:
                return conv.SHORT
            if b.get_text() != value:
                return conv.MISMATCH
            error = self.wizard.set_encryption(method)
            if error:
                return error
            self.secrets.put(secret, value)
            self.wizard.mark_entered(secret)
            return None

        return self._page(group, note), commit

    def _page_user(self):
        _ = self._
        user = self.wizard.plan.get("user") or {}
        group = _group()
        name = Adw.EntryRow(title=_(wiz.FULL_NAME), text=user.get("full_name", ""))
        login = Adw.EntryRow(title=_(wiz.USERNAME), text=user.get("username", ""))
        host = Adw.EntryRow(title=_(wiz.HOSTNAME), text=user.get("hostname", ""))
        title = _(wiz.PASSWORD_TITLE)  # «Password for {name}» with no name read «Password for»
        if user.get("password") == plans.ENTERED:
            title = f"{title} · {_(conv.ENTERED_TEXT)}"
        first, second = password_rows(title, _(conv.REPEAT))
        for row in (name, login, host, first, second, hint_row(_, second)):
            group.add(row)
        touched = {"login": bool(user.get("username")), "host": bool(user.get("hostname"))}
        filling = {"now": False}

        def suggest(*_args: Any) -> None:
            filling["now"] = True
            if not touched["login"]:
                login.set_text(wiz.suggest_username(name.get_text()))
            if not touched["host"]:
                host.set_text(wiz.suggest_hostname(login.get_text()))
            filling["now"] = False

        def edited(key: str) -> None:
            if not filling["now"]:
                touched[key] = True
                if key == "login" and not touched["host"]:
                    suggest()

        name.connect("changed", suggest)
        login.connect("changed", lambda *_a: edited("login"))
        host.connect("changed", lambda *_a: edited("host"))

        def commit() -> str | None:
            error = self.wizard.set_user(name.get_text(), login.get_text(), host.get_text())
            if error:
                return error
            value = first.get_text()
            if not value and self.wizard.plan.get("user", {}).get("password") == plans.ENTERED:
                return None
            if len(value) < chat.MIN_PASSWORD:
                return conv.SHORT
            if second.get_text() != value:
                return conv.MISMATCH
            self.secrets.put("user", value)
            self.wizard.mark_entered("user")
            return None

        return self._page(group), commit

    def _page_time(self):
        _ = self._
        zone, region = self.wizard.suggested_time()
        zones = machines.timezones()
        group = _group()
        zone_row = Adw.ComboRow(title=_(wiz.TIME_ZONE), model=Gtk.StringList.new(zones))
        if hasattr(zone_row, "set_enable_search"):
            zone_row.set_enable_search(True)
        if zone in zones:
            zone_row.set_selected(zones.index(zone))
        regions = list(dict.fromkeys([*self.wizard.chosen_languages(), *start.MAIN_LOCALES]))
        regions.sort(key=lambda loc: (loc not in self.wizard.chosen_languages(), loc))
        names = dict(self.wizard.language_choices())
        labels = [f"{names.get(loc, loc.split('.')[0])} ({loc.split('.')[0]})" for loc in regions]
        region_row = Adw.ComboRow(title=_(wiz.REGION), model=Gtk.StringList.new(labels))
        if region in regions:
            region_row.set_selected(regions.index(region))
        group.add(zone_row)
        group.add(region_row)

        def commit() -> str | None:
            return self.wizard.set_time(
                zones[zone_row.get_selected()], regions[region_row.get_selected()]
            )

        return self._page(group), commit

    def _page_privacy(self):
        _ = self._
        lead = _group(description=_(wiz.PRIVACY_LEAD))
        # ADR 0018 section 3: three equal answers, none chosen in advance.
        crash = _group(_(conv.CRASH_QUESTION), _(conv.CRASH_EXPLAIN))
        leader = radio_group()
        checks: dict[str, Gtk.CheckButton] = {}
        for answer, (title, hint) in conv.CRASH_ANSWERS.items():
            row, checks[answer] = radio_row(_(title), _(hint), leader)
            crash.add(row)
        self.crash_checks = checks
        chosen = (self.wizard.plan.get("privacy") or {}).get("crash_reports")
        if chosen in checks:
            checks[chosen].set_active(True)
        what = Adw.ExpanderRow(title=_(conv.CRASH_WHAT))
        sample = Gtk.Label(label=conv.CRASH_EXAMPLE, xalign=0, selectable=True, wrap=True)
        sample.add_css_class("monospace")
        for side in ("top", "bottom", "start", "end"):
            getattr(sample, f"set_margin_{side}")(12)
        what.add_row(sample)
        crash.add(what)

        def commit() -> str | None:
            answer = next((a for a, check in checks.items() if check.get_active()), None)
            return self.wizard.set_crash_reports(answer)

        return self._page(lead, crash), commit

    def _page_vpn(self):
        _ = self._
        # ADR 0027 section 2: four choices, none chosen in advance. The lead is
        # in the group's description, which the screen reader reads with it.
        group = _group(_(wiz.VPN_QUESTION), f"{_(wiz.VPN_LEAD)} {_(wiz.VPN_EXPLAIN)}")
        leader = radio_group()
        checks: dict[str, Gtk.CheckButton] = {}
        for choice, (title, hint) in wiz.VPN_ANSWERS.items():
            row, checks[choice] = radio_row(_(title), _(hint), leader)
            group.add(row)
        self.vpn_checks = checks
        chosen = (self.wizard.plan.get("privacy") or {}).get("vpn")
        if chosen in checks:
            checks[chosen].set_active(True)
        unseen = _group(description=_(wiz.VPN_NOT_SEEN))

        def commit() -> str | None:
            choice = next((c for c, check in checks.items() if check.get_active()), None)
            return self.wizard.set_vpn(choice)

        return self._page(group, unseen), commit

    def _page_summary(self):
        _ = self._
        report = self.wizard.report()
        lines = chat.describe(self.wizard.plan, _, self.wizard.survey())
        plan_group = _group(_(conv.PLAN))
        for key, title in conv.SECTIONS.items():
            row = plain_row(title=_(title), subtitle=lines.get(key) or _(conv.NOT_DECIDED))
            row.add_css_class("property")
            plan_group.add(row)
        row = plain_row(
            title=_(wiz.VPN_TITLE),
            subtitle=wiz.vpn_text(self.wizard.plan, _) or _(conv.NOT_DECIDED),
        )
        row.add_css_class("property")
        plan_group.add(row)
        changes = _group(_(wiz.DISK_CHANGES))
        for change in report["changes"]:
            icon = {"erase": "dialog-warning-symbolic", "create": "list-add-symbolic"}.get(
                change["action"], "drive-harddisk-symbolic"
            )
            row = plain_row(title=wiz.change_text(change, _))
            row.add_prefix(Gtk.Image(icon_name=icon))
            changes.add(row)
        to_do = self.wizard.to_do(report)
        todo = _group(_(wiz.STILL_TO_DO) if to_do else "", "" if to_do else _(wiz.READY))
        for problem in to_do:
            key = _step_of(problem)
            text = (
                f"{_(wiz.section_title(key))}: {_(wiz.NEEDED_TEXT)}"
                if problem["code"] == "missing"
                else wiz.problem_text(problem, _)
            )
            row = plain_row(title=text, activatable=True)
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda _r, key=key: self.go(key, strict=False))
            todo.add(row)
        known = _group(_(wiz.WORTH_KNOWING))
        for warning in report["warnings"]:
            row = plain_row(title=wiz.problem_text(warning, _))
            row.set_title_lines(0)
            row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
            known.add(row)
        self.next.set_sensitive(not to_do)
        groups = [todo, known] if report["warnings"] else [todo]
        page = self._page(*groups, plan_group, changes)

        def commit() -> str | None:
            self.next.set_sensitive(True)
            return None

        return page, commit


def _step_of(problem: dict[str, str]) -> str:
    """The step where a problem of the validator is fixed."""
    field = problem.get("field", "")
    if problem["code"] == "missing":
        return field if field in wiz.STEPS else "summary"
    for prefix, key in (
        ("disk.encryption", "encryption"),
        ("disk", "disk"),
        ("network", "network"),
        ("user", "user"),
        ("locale.timezone", "time"),
        ("locale.region", "time"),
        ("locale", "languages"),
        ("migrate", "disk"),
        ("privacy.vpn", "vpn"),
    ):
        if field.startswith(prefix):
            return key
    return "summary"


def install_css() -> None:
    style.install()
    css = Gtk.CssProvider()
    css.load_from_string(CSS)
    display = Gdk.Display.get_default()
    if display is not None:
        Gtk.StyleContext.add_provider_for_display(
            display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )


class WizardApp(Adw.Application):
    def __init__(self, plan_path: Path, window: bool, demo: str | None) -> None:
        super().__init__(application_id=APP_ID)
        self.plan_path, self.window, self.demo = plan_path, window, demo
        self.exit_code = EXIT_CLOSED

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        install_css()

    def do_activate(self) -> None:
        win = self.get_active_window() or WizardWindow(
            self, self.plan_path, wiz.machine_for(self.demo), demo=self.demo
        )
        if not self.window:
            win.fullscreen()
        win.present()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vilna-installer-wizard")
    p.add_argument("--plan", type=Path, default=None, help="the plan the first screen wrote")
    p.add_argument("--window", action="store_true", help="a window, not the whole screen")
    p.add_argument("--demo", choices=tuple(machines.DEMOS), help="a synthetic computer")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)
    app = WizardApp(args.plan or start.default_plan_path(), args.window, args.demo)
    GLib.set_application_name("Vilna")
    app.run([sys.argv[0]])
    return app.exit_code


if __name__ == "__main__":
    sys.exit(main())
