#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""One window for one website: the Sabbath School and YouVersion programs.

The program shows the website itself in WebKitGTK and adds nothing to the
pages. site.json (next to this file when installed) names the program, its
start address and the hosts that belong to the site. A link a person clicks
that leads elsewhere opens in their browser; sign-in pages stay in the window.

GTK is imported inside run(), so the rules above are tested without it.
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
SITE_FILE = Path(os.environ.get("VILNA_WEB_SITE", "/app/share/vilna-web-window/site.json"))
# Where "Sign in with ..." buttons lead. They stay in the window, or the
# sign-in would finish in the browser and the program would never know.
SIGN_IN_HOSTS = ("accounts.google.com", "appleid.apple.com", "facebook.com")


def load_site(path: Path) -> dict:
    site = json.loads(path.read_text(encoding="utf-8"))
    start = urlsplit(site["url"])
    if start.scheme != "https" or not belongs(start.hostname, site["hosts"]):
        raise ValueError("site.json: url must be https on one of its hosts")
    return site


def belongs(host: str | None, hosts: list[str] | tuple[str, ...]) -> bool:
    """host is one of hosts or a subdomain of one."""
    if not host:
        return False
    host = host.lower().rstrip(".")
    return any(host == h or host.endswith("." + h) for h in hosts)


def opens_outside(uri: str, hosts: list[str]) -> bool:
    """Whether a link the person clicked belongs in their browser (or mail program)."""
    try:
        parts = urlsplit(uri)
        host = parts.hostname
    except ValueError:
        return False
    if parts.scheme in ("mailto", "tel"):
        return True
    if parts.scheme not in ("http", "https"):
        return False
    return not belongs(host, hosts) and not belongs(host, SIGN_IN_HOSTS)


def loadable(uri: str) -> bool:
    """Whether WebKit can open this address; app links (intent:, youversion:) it cannot."""
    return uri.partition(":")[0].lower() in ("http", "https", "about", "blob", "data")


def translate(strings: dict, languages: list[str], text: str) -> str:
    """The first of the person's languages that has text; English otherwise."""
    for language in languages:
        code = re.sub(r"\.[^@]*", "", language)  # ca_ES.UTF-8@valencia
        for name in (code.replace("_ES@valencia", "@valencia"), code.split("_")[0]):
            if name == "en":
                return text
            found = strings.get(name, {}).get(text)
            if found:
                return found
    return text


def error_page(title: str, body: str, retry: str, uri: str) -> str:
    return (
        '<!doctype html><meta charset="utf-8"><meta name="color-scheme" content="light dark">'
        "<style>body{font:16px system-ui,sans-serif;text-align:center;margin-top:20vh;padding:0 1em}"
        "a{display:inline-block;margin-top:1em}</style>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(body)}</p>"
        f'<a href="{html.escape(uri, quote=True)}">{html.escape(retry)}</a>'
    )


