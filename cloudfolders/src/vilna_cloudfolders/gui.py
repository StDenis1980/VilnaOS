# SPDX-License-Identifier: GPL-3.0-or-later
"""The «Хмарні теки» window (GTK 4 + libadwaita), ADR 0036.

    vilna-cloud-folders-gui

The window is the person's own tool: it may do what Gloxi may do only after asking
(remove the copy on the device, stop syncing a folder) after its own question, and
what Gloxi may not do at all (clear the cache, add an account). Every call that may be
slow runs in a thread; results come back through ``GLib.idle_add``.
"""

from __future__ import annotations

import contextlib
import locale
import sys
import threading
from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from vilna_cloudfolders import signin, view  # noqa: E402
from vilna_cloudfolders.i18n import _  # noqa: E402
from vilna_cloudfolders.service import CloudError, CloudFolders, needs_confirmation  # noqa: E402
from vilna_cloudfolders.settings import MAX_CACHE_GB, MIN_CACHE_GB, SettingsError  # noqa: E402

APP_ID = "io.github.stdenis1980.VilnaCloudFolders"
REFRESH_SECONDS = 30
LIMIT_DELAY_MS = 1200


def _in_thread(work: Callable[[], Any], done: Callable[[Any, Exception | None], None]) -> None:
    def run() -> None:
        try:
            result, error = work(), None
        except (CloudError, SettingsError, signin.SignInError, OSError, ValueError) as e:
            result, error = None, e
        GLib.idle_add(lambda: done(result, error) and False)

    threading.Thread(target=run, daemon=True).start()


class CloudWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, cf: CloudFolders) -> None:
        super().__init__(application=app, title=_("Cloud Folders"))
        self.set_default_size(640, 760)
        self.cf = cf
        self.busy = False
        self._limit_timer = 0
        self.toasts = Adw.ToastOverlay()
        view_box = Adw.ToolbarView()
        view_box.add_top_bar(Adw.HeaderBar())
        view_box.set_content(self.toasts)
        self.set_content(view_box)
        self.refresh()
        GLib.timeout_add_seconds(REFRESH_SECONDS, self._tick)

    # -- loading ----------------------------------------------------------------------

    def _tick(self) -> bool:
        if not self.busy and self.get_visible():
            self.refresh()
        return True

    def refresh(self) -> None:
        def work() -> tuple[dict, dict | None]:
            status = self.cf.status()
            folders = self.cf.list_folders() if status["accounts"] else None
            return status, folders

        _in_thread(work, self._show)

    def _show(self, result: Any, error: Exception | None) -> None:
        if error is not None:
            self._page_message(_("Cloud folders could not be read"), str(error))
            return
        status, folders = result
        if not status["accounts"]:
            self._page_empty()
            return
        self.toasts.set_child(self._page_account(status["accounts"][0], folders))

    def _page_message(self, title: str, body: str) -> None:
        self.toasts.set_child(Adw.StatusPage(title=title, description=body))

    def _page_empty(self) -> None:
        page = Adw.StatusPage(
            icon_name="vilna-cloud-folders-empty-symbolic",
            title=_("Not connected yet"),
            description=_(
                "Sign in once in the browser, and your cloud folders appear here and in Files."
            ),
        )
        button = Gtk.Button(label=_("Sign in…"), halign=Gtk.Align.CENTER)
        button.add_css_class("suggested-action")
        button.add_css_class("pill")
        button.connect("clicked", self._add_account)
        page.set_child(button)
        self.toasts.set_child(page)

    def _add_account(self, *_a: Any) -> None:
        def done(_r: Any, error: Exception | None) -> None:
            if error is not None:
                self.toasts.add_toast(Adw.Toast(title=str(error)))
                return
            self._sign_in("onedrive")

        _in_thread(lambda: self.cf.add_account("onedrive", name="OneDrive"), done)

    @staticmethod
    def _first_sync() -> Adw.PreferencesGroup:
        """The long first sync: a picture, what happens, and that the window can close."""
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12
        )
        picture = Gtk.Image(
            icon_name="vilna-cloud-folders-first-sync-symbolic",
            pixel_size=64,
            accessible_role=Gtk.AccessibleRole.PRESENTATION,
        )
        picture.add_css_class("dim-label")
        box.append(picture)
        title = Gtk.Label(label=_("Syncing for the first time"), wrap=True)
        title.add_css_class("title-4")
        box.append(title)
        body = Gtk.Label(
            label=_(
                "Folders kept on this device are being downloaded. For large folders this "
                "can take a while; you can close this window, the sync goes on."
            ),
            wrap=True,
            justify=Gtk.Justification.CENTER,
        )
        box.append(body)
        spinner = Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER)
        box.append(spinner)
        group = Adw.PreferencesGroup()
        group.add(box)
        return group

    # -- the account page -------------------------------------------------------------

    def _page_account(self, status: dict[str, Any], folders: dict[str, Any] | None) -> Gtk.Widget:
        page = Adw.PreferencesPage()
        account_id = status["id"]

        group = Adw.PreferencesGroup(title=status["name"])
        signed = status["signed_in"]
        row = Adw.SwitchRow(title=_("Sync"), subtitle=view.state_title(status))
        # Before the first sign-in there is nothing to pause or resume: off and greyed.
        any_sign_in = bool(signed["sync"] or signed["on_demand"])
        row.set_active(any_sign_in and status["state"] != "paused")
        row.set_sensitive(any_sign_in)
        row.connect("notify::active", lambda r, _p: self._pause(account_id, not r.get_active()))
        group.add(row)
        if not (signed["sync"] and signed["on_demand"]):
            login = Adw.ActionRow(
                title=_("Sign in"),
                subtitle=_(
                    "Once, in the browser, through Tinta Drive, the Tinta Office app "
                    "for OneDrive: for folders on demand and folders kept here"
                ),
            )
            button = Gtk.Button(label=_("Sign in…"), valign=Gtk.Align.CENTER)
            button.add_css_class("suggested-action")
            button.connect("clicked", lambda *_a: self._sign_in(account_id))
            login.add_suffix(button)
            login.set_activatable_widget(button)
            group.add(login)
        for title, path in (
            (_("Kept on this device"), status["folder_on_device"]),
            (_("On demand"), status["folder_on_demand"]),
        ):
            open_row = Adw.ActionRow(title=title, subtitle=path, activatable=True)
            open_row.add_suffix(Gtk.Image(icon_name="folder-open-symbolic"))
            open_row.connect("activated", lambda _r, p=path: self._open(p))
            group.add(open_row)
        page.add(group)

        if status["state"] == "syncing":
            page.add(self._first_sync())

        if status["errors"]:
            errors = Adw.PreferencesGroup(title=_("Problems"))
            for line in status["errors"]:
                err = Adw.ActionRow(title=line, title_lines=3)
                err.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
                errors.add(err)
            page.add(errors)

        fgroup = Adw.PreferencesGroup(
            title=_("Folders"),
            description=_("Choose for each folder where it lives."),
        )
        rows = (folders or {}).get("folders", [])
        note = (folders or {}).get("note")
        if note:
            fgroup.set_description(view.folders_note(status))
        titles = Gtk.StringList.new([view.mode_title(m) for m in view.MODE_ORDER])
        for item in rows:
            combo = Adw.ComboRow(title=item["folder"], model=titles)
            combo.set_subtitle(view.mode_detail(item["mode"]))
            combo.set_selected(view.MODE_ORDER.index(item["mode"]))
            combo.add_prefix(Gtk.Image(icon_name=view.mode_icon(item["mode"])))
            combo.connect("notify::selected", self._mode_changed, account_id, item)
            fgroup.add(combo)
        add = Adw.EntryRow(title=_("Add a folder inside the cloud, e.g. Documents/Work"))
        add.set_show_apply_button(True)
        add.connect("apply", lambda r: self._add_folder(account_id, r.get_text()))
        fgroup.add(add)
        page.add(fgroup)

        space = Adw.PreferencesGroup(title=_("Space on this device"))
        limit = Adw.SpinRow.new_with_range(MIN_CACHE_GB, MAX_CACHE_GB, 1)
        limit.set_title(_("Cache for on-demand files, GB"))
        limit.set_subtitle(view.cache_line(status))
        limit.set_value(status["cache_limit_gb"])
        limit.connect("notify::value", self._limit_changed, account_id)
        space.add(limit)
        skip = Adw.SwitchRow(
            title=_("Skip build folders"),
            subtitle="node_modules, target, .venv, __pycache__, .gradle",
        )
        skip.set_active(status["skip_build_dirs"])
        skip.connect("notify::active", self._skip_changed, account_id)
        space.add(skip)
        clear = Adw.ButtonRow(title=_("Clear cache")) if hasattr(Adw, "ButtonRow") else None
        if clear is not None:
            clear.add_css_class("destructive-action")
            clear.connect("activated", lambda *_a: self._clear_cache(account_id))
            space.add(clear)
        page.add(space)
        return page

    # -- actions ----------------------------------------------------------------------

    def _do(self, work: Callable[[], Any], done_text: str, *, come_back: bool = False) -> None:
        """Run ``work`` off the main loop; ``come_back`` raises the window when it ends
        (after a sign-in the browser has the focus)."""
        self.busy = True

        def done(_result: Any, error: Exception | None) -> None:
            self.busy = False
            self.toasts.add_toast(Adw.Toast(title=str(error) if error else done_text))
            self.refresh()
            if come_back:
                self.present()

        _in_thread(work, done)

    def _ask(self, question: tuple[str, str, str], go: Callable[[], None]) -> None:
        heading, body, button = question
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("go", button)
        dialog.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def answered(_d: Adw.AlertDialog, response: str) -> None:
            if response == "go":
                go()
            else:
                self.refresh()  # put the control back as it was

        dialog.connect("response", answered)
        dialog.present(self)

    def _mode_changed(self, combo: Adw.ComboRow, _p: Any, account_id: str, item: dict) -> None:
        new = view.MODE_ORDER[combo.get_selected()]
        if new == item["mode"]:
            return
        folder = item["folder"]

        def go() -> None:
            self._do(
                lambda: self.cf.set_mode(folder, new, account_id, confirmed=True),
                view.mode_title(new) + ": " + folder,
            )

        account = self.cf.load().get(account_id)
        question = view.confirm_text(folder, item["mode"], new)
        if needs_confirmation(account, folder, new) and question:
            self._ask(question, go)
        else:
            go()

    def _add_folder(self, account_id: str, text: str) -> None:
        self._do(
            lambda: self.cf.set_mode(text, "ondemand", account_id), _("Folder added: on demand")
        )

    def _limit_changed(self, row: Adw.SpinRow, _p: Any, account_id: str) -> None:
        # Wait until the person stops clicking + or typing before restarting the mount.
        if self._limit_timer:
            GLib.source_remove(self._limit_timer)

        def apply() -> bool:
            self._limit_timer = 0
            gb = int(row.get_value())
            self._do(lambda: self.cf.set_cache_limit(gb, account_id), _("Cache limit changed"))
            return False

        self._limit_timer = GLib.timeout_add(LIMIT_DELAY_MS, apply)

    def _skip_changed(self, row: Adw.SwitchRow, _p: Any, account_id: str) -> None:
        on = row.get_active()

        def go() -> None:
            self._do(
                lambda: self.cf.set_skip_build_dirs(on, account_id, confirmed=True),
                _("Build folders are skipped") if on else _("Build folders are synced"),
            )

        if on:
            go()
        else:
            self._ask(view.build_dirs_question(), go)

    def _pause(self, account_id: str, paused: bool) -> None:
        self._do(
            lambda: self.cf.set_paused(paused, account_id),
            _("Sync paused") if paused else _("Sync resumed"),
        )

    def _clear_cache(self, account_id: str) -> None:
        self._ask(
            (
                _("Clear the cache?"),
                _("Files opened on demand are downloaded again the next time."),
                _("Clear cache"),
            ),
            lambda: self._do(lambda: self.cf.clear_cache(account_id), _("Cache cleared")),
        )

    # -- signing in -------------------------------------------------------------------

    def _open_link(self, url: str) -> None:
        GLib.idle_add(lambda: Gtk.UriLauncher.new(url).launch(self, None, None) and False)

    def _ask_response(self) -> str | None:
        """Called in the sign-in thread: ask on the GTK side and wait for the answer."""
        answer: list[str | None] = [None]
        done = threading.Event()

        def ask() -> bool:
            dialog = Adw.AlertDialog(
                heading=_("Paste the address from the browser"),
                body=_(
                    "After signing in, the browser shows a blank page. Copy its whole "
                    "address from the address bar and paste it here."
                ),
            )
            entry = Gtk.Entry(placeholder_text="https://login.microsoftonline.com/…")
            entry.update_property([Gtk.AccessibleProperty.LABEL], [_("Address")])
            dialog.set_extra_child(entry)
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("ok", _("Continue"))
            dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response("ok")
            dialog.set_close_response("cancel")

            def answered(_d: Adw.AlertDialog, response: str) -> None:
                answer[0] = entry.get_text() if response == "ok" else None
                done.set()

            dialog.connect("response", answered)
            dialog.present(self)
            return False

        GLib.idle_add(ask)
        done.wait()
        return answer[0]

    def _sign_in(self, account_id: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=_("Signing in: continue in the browser")))

        def work() -> Any:
            return signin.sign_in_account(self.cf, account_id, self._open_link, self._ask_response)

        self._do(work, _("Signed in"), come_back=True)

    def _open(self, path: str) -> None:
        Gtk.FileLauncher.new(Gio.File.new_for_path(path)).launch(self, None, None)


class CloudApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID)
        self.cf = CloudFolders()

    def do_activate(self) -> None:  # noqa: D401 - GTK virtual method
        win = self.get_active_window() or CloudWindow(self, self.cf)
        win.present()


def main(argv: list[str] | None = None) -> int:
    with contextlib.suppress(locale.Error):  # sizes with the person's decimal sign
        locale.setlocale(locale.LC_ALL, "")
    return CloudApp().run(argv if argv is not None else sys.argv)
