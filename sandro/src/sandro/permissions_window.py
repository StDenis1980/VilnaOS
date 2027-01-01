# SPDX-License-Identifier: GPL-3.0-or-later
"""The «Дозволи» window (GTK 4 + libadwaita): what Gloxi did, and what it may do.

    sandro-permissions [--state-dir DIR]

Two pages (design 10.9 and permissions.md 5.3, 7.1):

- **Journal**: Gloxi's actions in plain language, by day, with a filter by
  kind. A change that can be undone has «Скасувати»; the undo is a new
  action through Sandro, so Sandro asks first, in its own window.
- **Permissions**: what the person allowed, lasting or for this session,
  each with «Відкликати».

The window is the person's own: it talks to the system Sandro through the
person's connection, which Gloxi does not have (``permissions_view``).
``--state-dir`` reads a Sandro-lite folder instead (tests, screenshots).
"""

from __future__ import annotations

import argparse
import sys
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from sandro import permissions_view as view  # noqa: E402
from sandro import style  # noqa: E402
from sandro.i18n import _  # noqa: E402
from sandro.manifest import ManifestRegistry  # noqa: E402
from sandro.risk_chip import risk_chip  # noqa: E402

APP_ID = "io.github.stdenis1980.VilnaPermissions"
REFRESH_SECONDS = 5


def _in_thread(work: Callable[[], Any], done: Callable[[Any, Exception | None], None]) -> None:
    def run() -> None:
        try:
            result, error = work(), None
        except (view.SandroUnreachable, OSError, ValueError) as e:
            result, error = None, e
        GLib.idle_add(lambda: done(result, error) and False)

    threading.Thread(target=run, daemon=True).start()


def _risk(level: str | None) -> Gtk.Widget:
    # «R2» alone means nothing when read aloud.
    said = _("Risk level {level}").format(level=level) if level else _("Not assessed")
    return risk_chip(level, level or "—", said)


def _describe(widget: Gtk.Widget, text: str) -> None:
    """``text`` as the accessible description.

    Adw.ActionRow points at its subtitle with *described-by*, which AT-SPI
    reads as an empty description (GTK 4.14): Orca read «Change a file» and
    not «Always · in Documents».
    """
    widget.reset_relation(Gtk.AccessibleRelation.DESCRIBED_BY)
    widget.update_property([Gtk.AccessibleProperty.DESCRIPTION], [text])


def _announce(widget: Gtk.Widget, text: str) -> None:
    if text and hasattr(widget, "announce"):  # GTK 4.14+
        widget.announce(text, Gtk.AccessibleAnnouncementPriority.MEDIUM)


def _info_row(title: str, subtitle: str) -> Adw.ActionRow:
    row = Adw.ActionRow(
        title=GLib.markup_escape_text(title), subtitle=GLib.markup_escape_text(subtitle)
    )
    _describe(row, subtitle)
    return row


def _clear(box: Gtk.Box) -> None:
    while (child := box.get_first_child()) is not None:
        box.remove(child)


class JournalPage(Gtk.Box):
    def __init__(self, window: PermissionsWindow) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        self.category = "all"
        self.actions: list[view.Action] = []

        filters = Gtk.Box(spacing=0, halign=Gtk.Align.CENTER, margin_top=12)
        filters.add_css_class("linked")
        first = None
        for cat in view.CATEGORIES:
            b = Gtk.ToggleButton(label=view.category_title(cat), active=cat == "all")
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.connect("toggled", self._on_filter, cat)
            filters.append(b)
        self.append(filters)

        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        clamp = Adw.Clamp(maximum_size=720, child=self.list, margin_top=12, margin_bottom=12)
        clamp.set_margin_start(12)
        clamp.set_margin_end(12)
        scroll = Gtk.ScrolledWindow(vexpand=True, child=clamp)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.append(scroll)

        foot = Gtk.Label(
            label=_("Changes can be undone for 30 days. The journal cannot be altered."),
            wrap=True,
            margin_top=8,
            margin_bottom=10,
        )
        foot.add_css_class("dim-label")
        foot.add_css_class("caption")
        self.append(foot)

    def _on_filter(self, button: Gtk.ToggleButton, cat: str) -> None:
        if button.get_active():
            self.category = cat
            self.show(self.actions)

    def show(self, actions: list[view.Action]) -> None:
        self.actions = actions
        _clear(self.list)
        days = view.by_day(actions, self.category)
        if not days:
            self.list.append(
                Adw.StatusPage(
                    icon_name="document-open-recent-symbolic",
                    title=_("Nothing here yet"),
                    description=_("When Gloxi does something for you, it shows up here."),
                    vexpand=True,
                )
            )
            return
        now = datetime.now().astimezone()
        today = now.date()
        for day, items in days:
            group = Adw.PreferencesGroup(title=view.day_title(day, today))
            for a in items:
                group.add(self._row(a, now))
            self.list.append(group)

    def _row(self, a: view.Action, now: datetime) -> Adw.ExpanderRow:
        row = Adw.ExpanderRow(
            title=GLib.markup_escape_text(view.title(a, self.window.registry)),
            subtitle=f"{view.time_text(a.when)} · {view.outcome_text(a)}",
        )
        row.add_prefix(_risk(a.level))
        if a.can_undo(now):
            undo = Gtk.Button(label=_("Undo"), valign=Gtk.Align.CENTER)
            undo.connect("clicked", lambda _b, aid=a.action_id: self.window.undo(aid))
            row.add_suffix(undo)
            # Every row has an «Undo»: the screen reader says which change. The
            # row labels its suffix with *labelled-by*, which wins over a label.
            undo.reset_relation(Gtk.AccessibleRelation.LABELLED_BY)
            undo.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [f"{_('Undo')}: {view.title(a, self.window.registry)}"],
            )
        if a.reason:
            row.add_row(_info_row(_("Gloxi's reason"), a.reason))
        if a.resources:
            text = "\n".join(a.resources[:10])
            if a.resource_count > 10:
                text += "\n" + _("… and {n} more").format(n=a.resource_count - 10)
            row.add_row(_info_row(_("What"), text))
        risk = _("Risk level {level}").format(level=a.level) if a.level else _("Not assessed")
        row.add_row(_info_row(risk, view.outcome_text(a)))
        return row