def run(argv: list[str]) -> int:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("WebKit", "6.0")
    from gi.repository import Adw, Gio, GLib, Gtk, WebKit

    site = load_site(SITE_FILE)
    strings = json.loads((HERE / "strings.json").read_text(encoding="utf-8"))

    def _(text: str) -> str:
        return translate(strings, GLib.get_language_names(), text)

    def external(uri: str, window) -> None:
        Gtk.UriLauncher.new(uri).launch(window, None, None)

    def button(icon: str, label: str, action: str):
        widget = Gtk.Button(icon_name=icon, tooltip_text=label, action_name=action)
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
        return widget

    def popup(opener, _navigation):
        """A window the page opens itself, mostly a sign-in."""
        view = WebKit.WebView(related_view=opener)
        header = Adw.HeaderBar()
        # The address stays visible, so a person sees where they type a password.
        title = Adw.WindowTitle(title=site["name"])
        header.set_title_widget(title)
        box = Adw.ToolbarView(content=view)
        box.add_top_bar(header)
        window = Adw.Window(content=box, default_width=520, default_height=680)
        window.set_transient_for(opener.get_root())

        def address(*_args):
            title.set_subtitle(urlsplit(view.get_uri() or "").hostname or "")

        view.connect("notify::uri", address)
        view.connect("ready-to-show", lambda *_args: window.present())
        view.connect("close", lambda *_args: window.close())
        view.connect("create", popup)
        view.connect("decide-policy", decide_response)
        return view

    def decide_response(view, decision, kind):
        """A file the window cannot show is saved to Downloads."""
        if kind != WebKit.PolicyDecisionType.RESPONSE or decision.is_mime_type_supported():
            return False
        decision.download()
        return True

    def build(app):
        if app.get_windows():
            app.get_windows()[0].present()
            return
        data = Path(GLib.get_user_data_dir()) / "vilna-web-window"
        cache = Path(GLib.get_user_cache_dir()) / "vilna-web-window"
        data.mkdir(parents=True, exist_ok=True)
        session = WebKit.NetworkSession.new(str(data), str(cache))
        # The sign-in has to survive closing the program.
        session.get_cookie_manager().set_persistent_storage(
            str(data / "cookies.sqlite"), WebKit.CookiePersistentStorage.SQLITE
        )
        view = WebKit.WebView(network_session=session)

        def decide(view, decision, kind):
            if kind == WebKit.PolicyDecisionType.RESPONSE:
                return decide_response(view, decision, kind)
            action = decision.get_navigation_action()
            uri = action.get_request().get_uri()
            clicked = action.get_navigation_type() == WebKit.NavigationType.LINK_CLICKED
            if clicked and opens_outside(uri, site["hosts"]):
                decision.ignore()
                external(uri, view.get_root())
                return True
            if not loadable(uri):
                decision.ignore()  # not a network problem: stay on the page
                return True
            return False

        def failed(view, _event, uri, error):
            if error.matches(WebKit.NetworkError.quark(), WebKit.NetworkError.CANCELLED):
                return False
            if error.matches(WebKit.PolicyError.quark(), 102):  # frame load interrupted
                return False
            view.load_alternate_html(
                error_page(
                    _("The page did not load"),
                    _("Check the internet connection."),
                    _("Try again"),
                    uri,
                ),
                uri,
                None,
            )
            return True

        view.connect("decide-policy", decide)
        view.connect("create", popup)
        view.connect("load-failed", failed)

        window = Adw.ApplicationWindow(application=app, default_width=1100, default_height=800)
        header = Adw.HeaderBar()
        header.pack_start(button("go-previous-symbolic", _("Back"), "win.back"))
        header.pack_start(button("view-refresh-symbolic", _("Reload"), "win.reload"))
        header.pack_start(button("go-home-symbolic", _("Start page"), "win.home"))
        box = Adw.ToolbarView(content=view)
        box.add_top_bar(header)
        window.set_content(box)
        window.set_title(site["name"])

        def zoom(factor):
            view.set_zoom_level(min(3.0, max(0.5, factor)))

        actions = {
            "back": (view.go_back, ["<Alt>Left"]),
            "forward": (view.go_forward, ["<Alt>Right"]),
            "reload": (view.reload, ["<Control>r", "F5"]),
            "home": (lambda: view.load_uri(site["url"]), ["<Alt>Home"]),
            "zoom-in": (lambda: zoom(view.get_zoom_level() * 1.1), ["<Control>plus", "<Control>equal"]),
            "zoom-out": (lambda: zoom(view.get_zoom_level() / 1.1), ["<Control>minus"]),
            "zoom-reset": (lambda: zoom(1.0), ["<Control>0"]),
            "close": (window.close, ["<Control>w", "<Control>q"]),
        }
        for name, (call, keys) in actions.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, call=call: call())
            window.add_action(action)
            app.set_accels_for_action(f"win.{name}", keys)

        window.present()
        view.load_uri(site["url"])

    app = Adw.Application(application_id=site["id"])
    app.connect("activate", build)
    return app.run(argv)


if __name__ == "__main__":
    sys.exit(run(sys.argv))