class PermissionsPage(Gtk.Box):
    def __init__(self, window: PermissionsWindow) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        self.page = Adw.PreferencesPage()
        self.append(self.page)
        self.groups: list[Adw.PreferencesGroup] = []

    def show(self, permissions: list[view.Permission], folders: list[str]) -> None:
        for g in self.groups:
            self.page.remove(g)
        self.groups = []
        intro = Adw.PreferencesGroup(
            description=_(
                "Gloxi asks before it changes anything. Here is what you allowed "
                "without asking again; take back anything you no longer want."
            )
        )
        self._add(intro)
        lasting = [p for p in permissions if p.duration == "permanent"]
        session = [p for p in permissions if p.duration != "permanent"]
        if not permissions and not folders:
            intro.add(
                Adw.ActionRow(
                    title=_("No permissions"),
                    subtitle=_("Gloxi will ask you each time."),
                )
            )
        for title, items in (
            (_("Always"), lasting),
            (_("While in use (until 30 min idle)"), session),
        ):
            if not items:
                continue
            group = Adw.PreferencesGroup(title=title)
            for p in items:
                what = view.permission_title(p, self.window.registry)
                row = Adw.ActionRow(
                    title=GLib.markup_escape_text(what),
                    subtitle=GLib.markup_escape_text(view.permission_subtitle(p)),
                )
                _describe(row, view.permission_subtitle(p))
                row.add_prefix(_risk(p.level))
                revoke = Gtk.Button(label=_("Revoke"), valign=Gtk.Align.CENTER)
                revoke.add_css_class("flat")
                revoke.add_css_class("error")
                revoke.connect("clicked", lambda _b, perm=p: self.window.revoke(perm))
                row.add_suffix(revoke)
                revoke.reset_relation(Gtk.AccessibleRelation.LABELLED_BY)  # see «Undo»
                revoke.update_property([Gtk.AccessibleProperty.LABEL], [f"{_('Revoke')}: {what}"])
                group.add(row)
            self._add(group)
        if folders:
            self._add_folders(folders)

    def _add_folders(self, folders: list[str]) -> None:
        group = Adw.PreferencesGroup(title=_("Folders Gloxi may use"))
        for folder in folders:
            shown = view.short_path(folder)
            row = Adw.ActionRow(title=GLib.markup_escape_text(shown))
            remove = Gtk.Button(label=_("Remove"), valign=Gtk.Align.CENTER)
            remove.add_css_class("flat")
            remove.add_css_class("error")
            remove.connect("clicked", lambda _b, f=folder: self.window.release_folder(f))
            row.add_suffix(remove)
            remove.reset_relation(Gtk.AccessibleRelation.LABELLED_BY)  # see «Undo»
            remove.update_property([Gtk.AccessibleProperty.LABEL], [f"{_('Remove')}: {shown}"])
            group.add(row)
        self._add(group)

    def _add(self, group: Adw.PreferencesGroup) -> None:
        self.page.add(group)
        self.groups.append(group)


class AgentsPage(Gtk.Box):
    """Other AI agents (ADR 0038): the door, and who came through it."""

    def __init__(self, window: PermissionsWindow) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        self.page = Adw.PreferencesPage()
        self.append(self.page)
        self.groups: list[Adw.PreferencesGroup] = []
        self._setting = False  # true while we set the switch ourselves

    def show(self, agents: view.Agents) -> None:
        for g in self.groups:
            self.page.remove(g)
        self.groups = []
        door = Adw.PreferencesGroup(
            description=_(
                "AI agents such as Claude Desktop or Cursor can ask Sandro to look at "
                "your files, settings and hardware. They can only look, never change, "
                "and Sandro asks you about each one the first time."
            )
        )
        self._add(door)
        switch = Adw.SwitchRow(title=_("Let other AI agents ask Sandro"))
        self._setting = True
        switch.set_active(agents.enabled)
        self._setting = False
        switch.connect("notify::active", self._on_switch)
        door.add(switch)
        if not agents.items:
            door.add(
                Adw.ActionRow(
                    title=_("No agents yet"),
                    subtitle=_("An agent appears here after you let it in."),
                )
            )
            return
        group = Adw.PreferencesGroup(title=_("Agents you let in"))
        for a in agents.items:
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(a.name),
                subtitle=GLib.markup_escape_text(view.agent_subtitle(a)),
            )
            _describe(row, f"{a.name}. {view.agent_subtitle(a)}")
            local = Gtk.Button(
                label=_("Switch to a local model") if a.cloud else _("Switch to a cloud model"),
                valign=Gtk.Align.CENTER,
            )
            local.add_css_class("flat")
            local.connect("clicked", lambda _b, ag=a: self.window.set_agent_cloud(ag, not ag.cloud))
            local.reset_relation(Gtk.AccessibleRelation.LABELLED_BY)
            local.update_property(
                [Gtk.AccessibleProperty.LABEL], [f"{local.get_label()}: {a.name}"]
            )
            row.add_suffix(local)
            forget = Gtk.Button(label=_("Revoke"), valign=Gtk.Align.CENTER)
            forget.add_css_class("flat")
            forget.add_css_class("error")
            forget.connect("clicked", lambda _b, ag=a: self.window.revoke_agent(ag))
            forget.reset_relation(Gtk.AccessibleRelation.LABELLED_BY)
            forget.update_property([Gtk.AccessibleProperty.LABEL], [f"{_('Revoke')}: {a.name}"])
            row.add_suffix(forget)
            group.add(row)
        self._add(group)

    def _on_switch(self, switch: Adw.SwitchRow, _param: Any) -> None:
        if not self._setting:
            self.window.set_agents_enabled(switch.get_active())

    def _add(self, group: Adw.PreferencesGroup) -> None:
        self.page.add(group)
        self.groups.append(group)


class PermissionsWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, sandro: Any) -> None:
        super().__init__(application=app, title=_("Permissions"))
        self.set_default_size(720, 780)
        self.sandro = sandro
        self.registry = ManifestRegistry.installed()
        self.busy = False

        self.stack = Adw.ViewStack()
        self.journal = JournalPage(self)
        self.perms = PermissionsPage(self)
        self.stack.add_titled_with_icon(
            self.journal, "journal", _("Journal"), "document-open-recent-symbolic"
        )
        self.stack.add_titled_with_icon(
            self.perms, "permissions", _("Permissions"), "security-high-symbolic"
        )
        self.agents_page = AgentsPage(self)
        self.agents_tab = self.stack.add_titled_with_icon(
            self.agents_page, "agents", _("Agents"), "applications-science-symbolic"
        )
        self.agents_tab.set_visible(False)  # only the system service has the door

        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        )
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=_("Refresh"))
        refresh.connect("clicked", lambda _b: self.refresh())
        header.pack_end(refresh)

        self.banner = Adw.Banner()
        self.toasts = Adw.ToastOverlay(child=self.stack)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(self.banner)
        body.append(self.toasts)
        self.toasts.set_vexpand(True)

        toolbar = Adw.ToolbarView(content=body)
        toolbar.add_top_bar(header)
        self.set_content(toolbar)

        self.refresh()
        GLib.timeout_add_seconds(REFRESH_SECONDS, self._tick)

    def _tick(self) -> bool:
        if self.is_active():
            self.refresh()
        return True

    def refresh(self) -> None:
        if self.busy:
            return
        self.busy = True

        def work() -> tuple[list[view.Action], list[view.Permission], list[str], view.Agents]:
            agents = self.sandro.agents()
            return (
                view.all_actions(self.sandro, agents),
                self.sandro.permissions(),
                self.sandro.folders(),
                agents,
            )

        def done(result: Any, error: Exception | None) -> None:
            self.busy = False
            if error is not None:
                self.banner.set_title(_("Sandro is not answering: {why}").format(why=error))
                if not self.banner.get_revealed():
                    _announce(self.banner, self.banner.get_title())
                self.banner.set_revealed(True)
                return
            self.banner.set_revealed(False)
            actions, permissions, folders, agents = result
            self.journal.show(actions)
            self.perms.show(permissions, folders)
            self.agents_tab.set_visible(agents.available)
            if agents.available:
                self.agents_page.show(agents)

        _in_thread(work, done)

    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=5))
        _announce(self.toasts, text)  # a toast appears away from the focus

    def undo(self, action_id: str) -> None:
        # Sandro asks in its own window; this one only waits for the answer.
        def done(result: Any, error: Exception | None) -> None:
            self.toast(str(error) if error else view.undo_message(result))
            self.refresh()

        _in_thread(lambda: self.sandro.undo(action_id), done)

    def set_agents_enabled(self, enabled: bool) -> None:
        # Turning it on makes Sandro ask in its own window; wait for the answer.
        def done(result: Any, error: Exception | None) -> None:
            self.toast(str(error) if error else view.agents_switch_message(result))
            self.refresh()

        _in_thread(lambda: self.sandro.set_agents_enabled(enabled), done)

    def set_agent_cloud(self, agent: view.Agent, cloud: bool) -> None:
        def done(_result: Any, error: Exception | None) -> None:
            if error:
                self.toast(str(error))
            self.refresh()

        _in_thread(lambda: self.sandro.set_agent_cloud(agent.id, cloud), done)

    def revoke_agent(self, agent: view.Agent) -> None:
        dialog = Adw.AlertDialog(
            heading=_("Revoke this agent?"),
            body=_("{name} will have to ask you again before it can look at anything.").format(
                name=agent.name
            ),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("revoke", _("Revoke"))
        dialog.set_response_appearance("revoke", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def answered(_d: Adw.AlertDialog, response: str) -> None:
            if response != "revoke":
                return

            def done(result: Any, error: Exception | None) -> None:
                self.toast(str(error) if error else _("Agent revoked."))
                self.refresh()

            _in_thread(lambda: self.sandro.revoke_agent(agent.id), done)

        dialog.connect("response", answered)
        dialog.present(self)

    def release_folder(self, folder: str) -> None:
        dialog = Adw.AlertDialog(
            heading=_("Remove access to this folder?"),
            body=_(
                "Gloxi will no longer work in {folder} without asking. Nothing in it is deleted."
            ).format(folder=view.short_path(folder)),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("remove", _("Remove"))
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def answered(_d: Adw.AlertDialog, response: str) -> None:
            if response != "remove":
                return

            def done(result: Any, error: Exception | None) -> None:
                if error:
                    self.toast(str(error))
                elif result:
                    self.toast(_("Access removed."))
                self.refresh()

            _in_thread(lambda: self.sandro.release_folder(folder), done)

        dialog.connect("response", answered)
        dialog.present(self)

    def revoke(self, p: view.Permission) -> None:
        dialog = Adw.AlertDialog(
            heading=_("Revoke this permission?"),
            body=_("Gloxi will ask you again before it does this: {what}.").format(
                what=view.permission_title(p, self.registry)
            ),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("revoke", _("Revoke"))
        dialog.set_response_appearance("revoke", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def answered(_d: Adw.AlertDialog, response: str) -> None:
            if response != "revoke":
                return

            def done(result: Any, error: Exception | None) -> None:
                if error:
                    self.toast(str(error))
                elif result:
                    self.toast(_("Permission revoked."))
                self.refresh()

            _in_thread(lambda: self.sandro.revoke(p.grant_id), done)

        dialog.connect("response", answered)
        dialog.present(self)


class PermissionsApp(Adw.Application):
    def __init__(self, sandro_for: Callable[[], Any]) -> None:
        super().__init__(application_id=APP_ID)
        self.sandro_for = sandro_for

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        style.install()  # Vilna colours and the risk chip, light or dark

    def do_activate(self) -> None:
        win = self.get_active_window() or PermissionsWindow(self, self.sandro_for())
        win.present()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sandro-permissions")
    parser.add_argument("--state-dir", type=Path, help="a Sandro-lite state folder")
    args, rest = parser.parse_known_args(sys.argv[1:] if argv is None else argv)

    def sandro_for() -> Any:
        if args.state_dir is not None:
            return view.LiteSandro(state_dir=args.state_dir)
        return view.find_sandro()

    return PermissionsApp(sandro_for).run([sys.argv[0], *rest])


if __name__ == "__main__":
    sys.exit(main())
