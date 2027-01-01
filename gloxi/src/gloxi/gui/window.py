# SPDX-License-Identifier: GPL-3.0-or-later
"""The Gloxi chat window (GTK 4 + libadwaita)."""

from __future__ import annotations

import os
import signal
import sys
import threading
from gettext import gettext as _
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from gloxi import (  # noqa: E402
    ai_notice,
    child,
    crash,
    endpoint,
    freelance,
    lang_hint,
    search_access,  # noqa: E402
    where,
)
from gloxi import memory as memory_store  # noqa: E402
from gloxi.backup_intro import BackupIntro, backup_intro  # noqa: E402
from gloxi.chat import Conversation  # noqa: E402
from gloxi.config import ConfigError, check_addresses, load_settings  # noqa: E402
from gloxi.dropping import drop_request, skipped_note, sort_drop  # noqa: E402
from gloxi.gui import (  # noqa: E402
    APP_ID,
    panel,
    style,
    switcher,  # noqa: E402
)
from gloxi.gui import shell as vilna_shell  # noqa: E402
from gloxi.gui.cards import CardView, card_view, starter_prompts  # noqa: E402
from gloxi.gui.chime import Chime  # noqa: E402
from gloxi.gui.controller import ChatController, ModelSetup  # noqa: E402
from gloxi.gui.input import MessageInput  # noqa: E402
from gloxi.gui.model_banner import ModelBanner  # noqa: E402
from gloxi.gui.panel import OwlState, OwlStates, PanelPrefs  # noqa: E402
from gloxi.gui.quiet import person_is_busy  # noqa: E402
from gloxi.gui.remote import RemoteController, RemotePrograms, ServiceError  # noqa: E402
from gloxi.gui.shortcuts import FALLBACK_COMMAND, GlobalShortcut  # noqa: E402
from gloxi.i18n import setup  # noqa: E402
from gloxi.llm import ChatClient  # noqa: E402
from gloxi.privacy import guard_factory  # noqa: E402
from gloxi.programs import Program, Programs, programs  # noqa: E402
from gloxi.router import Router  # noqa: E402
from gloxi.sandro_local import (  # noqa: E402
    LocalSandro,
    add_folder,
    allowed_folders,
    dropped_files,
    in_flatpak,
    remove_folder,
    set_dropped_files,
    start_if_needed,
)
from gloxi.service import service_socket  # noqa: E402
from gloxi.starters import with_material  # noqa: E402
from gloxi.tidy_flow import KEPT_ACCESS_NOTE  # noqa: E402
from gloxi.tools import file_tools, unexport_command  # noqa: E402
from gloxi.usage_log import UsageLog  # noqa: E402
from gloxi.voice import punctuation  # noqa: E402
from gloxi.voice import session as voice_session  # noqa: E402
from gloxi.vpn_intro import DESKTOP_IDS, LAUNCHABLE, VpnIntro, vpn_intro  # noqa: E402

CSS = """
.bubble { padding: 8px 12px; border-radius: 12px; }
.bubble.user { background: alpha(@accent_bg_color, 0.15); }
.bubble.assistant { background: alpha(@card_bg_color, 1.0); }

/* The owl and its states (gloxi.gui.panel.OwlState). The motion is only on
   .animated, which is off with the system's "Reduce animation". */
.owl-badge { min-width: 8px; min-height: 8px; border-radius: 999px; }
.owl.waiting .owl-badge { background: #F5C24A; }
.owl.error .owl-badge { background: @error_color; }
.owl.listening image { -gtk-icon-shadow: 0 0 3px @accent_color; }
@keyframes gloxi-breathe { from { opacity: 1; } to { opacity: 0.8; } }
@keyframes gloxi-think { from { opacity: 1; } to { opacity: 0.45; } }
@keyframes gloxi-hop {
  from { -gtk-icon-transform: translateY(0); }
  to { -gtk-icon-transform: translateY(-2px); }
}
.owl.animated.idle image { animation: gloxi-breathe 3s ease-in-out infinite alternate; }
.owl.animated.thinking image { animation: gloxi-think 0.8s ease-in-out infinite alternate; }
.owl.animated.answering image { animation: gloxi-think 0.35s ease-in-out infinite alternate; }
.owl.animated.waiting image { animation: gloxi-hop 0.6s ease-in-out 4 alternate; }

window.gloxi-panel.compact .messages { margin: 6px 10px; }

/* The message field (gloxi.gui.input): looks like an entry, grows with the text. */
.gloxi-input {
  border-radius: 12px;
  background: @view_bg_color;
  box-shadow: inset 0 0 0 1px alpha(currentColor, 0.24);
}
.gloxi-input:focus-within { box-shadow: inset 0 0 0 2px @accent_color; }
.gloxi-input textview, .gloxi-input textview text { background: none; }
"""

# The translucent panel: only the background; the bars sit on it without a
# background of their own, so the alpha is not laid on twice.
TRANSLUCENT_CSS = """
window.gloxi-panel {{ background-color: alpha(@window_bg_color, {alpha}); }}
window.gloxi-panel toolbarview > .top-bar,
window.gloxi-panel toolbarview > .bottom-bar,
window.gloxi-panel headerbar {{ background: none; box-shadow: none; }}
"""

# Size keys in the panel, as in the Size buttons.
SIZE_KEYS = {"compact": "<Control>1", "one-sixth": "<Control>2", "one-third": "<Control>3"}


def _on_main_loop(job) -> None:
    GLib.idle_add(lambda: job() and False)


def _idle(func):
    """Run a view callback on the GTK main loop, whatever thread calls it.

    At once when it is called there already: ``start_answer`` is not deferred,
    so a deferred piece would land in a later answer's bubble (the kept
    conversation shown again was a column of «…»).
    """

    def wrapper(self, *args):
        if threading.current_thread() is threading.main_thread():
            func(self, *args)
        else:
            GLib.idle_add(lambda: func(self, *args) and False)

    return wrapper


class ChatWindow(Adw.ApplicationWindow):
    def __init__(
        self,
        app: Adw.Application,
        conversation: Conversation | None,
        intro: BackupIntro | None = None,
        *,
        shell: vilna_shell.VilnaShell | None = None,
        prefs: PanelPrefs | None = None,
        service: Path | None = None,
        vpn: VpnIntro | None = None,
    ) -> None:
        super().__init__(application=app, title="Gloxi")
        if service is not None:
            # Vilna: Gloxi is the system service gloxid (ADR 0025); this window
            # only shows it. Events go through the main loop, in order.
            remote = RemoteController(service, self, dispatch=_on_main_loop)
            try:
                remote.connect()
            except ServiceError as exc:
                print(f"gloxi: no Gloxi service at {service}: {exc}", file=sys.stderr)
            self.controller = remote
        else:
            self.controller = ChatController(conversation, self, intro=intro, vpn=vpn)
        self._answer_label: Gtk.Label | None = None
        self._caption_label: Gtk.Label | None = None
        self._asked = False  # a message was sent from this window, answer to come
        self.replaying = False  # the kept conversation is being shown again
        # The side panel (stage A): its size and look, and the Shell that
        # keeps it at the right edge, when the Vilna extension runs.
        self.shell = shell
        self.prefs = prefs or PanelPrefs()
        self.owl_states = OwlStates()
        self.add_css_class("gloxi-panel")

        header = self.header = Adw.HeaderBar()
        self.title = Adw.WindowTitle(title="Gloxi", subtitle=self.controller.cloud_status())
        header.set_title_widget(self.title)
        self.title.set_tooltip_text(self.controller.cloud_status())  # the whole line (#410)
        header.pack_start(self._make_owl())
        new_button = Gtk.Button(icon_name="list-add-symbolic", tooltip_text=_("New conversation"))
        new_button.connect("clicked", self._on_new)
        header.pack_start(new_button)
        self.panel_button = Gtk.MenuButton(
            icon_name="sidebar-show-right-symbolic",
            tooltip_text=_("Panel size and look"),
            popover=self._make_panel_popover(),
        )
        header.pack_end(self.panel_button)
        # The model switcher (brief 10.3: in the input bar, Ctrl+/), also in the
        # middle of a conversation; it holds from the next message.
        # A list that opens upwards, grouped by where the words go (switcher.py).
        self.model_switch = Gtk.MenuButton(valign=Gtk.Align.CENTER, direction=Gtk.ArrowType.UP)
        self.model_switch.add_css_class("vilna-model-switch")
        self.model_switch.update_property([Gtk.AccessibleProperty.LABEL], [_("Model")])
        self._fill_model_switch()
        # Only with the Sandro bundled in the Flatpak: the folders it may use.
        self.sandro: LocalSandro | None = None
        self.tools = None
        self.folders_button = Gtk.Button(
            icon_name="folder-symbolic", tooltip_text=_("Folders Gloxi may use"), visible=False
        )
        self.folders_button.connect("clicked", self._on_folders)
        header.pack_end(self.folders_button)
        # What Gloxi was asked to remember: see it, forget one, erase all (ADR 0040).
        memory_button = Gtk.Button(
            icon_name="avatar-default-symbolic", tooltip_text=_("What Gloxi remembers about you")
        )
        memory_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [_("What Gloxi remembers about you")]
        )
        memory_button.connect("clicked", self._on_memory)
        header.pack_end(memory_button)
        # Where the program stores the address and the key is the system keyring.
        if search_access.available() and not in_flatpak():
            search_button = Gtk.Button(
                icon_name="web-browser-symbolic", tooltip_text=_("Web search")
            )
            search_button.update_property([Gtk.AccessibleProperty.LABEL], [_("Web search")])
            search_button.connect("clicked", self._on_web_search)
            header.pack_end(search_button)
        # Programs from the catalogue, once Sandro says there are any (ADR 0017, step 6).
        self.programs: Programs | None = None
        self.programs_button = Gtk.Button(
            icon_name="view-app-grid-symbolic", tooltip_text=_("Programs for Gloxi"), visible=False
        )
        self.programs_button.connect("clicked", self._on_programs)
        header.pack_end(self.programs_button)
        report_button = Gtk.Button(
            icon_name="mail-message-new-symbolic",
            tooltip_text=_("Report a problem or suggest something"),
        )
        report_button.connect("clicked", lambda *_a: self.controller.report_problem())
        header.pack_end(report_button)
        bad_button = Gtk.Button(
            icon_name="dialog-warning-symbolic",
            tooltip_text=_("Keep my last answer as a bad answer (nothing is sent)"),
        )
        bad_button.update_property([Gtk.AccessibleProperty.LABEL], [_("Bad answer")])
        bad_button.connect("clicked", lambda *_a: self.controller.report_bad_answer())
        header.pack_end(bad_button)

        self.messages = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.messages.add_css_class("messages")
        for side in ("top", "bottom", "start", "end"):
            getattr(self.messages, f"set_margin_{side}")(12)
        self._lines: list[tuple] = []  # every bubble, to restyle in the minimal mode
        self.empty = self._make_empty()
        self.messages.append(self.empty)
        self.scroller = Gtk.ScrolledWindow(vexpand=True, child=self.messages)
        # Small: always the last lines, also right after the panel shrinks.
        # (Scrolled on idle: the adjustment changes in the middle of layout.)
        self.scroller.get_vadjustment().connect(
            "changed",
            lambda *_a: self.prefs.size == "compact" and GLib.idle_add(self._scroll_to_end),
        )

        # Grows with the text; Enter sends, Shift+Enter starts a new line.
        self.entry = MessageInput(
            _("Ask Gloxi… (/local or /cloud to pick the model)"), hexpand=True
        )
        self.entry.connect("activate", self._on_send)
        self.send_button = Gtk.Button(icon_name="go-up-symbolic", tooltip_text=_("Send"))
        self.send_button.add_css_class("suggested-action")
        self.send_button.add_css_class("circular")
        self.send_button.connect("clicked", self._on_send)
        # Voice (ADR 0015): press and speak; Stop while an answer is read aloud.
        self.voice: voice_session.VoiceController | None = None
        self.chime = Chime()
        self.mic_button = Gtk.Button(
            icon_name="vilna-mic-symbolic",
            tooltip_text=_("Speak instead of typing (Ctrl+M)"),
            visible=False,
        )
        self.mic_button.add_css_class("circular")
        self.mic_button.connect("clicked", lambda *_a: self.voice and self.voice.press_microphone())
        self.stop_button = Gtk.Button(
            icon_name="media-playback-stop-symbolic",
            tooltip_text=_("Stop reading aloud (Esc)"),
            visible=False,
        )
        self.stop_button.add_css_class("circular")
        self.stop_button.connect("clicked", lambda *_a: self.voice and self.voice.stop_speaking())
        # The field on a line of its own, the whole width of the window; the
        # model and the buttons on the line below (Build12.29: beside the
        # model switch, the field was a few words wide in the side panel).
        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("top", "bottom", "start", "end"):
            getattr(bottom, f"set_margin_{side}")(12)
        bottom.append(self.entry)
        controls = Gtk.Box(spacing=8)
        controls.append(self.model_switch)
        controls.append(Gtk.Box(hexpand=True))
        bottom.append(controls)
        # Capture phase: the entry itself binds Ctrl+/ to "select all".
        shortcuts = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        shortcuts.add_shortcut(
            Gtk.Shortcut(
                trigger=Gtk.ShortcutTrigger.parse_string("<Control>slash"),
                action=Gtk.CallbackAction.new(lambda *_a: self.model_switch.popup() or True),
            )
        )
        for size, key in SIZE_KEYS.items():
            shortcuts.add_shortcut(
                Gtk.Shortcut(
                    trigger=Gtk.ShortcutTrigger.parse_string(key),
                    action=Gtk.CallbackAction.new(
                        lambda *_a, s=size: self.set_panel_size(s) or True
                    ),
                )
            )
        shortcuts.add_shortcut(
            Gtk.Shortcut(
                trigger=Gtk.ShortcutTrigger.parse_string("<Control>m"),
                action=Gtk.CallbackAction.new(lambda *_a: self._on_mic_key()),
            )
        )
        shortcuts.add_shortcut(
            Gtk.Shortcut(
                trigger=Gtk.ShortcutTrigger.parse_string("Escape"),
                action=Gtk.CallbackAction.new(lambda *_a: self._on_escape()),
            )
        )
        self.add_controller(shortcuts)
        controls.append(self.stop_button)
        # Shown only while Gloxi waits to hear "Hey Gloxi": the microphone is open.
        self.wake_label = Gtk.Label(
            label=_("Listening for “Hey Gloxi”"), visible=False, css_classes=["caption"]
        )
        controls.append(self.wake_label)
        controls.append(self.mic_button)
        controls.append(self.send_button)
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_a: self._owl(lambda s: s.focus(True)))
        focus.connect("leave", lambda *_a: self._owl(lambda s: s.focus(False)))
        self.entry.add_controller(focus)

        self.toasts = Adw.ToastOverlay(child=self.scroller)
        # The bundled model: download progress and start-up (ModelSetup).
        self.model_banner = Adw.Banner(revealed=False)
        self.model_banner.connect("button-clicked", self._on_cancel_download)
        self.banner_line = ModelBanner(self.model_banner)
        self.model_setup: ModelSetup | None = None
        self.voice_banner = Adw.Banner(revealed=False)
        self.voice_banner.connect(
            "button-clicked", lambda *_a: self.voice and self.voice.cancel_download()
        )
        view = Adw.ToolbarView(content=self.toasts)
        view.add_top_bar(header)
        view.add_top_bar(self._make_minimal_line())
        view.add_top_bar(self.model_banner)
        view.add_top_bar(self.voice_banner)
        view.add_bottom_bar(bottom)
        self.set_content(view)
        self.entry.grab_focus()
        # A file dropped on the window: Gloxi may read it (roadmap 1.2, R-3).
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

        self._translucency = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self._translucency, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        style = Adw.StyleManager.get_default()
        style.connect("notify::high-contrast", lambda *_a: self._apply_look())
        Gtk.Settings.get_default().connect(
            "notify::gtk-enable-animations", lambda *_a: self._show_owl()
        )
        self.connect("close-request", self._on_close_request)
        self._apply_look()
        self._apply_size()
        self._show_owl()

    # -- the side panel: size, look, the owl ------------------------------------

    def _make_minimal_line(self) -> Gtk.Widget:
        """The minimal mode's top line (brief 10.4): the owl, its state, "expand"."""
        line = Gtk.Box(spacing=8)
        line.add_css_class("vilna-minimal-line")
        line.append(self._make_owl(16))
        self.mini_state = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        self.mini_state.add_css_class("caption")
        self.mini_state.add_css_class("dim-label")
        line.append(self.mini_state)
        expand = Gtk.Button(
            icon_name="view-fullscreen-symbolic", tooltip_text=_("Expand to a sixth (Ctrl+2)")
        )
        expand.add_css_class("flat")
        expand.connect("clicked", lambda *_a: self.set_panel_size("one-sixth"))
        line.append(expand)
        # Without a header bar the line is what moves the window.
        self.minimal_line = Gtk.WindowHandle(child=line, visible=False)
        return self.minimal_line

    def _make_empty(self) -> Gtk.Widget:
        """The empty panel (brief 10.4): the owl, a question and a few starts."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, vexpand=True)
        box.set_valign(Gtk.Align.CENTER)
        box.add_css_class("vilna-empty")
        box.append(Gtk.Image(icon_name=APP_ID, pixel_size=64))
        question = Gtk.Label(label=_("How can I help?"))
        question.add_css_class("title-2")
        box.append(question)
        # Before the first message too, the person sees that Gloxi is an AI (ADR 0033).
        notice = Gtk.Label(
            label=ai_notice.notice(),
            wrap=True,
            justify=Gtk.Justification.CENTER,
            max_width_chars=40,
        )
        box.append(notice)
        starts = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=3)
        starts.set_halign(Gtk.Align.CENTER)
        for label, request in starter_prompts():
            chip = Gtk.Button(label=label)
            chip.add_css_class("pill")
            chip.add_css_class("vilna-starter")
            chip.connect("clicked", lambda _b, t=label, r=request: self._start_with(t, r))
            starts.append(chip)
        box.append(starts)
        return box

    def _start_with(self, text: str, request: str | None = None) -> None:
        if request is not None:
            # The person pastes their text under the request and sends it.
            self._suggest(with_material(request, self.entry.get_text()))
            return
        self.entry.set_text(text)
        self._on_send()

    def _make_owl(self, size: int = 24) -> Gtk.Widget:
        """The owl with its state badge; the header and the minimal line each have one."""
        image = Gtk.Image(icon_name=APP_ID, pixel_size=size)
        badge = Gtk.Box(halign=Gtk.Align.END, valign=Gtk.Align.END)
        badge.add_css_class("owl-badge")
        owl = Gtk.Overlay(child=image, valign=Gtk.Align.CENTER)
        owl.add_overlay(badge)
        owl.add_css_class("owl")
        if not hasattr(self, "_owls"):
            self._owls: list[Gtk.Overlay] = []
            self.owl, self.owl_image = owl, image
        self._owls.append(owl)
        return owl

    def _owl(self, change) -> None:
        change(self.owl_states)
        self._show_owl()

    def _show_owl(self) -> None:
        state = self.owl_states.state
        animated = Gtk.Settings.get_default().get_property("gtk-enable-animations")
        text = panel.state_text(state)
        for owl in self._owls:
            for other in OwlState:
                owl.remove_css_class(other.value)
            owl.add_css_class(state.value)
            if animated:
                owl.add_css_class("animated")
            else:
                owl.remove_css_class("animated")
            owl.set_tooltip_text(text)
            owl.update_property([Gtk.AccessibleProperty.LABEL], [text])
        # The minimal mode says the state in words too (brief 10.4, item 1).
        self.mini_state.set_text(text)

    def _make_panel_popover(self) -> Gtk.Popover:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(6)
        heading = Gtk.Label(label=_("Size"), xalign=0)
        heading.add_css_class("heading")
        box.append(heading)
        sizes = Gtk.Box(homogeneous=True)
        sizes.add_css_class("linked")
        self.size_buttons: dict[str, Gtk.ToggleButton] = {}
        labels = {
            "compact": (_("Small"), _("The last lines of the chat and the input")),
            "one-sixth": (_("1/6"), _("A sixth of the screen")),
            "one-third": (_("1/3"), _("A third of the screen")),
        }
        group = None
        for size, (label, tip) in labels.items():
            button = Gtk.ToggleButton(label=label, tooltip_text=f"{tip} ({SIZE_KEYS[size]})")
            if group is None:
                group = button
            else:
                button.set_group(group)
            button.connect("toggled", self._on_size_toggled, size)
            sizes.append(button)
            self.size_buttons[size] = button
        box.append(sizes)
        self.custom_note = Gtk.Label(
            label=_("Your own size. Drag an edge of the panel to change it."),
            wrap=True,
            xalign=0,
            max_width_chars=30,
        )
        self.custom_note.add_css_class("dim-label")
        self.custom_note.add_css_class("caption")
        box.append(self.custom_note)

        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        rows.add_css_class("boxed-list")
        self.translucent_row = Adw.SwitchRow(title=_("Translucent"))
        self.translucent_row.set_active(self.prefs.translucent)
        self.translucent_row.connect("notify::active", self._on_translucent)
        rows.append(self.translucent_row)
        self.opacity = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, panel.MIN_OPACITY, 1.0, 0.05
        )
        self.opacity.set_value(self.prefs.opacity)
        self.opacity.set_size_request(120, -1)
        self.opacity.connect("value-changed", self._on_opacity)
        self.opacity_row = Adw.ActionRow(title=_("Background"))
        self.opacity_row.add_suffix(self.opacity)
        self.opacity.update_property([Gtk.AccessibleProperty.LABEL], [_("Background opacity")])
        rows.append(self.opacity_row)
        # Only the Shell can keep a window above others on Wayland.
        self.above_row = Adw.SwitchRow(
            title=_("Above other windows"), visible=self.shell is not None
        )
        if self.shell is not None:
            self.above_row.set_active(self.shell.keep_above)
        self.above_row.connect("notify::active", self._on_keep_above)
        rows.append(self.above_row)
        # Stage B: the Shell draws Gloxi as a side panel of its own, which
        # talks to gloxid; so only in Vilna, with the service.
        side = (
            self.shell is not None
            and self.shell.has_side_panel
            and isinstance(self.controller, RemoteController)
        )
        self.side_panel_row = Adw.SwitchRow(
            title=_("Side panel of the desktop"),
            subtitle=_(
                "Gloxi stays at the right edge; windows make room. Super+G opens and closes it"
            ),
            visible=side,
        )
        if side:
            self.side_panel_row.set_active(self.shell.side_panel)
        self.side_panel_row.connect("notify::active", self._on_side_panel)
        rows.append(self.side_panel_row)
        box.append(rows)

        # Voice: off until the person turns it on (ADR 0015, section 2).
        self.voice_rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, visible=False)
        self.voice_rows.add_css_class("boxed-list")
        self.read_aloud_row = Adw.SwitchRow(title=_("Read answers aloud"))
        self.read_aloud_row.connect("notify::active", self._on_read_aloud)
        self.voice_rows.append(self.read_aloud_row)
        self.auto_send_row = Adw.SwitchRow(
            title=_("Send dictated text at once"),
            subtitle=_("Otherwise it waits in the field for you to check and send"),
        )
        self.auto_send_row.connect("notify::active", self._on_auto_send)
        self.voice_rows.append(self.auto_send_row)
        self.wake_row = Adw.SwitchRow(
            title=_("Wake with “Hey Gloxi”"),
            subtitle=_(
                "The microphone stays open and Gloxi listens for its name on this "
                "computer only; nothing is saved or sent. Off until you turn it on"
            ),
        )
        self.wake_row.connect("notify::active", self._on_wake_word)
        self.voice_rows.append(self.wake_row)
        box.append(self.voice_rows)
        self._sync_size_buttons()
        box.set_size_request(320, -1)
        return Gtk.Popover(child=box)

    def _sync_size_buttons(self) -> None:
        self._syncing = True
        for size, button in self.size_buttons.items():
            button.set_active(size == self.prefs.size)
        self._syncing = False
        self.custom_note.set_visible(self.prefs.size == "custom")

    def _on_size_toggled(self, button: Gtk.ToggleButton, size: str) -> None:
        if button.get_active() and not getattr(self, "_syncing", False):
            self.set_panel_size(size)

    def set_panel_size(self, size: str) -> None:
        if size not in panel.SIZES or size == self.prefs.size:
            return
        self._set_prefs(size=size)
        self._sync_size_buttons()
        self._apply_size()

    def _screen(self) -> tuple[int, int]:
        display = Gdk.Display.get_default()
        surface = self.get_surface()
        monitor = display.get_monitor_at_surface(surface) if surface else None
        if monitor is None:
            monitors = display.get_monitors()
            monitor = monitors.get_item(0) if monitors.get_n_items() else None
        if monitor is None:
            return 1920, 1080
        geometry = monitor.get_geometry()
        return geometry.width, geometry.height

    def _apply_size(self) -> None:
        width, height = panel.panel_size(self.prefs, *self._screen())
        self.set_default_size(width, height)
        minimal = self.prefs.size == "compact"
        if minimal:
            self.add_css_class("compact")
        else:
            self.remove_css_class("compact")
        # The minimal mode (brief 10.4): one line instead of the header, the
        # last lines as «You: …», no welcome; the input stays where it is.
        self.header.set_visible(not minimal)
        self.minimal_line.set_visible(minimal)
        self.empty.set_visible(not minimal and self.empty.get_next_sibling() is None)
        for line in self._lines:
            self._show_line(*line)
        if hasattr(self, "_choices"):
            self._fill_model_switch()
        if self.shell is not None:
            # The Shell keeps the window at the right edge, at the work
            # area's height; without it GNOME chooses the place.
            self.shell.set_panel_size(self.prefs.size)

    def _apply_look(self) -> None:
        high_contrast = Adw.StyleManager.get_default().get_high_contrast()
        alpha = panel.background_opacity(self.prefs, high_contrast)
        self._translucency.load_from_string(
            TRANSLUCENT_CSS.format(alpha=f"{alpha:.2f}") if alpha < 1.0 else ""
        )
        self.translucent_row.set_sensitive(not high_contrast)
        self.translucent_row.set_subtitle(_("Off in high contrast") if high_contrast else "")
        self.opacity_row.set_sensitive(self.prefs.translucent and not high_contrast)

    def _set_prefs(self, **changes) -> None:
        self.prefs = panel.clean(self.prefs, changes)
        panel.save_prefs(self.prefs)

    def _on_translucent(self, row, _pspec) -> None:
        self._set_prefs(translucent=row.get_active())
        self._apply_look()

    def _on_opacity(self, scale) -> None:
        self._set_prefs(opacity=scale.get_value())
        self._apply_look()

    def _on_keep_above(self, row, _pspec) -> None:
        if self.shell is not None:
            self.shell.set_keep_above(row.get_active())

    def _on_side_panel(self, row, _pspec) -> None:
        if self.shell is None or row.get_active() == self.shell.side_panel:
            return
        self.shell.use_side_panel(row.get_active())
        if row.get_active():
            # The conversation goes on in the panel; this window comes back
            # with the panel's button «Open the Gloxi window».
            self.set_visible(False)

    # -- voice (ADR 0015) ------------------------------------------------------

    def enable_voice(self, voice: voice_session.VoiceController) -> None:
        self.voice = voice
        self.mic_button.set_visible(True)
        self.voice_rows.set_visible(True)
        self._syncing_voice = True
        self.read_aloud_row.set_active(voice.prefs.read_aloud)
        self.auto_send_row.set_active(voice.prefs.auto_send)
        self.wake_row.set_active(voice.prefs.wake_word)
        self._syncing_voice = False
        if voice.prefs.wake_word:
            voice.resume_wake()
        # The speech model leaves memory after five idle minutes.
        GLib.timeout_add_seconds(60, lambda: bool(voice.unload_if_idle() or True))

    def _on_mic_key(self) -> bool:
        if self.voice is None:
            return False
        self.voice.press_microphone()
        return True

    def _on_escape(self) -> bool:
        """Esc drops the phrase being heard, or silences Gloxi; else it does what it did."""
        if self.voice is not None and self.voice.listening:
            self.voice.cancel_listening()
            return True
        if self.voice is not None and self.voice.speaking:
            self.voice.stop_speaking()
            return True
        return False

    def _on_read_aloud(self, row, _pspec) -> None:
        if self.voice is not None and not getattr(self, "_syncing_voice", False):
            self.voice.set_read_aloud(row.get_active())

    def _on_wake_word(self, row, _pspec) -> None:
        if self.voice is not None and not getattr(self, "_syncing_voice", False):
            self.voice.set_wake_word(row.get_active())

    def _on_auto_send(self, row, _pspec) -> None:
        if self.voice is not None and not getattr(self, "_syncing_voice", False):
            self.voice.set_auto_send(row.get_active())

    @_idle
    def ask_voice_download(self, text: str, answer) -> None:
        self._owl(OwlStates.ask)

        def respond(_d, response) -> None:
            self._owl(OwlStates.answered)
            answer(response == "download")

        dialog = Adw.AlertDialog(heading=_("Download Gloxi's voice?"), body=text)
        dialog.add_response("later", _("Not now"))
        dialog.add_response("download", _("Download"))
        dialog.set_response_appearance("download", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("download")
        dialog.set_close_response("later")
        dialog.connect("response", respond)
        dialog.present(self)

    @_idle
    def show_voice_progress(self, text: str, fraction: float | None) -> None:
        self.voice_banner.set_title(text)
        self.voice_banner.set_button_label(_("Cancel") if fraction is not None else None)
        self.voice_banner.set_revealed(True)

    @_idle
    def hide_voice_progress(self) -> None:
        self.voice_banner.set_revealed(False)

    @_idle
    def set_listening(self, listening: bool) -> None:
        self._owl(lambda s: s.set_mic(listening))
        if listening:
            self.chime.listening()
        self.mic_button.set_icon_name(
            "media-record-symbolic" if listening else "vilna-mic-symbolic"
        )
        self.mic_button.set_tooltip_text(
            _("Listening… press again to finish (Esc to cancel)")
            if listening
            else _("Speak instead of typing (Ctrl+M)")
        )
        if listening:
            self.mic_button.add_css_class("destructive-action")
        else:
            self.mic_button.remove_css_class("destructive-action")

    @_idle
    def set_wake_listening(self, listening: bool) -> None:
        self.wake_label.set_visible(listening)

    @_idle
    def set_speaking(self, speaking: bool) -> None:
        self._owl(lambda s: s.set_speaking(speaking))
        self.stop_button.set_visible(speaking)

    @_idle
    def put_dictation(self, text: str, send: bool) -> None:
        self.entry.set_text(punctuation.join(self.entry.get_text(), text))
        self.entry.grab_focus_without_selecting()
        self.entry.set_position(-1)
        if send:
            self._on_send()

    def _on_close_request(self, *_args) -> bool:
        # A size dragged by hand is remembered as the person's own size.
        prefs = panel.after_resize(self.prefs, self.get_width(), self.get_height(), *self._screen())
        if prefs != self.prefs:
            self.prefs = prefs
            panel.save_prefs(prefs)
            if self.shell is not None:
                self.shell.set_panel_size(prefs.size)
        return False

    # -- user actions -------------------------------------------------------

    def _on_send(self, *_args) -> None:
        self._asked = True
        if self.controller.submit(self.entry.get_text()):
            self.entry.set_text("")

    def _on_new(self, *_args) -> None:
        if self.controller.busy:
            return
        self.controller.reset()
        # Dropped files were for that conversation only.
        if self.sandro is not None and dropped_files():
            self._give_files([])
        while (child := self.messages.get_last_child()) is not None and child is not self.empty:
            self.messages.remove(child)
        self._lines.clear()
        self.empty.set_visible(self.prefs.size != "compact")

    # -- model switcher -----------------------------------------------------------

    def _fill_model_switch(self) -> None:
        self._choices = self.controller.choices()
        current = self.controller.current_choice()
        chosen = next((c for c in self._choices if c.mode == current), self._choices[0])
        # The minimal mode is narrow: the name alone, the tag stays in the list.
        minimal = self.prefs.size == "compact"
        self.model_switch.set_label(chosen.label if minimal else switcher.button_label(chosen))
        self.model_switch.set_tooltip_text(chosen.detail)
        self.model_switch.set_popover(self._make_model_popover(current))
        self.title.set_subtitle(self.controller.cloud_status())
        self.title.set_tooltip_text(self.controller.cloud_status())

    def _make_model_popover(self, current: str) -> Gtk.Popover:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(6)
        heading = Gtk.Label(label=_("Model for the next messages"), xalign=0)
        heading.add_css_class("caption-heading")
        heading.add_css_class("dim-label")
        box.append(heading)
        popover = Gtk.Popover(child=box)
        for section in switcher.sections(self._choices):
            if section.title:
                title = Gtk.Label(label=section.title, xalign=0, margin_top=6)
                title.add_css_class("caption")
                title.add_css_class("dim-label")
                box.append(title)
            if section.note:
                note = Gtk.Label(label=section.note, xalign=0, margin_start=26)
                note.add_css_class("dim-label")
                box.append(note)
            for choice in section.choices:
                box.append(self._model_row(choice, choice.mode == current, popover))
        hint = Gtk.Label(label=_("Ctrl + / opens this list"), xalign=0, margin_top=6)
        hint.add_css_class("caption")
        hint.add_css_class("dim-label")
        box.append(hint)
        return popover

    def _model_row(self, choice, chosen: bool, popover: Gtk.Popover) -> Gtk.Button:
        row = Gtk.Box(spacing=8)
        mark = Gtk.Image.new_from_icon_name("object-select-symbolic")
        mark.set_opacity(1.0 if chosen else 0.0)
        mark.set_valign(Gtk.Align.START)
        row.append(mark)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        name = Gtk.Label(label=choice.label, xalign=0)
        name.add_css_class("heading")
        words.append(name)
        detail = Gtk.Label(label=choice.detail, xalign=0, wrap=True, max_width_chars=34)
        detail.add_css_class("caption")
        detail.add_css_class("dim-label")
        words.append(detail)
        row.append(words)
        chip = Gtk.Box(spacing=4, valign=Gtk.Align.START)
        where = Gtk.Image.new_from_icon_name(switcher.icon(choice.mode))
        where.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)  # the tag says it
        chip.append(where)
        chip.append(Gtk.Label(label=switcher.tag(choice.mode)))
        chip.add_css_class("vilna-tag")
        chip.add_css_class(choice.mode)
        row.append(chip)
        button = Gtk.Button(child=row)
        button.add_css_class("flat")
        if chosen:
            button.add_css_class("vilna-chosen")
        button.connect("clicked", lambda *_a: self._on_model_chosen(choice, popover))
        return button

    def _on_model_chosen(self, choice, popover: Gtk.Popover) -> None:
        popover.popdown()
        if choice.mode == self.controller.current_choice():
            return
        if not self.controller.set_mode(choice.mode):
            self.show_error(_("The cloud is turned off in the settings."))
        else:
            self._system_line(switcher.switch_note(choice))
            if self.controller.held_back():
                self._ask_share_history()
        GLib.idle_add(lambda: self._fill_model_switch() and False)

    def _ask_share_history(self) -> None:
        """Brief 10.3, item 7: the earlier messages go to the cloud only if the person says so."""
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("vilna-consent-card")
        head = Gtk.Box(spacing=8)
        cloud = Gtk.Image.new_from_icon_name("vilna-cloud-symbolic")
        cloud.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        head.append(cloud)
        title = Gtk.Label(label=_("Send the conversation to the cloud?"), xalign=0, wrap=True)
        title.add_css_class("heading")
        head.append(title)
        card.append(head)
        card.append(
            Gtk.Label(
                label=_(
                    "The cloud model does not see the earlier messages of this conversation. "
                    "Send them too, so that it knows the context?"
                ),
                xalign=0,
                wrap=True,
            )
        )
        # One above the other: the panel can be narrow and the words are long.
        buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        only_new = Gtk.Button(label=_("Only the new message"))
        with_context = Gtk.Button(label=_("Send with context"))
        with_context.add_css_class("suggested-action")
        buttons.append(with_context)
        buttons.append(only_new)
        card.append(buttons)

        def answer(share: bool) -> None:
            self.controller.share_history(share)
            self.messages.remove(card)
            self._system_line(
                _("The earlier messages will go to the cloud with the next one.")
                if share
                else _("The earlier messages stay on this computer.")
            )

        only_new.connect("clicked", lambda *_a: answer(False))
        with_context.connect("clicked", lambda *_a: answer(True))
        self._add_message(card)

    def _system_line(self, text: str) -> None:
        """A quiet line across the conversation (a model switch)."""
        line = Gtk.Label(label=text, wrap=True, justify=Gtk.Justification.CENTER)
        line.add_css_class("vilna-system-line")
        self._add_message(line)

    # -- folders (bundled Sandro) -----------------------------------------------

    def enable_folders(self, sandro: LocalSandro, tools) -> None:
        self.sandro, self.tools = sandro, tools
        self.folders_button.set_visible(True)
        # When Gloxi asks for a folder (Downloads, to tidy it): Sandro asks the person,
        # then restarts so that its files program sees it; in the Flatpak the person
        # first picks the folder in the system chooser, since the sandbox sees none.
        if tools is not None:
            tools.restart_sandro = sandro.restart
            if in_flatpak():
                tools.folder_picker = self._pick_folder

    def _pick_folder(self, initial: Path) -> Path | None:
        """The system folder chooser for a worker thread: blocks until the person answers."""
        answered, box = threading.Event(), []

        def finished(dialog, result) -> None:
            try:
                chosen = dialog.select_folder_finish(result)
            except GLib.Error:
                chosen = None  # cancelled
            path = chosen.get_path() if chosen else None
            box.append(Path(path) if path else None)
            answered.set()

        def show() -> bool:
            chooser = Gtk.FileDialog(title=_("Choose a folder for Gloxi"))
            chooser.set_initial_folder(Gio.File.new_for_path(str(initial)))
            chooser.select_folder(self, None, finished)
            return False

        GLib.idle_add(show)
        if not answered.wait(timeout=600):
            return None
        return box[0] if box else None

    def _on_memory(self, *_args) -> None:
        from gloxi.gui.memory_dialog import MemoryDialog

        MemoryDialog(self).present()

    def _on_web_search(self, *_args) -> None:
        from gloxi.gui.search_dialog import SearchDialog

        SearchDialog(self).present()

    def _on_folders(self, *_args) -> None:
        dialog = Adw.PreferencesDialog(title=_("Folders Gloxi may use"))
        page = Adw.PreferencesPage()
        self._folders_group = Adw.PreferencesGroup(
            description=_(
                "Gloxi sees only the folders you choose here, and every action in them "
                "goes through Sandro, which asks you first."
            )
        )
        add = Gtk.Button(label=_("Add folder…"), valign=Gtk.Align.CENTER)
        add.add_css_class("suggested-action")
        add.connect("clicked", self._on_add_folder)
        self._folders_group.set_header_suffix(add)
        page.add(self._folders_group)
        dialog.add(page)
        self._folder_rows: list = []
        self._fill_folders()
        dialog.present(self)

    def _fill_folders(self) -> None:
        for row in self._folder_rows:
            self._folders_group.remove(row)
        self._folder_rows = []
        folders = allowed_folders()
        if not folders:
            row = Adw.ActionRow(title=_("No folders yet: Gloxi cannot see any of your files."))
            self._folders_group.add(row)
            self._folder_rows.append(row)
        for folder in folders:
            row = Adw.ActionRow(title=folder.name or str(folder), subtitle=str(folder))
            remove = Gtk.Button(
                icon_name="user-trash-symbolic",
                tooltip_text=_("Stop sharing this folder"),
                valign=Gtk.Align.CENTER,
            )
            remove.add_css_class("flat")
            remove.connect("clicked", lambda _b, f=folder: self._stop_sharing(f))
            row.add_suffix(remove)
            self._folders_group.add(row)
            self._folder_rows.append(row)

    def _stop_sharing(self, folder: Path) -> None:
        """Sandro forgets the folder; in the sandbox it takes back the portal's access too."""
        folders = remove_folder(folder)
        command = unexport_command(folder) if in_flatpak() else None
        if command is not None:
            self._show_kept_access(command)
        self._apply(folders)

    def _show_kept_access(self, command: str) -> None:
        """The system still shows the folder to the sandbox: only the host takes it back."""
        dialog = Adw.AlertDialog(
            heading=_("Stop sharing this folder"),
            body=_(KEPT_ACCESS_NOTE).format(command=command),
        )
        dialog.add_response("copy", _("Copy the command"))
        dialog.add_response("done", _("Done"))
        dialog.set_response_appearance("copy", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("copy")
        dialog.set_close_response("done")

        def respond(_dialog, response: str) -> None:
            if response == "copy":
                self.get_clipboard().set(command)

        dialog.connect("response", respond)
        dialog.present(self)

    def _on_add_folder(self, *_args) -> None:
        chooser = Gtk.FileDialog(title=_("Choose a folder for Gloxi"))

        def done(dialog, result) -> None:
            try:
                chosen = dialog.select_folder_finish(result)
            except GLib.Error:
                return  # cancelled
            path = chosen.get_path() if chosen else None
            if path:
                self._apply(add_folder(Path(path)))

        chooser.select_folder(self, None, done)

    def _apply(self, folders) -> None:
        self._fill_folders()

        def job() -> None:
            try:
                self.sandro.restart()
            except Exception as exc:  # noqa: BLE001 - shown to the person
                self.show_error(_("Sandro could not restart: {why}").format(why=exc))
                return
            if self.tools is not None:
                self.tools.set_roots(folders)

        threading.Thread(target=job, daemon=True).start()

    # -- files dropped on the window (roadmap 1.2, R-3) ---------------------------

    def _on_drop(self, _target, value, _x, _y) -> bool:
        if self.controller.busy:
            return False
        if self.sandro is None or self.tools is None:
            self.show_note(
                _(
                    "Gloxi cannot take dropped files here. Put the file into your Documents "
                    "folder and ask about it by name."
                )
            )
            return False
        drop = sort_drop(f.get_path() and Path(f.get_path()) for f in value.get_files())
        if drop.skipped:
            self.show_note(skipped_note(drop.skipped))
        if not drop.files:
            return False
        self._give_files([*dropped_files(), *drop.files], then=drop_request(drop.files))
        return True

    def _give_files(self, files: list[Path], then: str | None = None) -> None:
        """Sandro lets Gloxi read ``files`` (and only read them) from now on."""
        given = set_dropped_files(files)

        def job() -> None:
            try:
                self.sandro.restart()
            except Exception as exc:  # noqa: BLE001 - shown to the person
                self.show_error(_("Sandro could not restart: {why}").format(why=exc))
                return
            self.tools.set_read_files(given)
            if then is not None:
                GLib.idle_add(self._suggest, then)

        threading.Thread(target=job, daemon=True).start()

    def _suggest(self, text: str) -> bool:
        """Put a request in the input field; the person sends it or changes it."""
        self.entry.set_text(text)
        self.entry.grab_focus_without_selecting()
        self.entry.set_position(-1)
        return False

    # -- programs for Gloxi (Sandro keeps the switches) --------------------------

    def enable_programs(self, programs: Programs) -> None:
        """Show the button if Sandro lists any catalogue program; asked off the UI thread."""
        self.programs = programs

        def job() -> None:
            if programs.list():
                GLib.idle_add(lambda: self.programs_button.set_visible(True) and False)

        threading.Thread(target=job, daemon=True).start()

    def _on_programs(self, *_args) -> None:
        programs = self.programs
        if programs is None:
            return

        # Asked off the UI thread; the dialog opens filled, so it gets its size right.
        def job() -> None:
            listed = programs.list()
            GLib.idle_add(lambda: self._show_programs(listed) and False)

        threading.Thread(target=job, daemon=True).start()

    def _show_programs(self, listed: list[Program]) -> None:
        dialog = Adw.PreferencesDialog(title=_("Programs for Gloxi"))
        page = Adw.PreferencesPage()
        self._programs_group = Adw.PreferencesGroup(
            description=_(
                "Gloxi can use only the programs you turn on here. Sandro asks you "
                "before turning one on, and every action still goes through it. Say the "
                "program's name in your message so that Gloxi finds its actions."
            )
        )
        self._hidden_group = Adw.PreferencesGroup(
            title=_("Actions hidden from Gloxi"),
            description=_("Sandro found something suspicious in how the program describes them."),
            visible=False,
        )
        page.add(self._programs_group)
        page.add(self._hidden_group)
        dialog.add(page)
        self._program_rows: list = []
        self._fill_programs(listed)
        dialog.present(self)

    def _load_programs(self) -> None:
        programs = self.programs
        if programs is None:
            return

        def job() -> None:
            listed = programs.list()
            GLib.idle_add(lambda: self._fill_programs(listed) and False)

        threading.Thread(target=job, daemon=True).start()

    def _fill_programs(self, listed: list[Program]) -> None:
        for group, row in self._program_rows:
            group.remove(row)
        self._program_rows = []
        if not listed:
            row = Adw.ActionRow(title=_("No programs for Gloxi are installed."))
            self._programs_group.add(row)
            self._program_rows.append((self._programs_group, row))
        for program in listed:
            row = Adw.SwitchRow(title=program.title, subtitle=program.status())
            row.set_active(program.enabled)
            row.connect("notify::active", self._on_program_switch, program)
            self._programs_group.add(row)
            self._program_rows.append((self._programs_group, row))
            if program.actions:
                actions = self._actions_row(program)
                self._programs_group.add(actions)
                self._program_rows.append((self._programs_group, actions))
            for hidden in program.hidden:
                why = "; ".join(hidden.why)
                h = Adw.ActionRow(title=f"{program.title}: {hidden.operation}", subtitle=why)
                self._hidden_group.add(h)
                self._program_rows.append((self._hidden_group, h))
        self._hidden_group.set_visible(any(p.hidden for p in listed))

    def _actions_row(self, program: Program) -> Adw.ExpanderRow:
        """What the program can do, in its own words where Sandro lets them through."""
        changed = any(a.changed for a in program.actions)
        # Text of a program is never markup.
        row = Adw.ExpanderRow(
            use_markup=False,
            title=_("What it can do"),
            subtitle=_("Some actions changed since you allowed them.") if changed else "",
        )
        for action in program.actions:
            row.add_row(
                Adw.ActionRow(use_markup=False, title=action.summary, subtitle=action.details())
            )
        return row

    def _on_program_switch(self, row, _pspec, program: Program) -> None:
        on = row.get_active()
        if on == program.enabled or self.programs is None:
            return
        row.set_sensitive(False)
        programs = self.programs

        def job() -> None:
            change = programs.set(program.tool, on)
            if change.error:
                self.show_error(_("Sandro could not change it: {why}").format(why=change.error))
            elif change.refused:
                self.show_note(_("Not turned on: you said no in the Sandro window."))
            elif change.restart_needed and self.sandro is not None:
                self._restart_sandro()
            elif change.restart_needed:
                self.show_note(_("It starts the next time Sandro starts."))
            GLib.idle_add(lambda: self._load_programs() and False)

        threading.Thread(target=job, daemon=True).start()

    def _restart_sandro(self) -> None:
        """The Sandro in the Flatpak starts the program it just turned on."""
        try:
            self.sandro.restart()
        except Exception as exc:  # noqa: BLE001 - shown to the person
            self.show_error(_("Sandro could not restart: {why}").format(why=exc))
            return
        if self.tools is not None:
            self.tools.set_roots(allowed_folders())

    def _on_cancel_download(self, *_args) -> None:
        if self.model_setup is not None:
            self.model_setup.cancel()

    # -- ModelSetupView -----------------------------------------------------

    @_idle
    def ask_model_download(self, text: str, answer) -> None:
        self._owl(OwlStates.ask)

        def respond(_d, response) -> None:
            self._owl(OwlStates.answered)
            answer(response == "download")

        dialog = Adw.AlertDialog(heading=_("Download the language model?"), body=text)
        dialog.add_response("later", _("Not now"))
        dialog.add_response("download", _("Download"))
        dialog.set_response_appearance("download", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("download")
        dialog.set_close_response("later")
        dialog.connect("response", respond)
        dialog.present(self)

    @_idle
    def show_model_progress(self, text: str, fraction: float | None) -> None:
        # Only a download can be cancelled; starting takes seconds.
        self.banner_line.progress(text, _("Cancel") if fraction is not None else None)

    @_idle
    def hide_model_progress(self) -> None:
        self.banner_line.hide_progress()

    @_idle
    def show_warming(self, on: bool) -> None:
        """The long first reading of the prompt: the owl says why the answer waits (#410)."""
        text = _("The owl is waking up… about half a minute more") if on else None
        self.banner_line.warming(text)

    @_idle
    def show_status(self, text: str | None) -> None:
        """What the model is doing before its answer starts, in the banner, never in the answer."""
        self.banner_line.status(text)

    # -- ChatView -----------------------------------------------------------

    def _bubble(self, text: str, kind: str, caption: str | None = None) -> Gtk.Label:
        self._caption_label = None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_halign(Gtk.Align.END if kind == "user" else Gtk.Align.START)
        if caption:
            small = Gtk.Label(label=caption, xalign=0)
            small.add_css_class("caption")
            small.add_css_class("dim-label")
            box.append(small)
            self._caption_label = small
        label = Gtk.Label(label=text, wrap=True, xalign=0, selectable=True, max_width_chars=48)
        label.add_css_class("bubble")
        label.add_css_class(kind)
        # Who said it: shown only in the minimal mode, where there are no bubbles.
        who = Gtk.Label(label=_("You:") if kind == "user" else "Gloxi:", valign=Gtk.Align.START)
        who.add_css_class("vilna-who")
        row = Gtk.Box(spacing=6)
        row.append(who)
        row.append(label)
        box.append(row)
        line = (box, small if caption else None, who, kind)
        self._lines.append(line)
        self._show_line(*line)
        self._add_message(box)
        return label

    def _show_line(
        self, box: Gtk.Box, caption: Gtk.Label | None, who: Gtk.Label, kind: str
    ) -> None:
        """A bubble, or in the minimal mode a plain line «You: …» (brief 10.4)."""
        minimal = self.prefs.size == "compact"
        box.set_halign(Gtk.Align.START if minimal or kind != "user" else Gtk.Align.END)
        if caption is not None:
            caption.set_visible(not minimal)
        who.set_visible(minimal)

    def _add_message(self, widget: Gtk.Widget) -> None:
        self.empty.set_visible(False)
        self.messages.append(widget)
        GLib.idle_add(self._scroll_to_end)

    def _scroll_to_end(self) -> bool:
        adj = self.scroller.get_vadjustment()
        adj.set_value(adj.get_upper())
        return False

    def show_user_message(self, text: str) -> None:
        self._bubble(text, "user")

    def start_answer(self, label: str) -> None:
        self._answer_label = self._bubble("…", "assistant", caption=label)
        self._answer_text = ""

    @_idle
    def show_origin(self, text: str) -> None:
        """Who wrote the answer and what came from the internet, under the bubble."""
        if self._answer_label is None or not self._answer_text:
            return
        small = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=48)
        small.add_css_class("caption")
        small.add_css_class("dim-label")
        self._answer_label.get_parent().get_parent().append(small)
        self._scroll_to_end()

    def mark_place(self, place: str) -> None:
        """Colour the caption of the answer just started by where it is thought."""
        if self._caption_label is not None and place in where.PLACES:
            self._caption_label.add_css_class(f"where-{place}")

    def mark_answer(self, mark: dict) -> None:
        """The answer just started is the model's: say so to AT-SPI (ADR 0033).

        Not through ``_idle``: it comes on the main loop right after
        ``start_answer``, and a short answer may finish before an idle call.
        """
        if self._answer_label is not None and mark.get("ai_generated"):
            self._answer_label.update_property(
                [Gtk.AccessibleProperty.DESCRIPTION], [_(ai_notice.WRITTEN_BY_AI)]
            )
            self._answer_label.add_css_class("ai-generated")

    @_idle
    def append_answer(self, piece: str) -> None:
        self._answer_text += piece
        if piece and self.owl_states.busy and not self.owl_states.answering:
            self._owl(OwlStates.got_piece)
        if self._answer_label is not None:
            self._answer_label.set_text(self._answer_text)
        self._scroll_to_end()

    @_idle
    def finish_answer(self, quiet: bool = False) -> None:
        if self._answer_label is not None and not self._answer_text:
            self._answer_label.get_parent().get_parent().set_visible(False)
        # The kept conversation shown again is not news, and a scheduled message
        # is not spoken: it may name appointments aloud.
        news = self._answer_text and not self.replaying
        if self._answer_label is not None and news and self.voice is not None and not quiet:
            self.voice.speak(self._answer_text)
        if self._answer_label is not None and news:
            self.chime.answered(self.is_active())
            self._announce_answer(self._answer_text)
        self._answer_label = None

    def _announce_answer(self, text: str) -> None:
        """Say the finished answer to the screen reader, once and whole.

        A GTK label that grows says nothing to Orca. As in the side panel:
        only an answer the person is waiting for (the window has the focus or
        sent the message). Not while Gloxi reads it aloud: two voices at once.
        The window says it, not the bubble: GTK (4.14 and 4.24 alike) drops
        the announcement of a widget no screen reader has looked at yet.
        """
        wanted = self._waited_for()
        self._asked = False
        if not wanted or (self.voice is not None and self.voice.speaking):
            return
        self._say(f"Gloxi: {text}")

    def _waited_for(self) -> bool:
        """Whether the person waits for what comes now (and it is not the kept history)."""
        return not self.replaying and (self._asked or self.is_active())

    def _say(self, text: str, *, urgent: bool = False) -> None:
        """Tell the screen reader what appears away from the focus, from the window."""
        if hasattr(self, "announce"):  # GTK 4.14+
            priority = Gtk.AccessibleAnnouncementPriority
            self.announce(text, priority.HIGH if urgent else priority.MEDIUM)

    @_idle
    def show_error(self, text: str) -> None:
        self._owl(OwlStates.failed)
        self.chime.failed()
        self.toasts.add_toast(Adw.Toast(title=text, timeout=6))
        # A toast is silent too: Orca 50 with libadwaita 1.9 said nothing.
        if self._waited_for():
            self._say(text)

    @_idle
    def show_note(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=text, timeout=4))
        if self._waited_for():
            self._say(text)

    @_idle
    def show_action(self, card: dict) -> None:
        """An action card in the conversation (gloxi.gui.cards)."""
        view = card_view(card)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.add_css_class("vilna-action-card")
        box.add_css_class(view.status)
        head = Gtk.Box(spacing=8)
        title = Gtk.Label(label=view.title, xalign=0, wrap=True, max_width_chars=40)
        title.add_css_class("heading")
        title.set_hexpand(True)
        head.append(title)
        status = Gtk.Label(label=view.status_label, valign=Gtk.Align.START)
        status.add_css_class("vilna-status")
        status.add_css_class(view.status)
        head.append(status)
        box.append(head)
        for text, css in ((view.target, "target"), (view.detail, "dim-label")):
            if text:
                line = Gtk.Label(label=text, xalign=0, wrap=True, selectable=True)
                line.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                line.set_max_width_chars(48)
                line.add_css_class(css)
                box.append(line)
        if view.warnings:
            # Keros found something in the content: its own block, no panic.
            warn = Gtk.Box(spacing=8)
            warn.add_css_class("vilna-warning")
            icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
            icon.set_valign(Gtk.Align.START)
            warn.append(icon)
            words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            heading = Gtk.Label(label=_("Suspicious content"), xalign=0)
            heading.add_css_class("title")
            words.append(heading)
            for w in view.warnings:
                words.append(Gtk.Label(label=w, xalign=0, wrap=True))
            strict = _("Sandro checks Gloxi's next actions more strictly.")
            words.append(Gtk.Label(label=strict, xalign=0, wrap=True))
            warn.append(words)
            box.append(warn)
        for path in view.files:
            box.append(self._found_file_row(path))
        self._add_message(box)
        self._announce_card(view)

    def _announce_card(self, view: CardView) -> None:
        """Say a card, which never takes the focus: done or refused, and Sandro's warning."""
        if not self._waited_for():
            return
        said = [f"{view.title}: {view.status_label}"]
        if view.status != "done" and view.detail:
            said.append(view.detail)
        if view.warnings:
            strict = _("Sandro checks Gloxi's next actions more strictly.")
            said += [_("Suspicious content"), *view.warnings, strict]
        self._say(". ".join(s.rstrip(".") for s in said) + ".", urgent=bool(view.warnings))

    def _found_file_row(self, path: str) -> Gtk.Box:
        """A found file with "Open" and "Show in folder" (the file selected there)."""
        row = Gtk.Box(spacing=6)
        name = Gtk.Label(
            label=os.path.basename(path), xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE
        )
        name.set_hexpand(True)
        name.set_tooltip_text(path)
        row.append(name)
        launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(path))
        for label, action in (
            (_("Open"), lambda: launcher.launch(self, None, None, None)),
            (_("Show in folder"), lambda: launcher.open_containing_folder(self, None, None, None)),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", lambda _b, run=action: run())
            row.append(button)
        return row

    @_idle
    def open_uri(self, url: str) -> None:
        # Through the OpenURI portal in Flatpak; the address is also in the chat.
        Gtk.UriLauncher.new(url).launch(self, None, None, None)

    @_idle
    def launch_app(self, app_id: str) -> None:
        # Only the providers' own VPN apps (ADR 0027): Gloxi never starts
        # anything else on someone's say-so.
        if app_id not in LAUNCHABLE:
            return
        for desktop_id in DESKTOP_IDS[app_id]:
            info = Gio.DesktopAppInfo.new(f"{desktop_id}.desktop")
            if info is not None:
                break
        else:
            self.show_error(_("The app {app} is not installed.").format(app=app_id))
            return
        try:
            info.launch([], None)
        except GLib.Error as exc:
            self.show_error(str(exc))

    @_idle
    def set_busy(self, busy: bool) -> None:
        self._owl(lambda s: s.set_busy(busy))
        self.send_button.set_sensitive(not busy)
        if not busy:
            self.entry.grab_focus()


# A question from the command line is at most this long; more is cut.
MAX_ASK = 2000


class GloxiApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self._clients: list[ChatClient] = []
        self._shortcut: GlobalShortcut | None = None
        self._bind_waiting = False
        # `gloxi-gtk --toggle`: what a key of one's own runs where the
        # GlobalShortcuts portal is missing (ADR 0023, section 5).
        self.add_main_option(
            "toggle",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("Show Gloxi, or hide it if it is in front"),
            None,
        )
        # `gloxi-gtk --window`: the panel's button. A plain launch opens the side
        # panel when it is on, so asking for the window needs its own way (#1160).
        self.add_main_option(
            "window",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("Open the Gloxi window"),
            None,
        )
        # `gloxi-gtk --vpn`: the desktop action the Vilna Shell extension
        # runs after a login page of a Wi-Fi network (ADR 0027, section 6).
        self.add_main_option(
            "vpn",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("Show Gloxi and talk about a VPN"),
            None,
        )
        # `gloxi-gtk --ask TEXT`: a question from the Gloxi widget on the
        # Vilna desktop (shell-extension, part (з)).
        self.add_main_option(
            "ask",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.STRING,
            _("Show Gloxi and ask it a question"),
            _("TEXT"),
        )
        # `gloxi-gtk --dictate`: speak, and the text goes to the clipboard, for
        # any program (gui/dictation.py).
        self.add_main_option(
            "dictate",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            _("Dictate text to the clipboard"),
            None,
        )
        self._voice: voice_session.VoiceController | None = None
        self._dictation = None  # gui.dictation.Dictation, made at the first use
        self._styled = False
        self._child_notice: Adw.ApplicationWindow | None = None

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        options = command_line.get_options_dict()
        if child.blocked(os.getuid()):
            # Before every way in: a plain launch goes to the Shell's side
            # panel and would never reach the window (ADR 0042).
            self._show_child_notice()
        elif options.contains("window"):
            self.activate()
        elif options.contains("toggle"):
            self.toggle()
        elif options.contains("dictate"):
            self.dictate()
        elif options.contains("vpn"):
            self.talk_about_vpn()
        elif options.contains("ask"):
            question = options.lookup_value("ask", GLib.VariantType.new("s"))
            self.ask(question.unpack() if question else "")
        else:
            shell = vilna_shell.connect()
            if shell is not None and shell.side_panel:
                # A plain launch (app grid, autostart) with the Shell's side
                # panel on opens the panel, not a second Gloxi window beside it.
                shell.use_side_panel(True)
            else:
                self.activate()
        return 0

    def talk_about_vpn(self) -> None:
        """Bring Gloxi up with the VPN talk, as if the person typed /vpn."""
        self.activate()
        window = self._chat_window()
        if window is not None:
            window.controller.submit("/vpn")

    def ask(self, question: str) -> None:
        """Bring Gloxi up and send a question, as if the person typed it."""
        self.activate()
        text = question.strip()[:MAX_ASK]
        window = self._chat_window()
        if text and window is not None:
            window.controller.submit(text)

    def _chat_window(self) -> ChatWindow | None:
        """The conversation window; the dictation window is not it."""
        return next((w for w in self.get_windows() if isinstance(w, ChatWindow)), None)

    def dictate(self, token: str = "") -> None:
        """Open the dictation window, or end the phrase it is hearing."""
        from gloxi.gui.dictation import Dictation

        self._style_display()
        if self._dictation is None:
            self._dictation = Dictation(self, available=voice_available())
        self._dictation.trigger(token)

    @property
    def chat_voice(self) -> voice_session.VoiceController | None:
        return self._voice

    def _show_child_notice(self) -> None:
        """Why there is no Gloxi here; closing the window ends the application."""
        if self._child_notice is not None and self._child_notice.get_application() is not None:
            self._child_notice.present()
            return
        notice = Adw.ApplicationWindow(application=self, title="Gloxi")
        notice.set_default_size(420, 260)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(Adw.HeaderBar())
        label = Gtk.Label(
            label=child.blocked_message(),
            wrap=True,
            margin_top=24,
            margin_bottom=24,
            margin_start=24,
            margin_end=24,
            vexpand=True,
        )
        box.append(label)
        notice.set_content(box)
        self._child_notice = notice
        notice.present()

    def do_activate(self) -> None:
        if child.blocked(os.getuid()):
            self._show_child_notice()
            return
        window = self._chat_window()
        if window is None:
            window = self._build_window()
        if window is not None:
            window.present()
            self._bind_shortcut()

    def toggle(self) -> None:
        """Hide Gloxi when it is in front; otherwise bring it up, ready to type.

        With the Shell's side panel on (stage B), the key opens and closes
        the panel instead, and this window stays as it is.
        """
        shell = vilna_shell.connect()
        if shell is not None and shell.side_panel:
            shell.toggle_side_panel()
            return
        window = self._chat_window()
        if window is not None and window.get_visible() and window.is_active():
            window.set_visible(False)  # the conversation stays as it is
            return
        self.activate()
        window = self._chat_window()
        if window is not None:
            window.entry.grab_focus()

    def _bind_shortcut(self) -> None:
        """Ask for the key when the person is not typing: GNOME's window takes the focus."""
        if self._shortcut is not None or self._bind_waiting:
            return
        self._bind_waiting = True
        GLib.timeout_add_seconds(3, self._bind_when_quiet)

    def _bind_when_quiet(self) -> bool:
        window = self._chat_window()
        if window is not None and person_is_busy(window.entry.get_text(), window.controller.busy):
            return True  # try again in a few seconds
        self._bind_waiting = False
        self._start_shortcut()
        return False

    def _start_shortcut(self) -> None:
        if self._shortcut is not None:
            return
        self._shortcut = GlobalShortcut(
            on_activated=self.toggle,
            on_dictate=self.dictate if voice_available() else None,
            on_unavailable=lambda: print(
                f"gloxi: no global shortcut; bind a key to: {FALLBACK_COMMAND}", file=sys.stderr
            ),
        )
        self._shortcut.start()

    def _style_display(self) -> None:
        """Gloxi's icons and Vilna's style, once, before the first window."""
        if self._styled:
            return
        self._styled = True
        # Running from a source checkout: the owl from data/icons.
        icons = Path(__file__).resolve().parents[3] / "data" / "icons"
        if icons.is_dir():
            Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(icons))
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        style.install()  # Vilna's colours and components (docs/design/style)

    def _enable_voice(self, window: ChatWindow) -> None:
        """The microphone and reading aloud are the window's own, with or without gloxid."""
        if voice_available():
            self._voice = voice_session.VoiceController(window, prefs=voice_session.load_prefs())
            window.enable_voice(self._voice)

    def _build_window(self) -> ChatWindow | None:
        if self._dictation is not None:
            self._dictation.release_hold()  # the conversation window keeps the app now
        try:
            settings = check_addresses(load_settings())
        except ConfigError as exc:
            print(f"gloxi: {exc}", file=sys.stderr)
            self.quit()
            return None
        self._style_display()
        sock = service_socket()
        if sock.exists():
            # Vilna: the conversation, the models and Sandro are gloxid's.
            window = ChatWindow(
                self, None, shell=vilna_shell.connect(), prefs=panel.load_prefs(), service=sock
            )
            window.enable_programs(RemotePrograms(sock))
            self._enable_voice(window)
            GLib.idle_add(lambda: window.controller.offer_intro() and False)
            return window
        in_child = child.mark_of(os.getuid()) is not None
        if in_child:
            settings = child.restrict(settings)
        local = ChatClient(settings.local)
        cloud = ChatClient(settings.cloud) if settings.cloud else None
        self._clients = [c for c in (local, cloud) if c]
        router = Router(local, cloud, settings.router, guard_factory=guard_factory(settings.router))
        self._sandro = start_if_needed(settings.tools_enabled)
        self._tools = file_tools(
            settings.tools_enabled, picker=settings.tools_picker, own=settings.tools_own
        )
        if self._tools is not None:
            self._tools.vilna_programs_only = in_child
        conversation = Conversation(
            router,
            settings.system_prompt,
            tools=self._tools,
            help_mode=settings.chat_help,
            language_hint=settings.chat_language_hint,
            remember_refusals=settings.chat_remember_refusals,
            morning_digest=settings.tools_morning_digest,
            why_flow=settings.tools_why_flow,
            scam_check=settings.tools_scam_check,
            official_letters=settings.tools_official_letter,
            memory=memory_store.from_settings(settings),
            recipes=settings.tools_recipes,
            freelance_recipes=settings.tools_freelance,
            compound_requests=settings.tools_compound,
            translator=freelance.madlad_translator(settings.translate_engine)
            if settings.tools_freelance
            else None,
            action_log=settings.tools_action_log,
            usage_log=UsageLog() if settings.tools_usage_log else None,
            say_denial=True,
            live_data=settings.chat_live_data,
            network_live_data=settings.network_live_data,
            session_permission=settings.network_session_permission,
            ui_lang=lang_hint.ui_language(os.environ),
        )
        self._intro = backup_intro(settings.tools_enabled)
        self._vpn = vpn_intro(settings.tools_enabled)
        window = ChatWindow(
            self,
            conversation,
            self._intro,
            shell=vilna_shell.connect(),
            prefs=panel.load_prefs(),
            vpn=self._vpn,
        )
        if self._sandro is not None:
            window.enable_folders(self._sandro, self._tools)
        catalogue = None if in_child else programs(settings.tools_enabled)
        if catalogue is not None:
            window.enable_programs(catalogue)
        self._enable_voice(window)
        self._model_setup = window.model_setup = ModelSetup(settings, window)
        window.controller.model_declined = lambda: self._model_setup.declined
        self._model_setup.on_started = window.controller.warm
        self._model_setup.model_busy = lambda: window.controller.conversation.busy
        self._model_setup.begin()
        # Gloxi for other programs (ADR 0016), if the person turned it on in [apps].
        self._endpoint = endpoint.start_from_settings(settings)
        GLib.idle_add(lambda: window.controller.offer_intro() and False)
        return window

    def do_shutdown(self) -> None:
        if self._shortcut is not None:
            self._shortcut.stop()
        for client in getattr(self, "_clients", []):
            client.close()
        window = self._chat_window()
        if window is not None and isinstance(window.controller, RemoteController):
            window.controller.close()
        if getattr(self, "_tools", None):
            self._tools.close()
        if getattr(self, "_intro", None):
            self._intro.close()
        if getattr(self, "_vpn", None):
            self._vpn.close()
        if getattr(self, "_endpoint", None):
            self._endpoint.stop()
        if getattr(self, "_model_setup", None):
            self._model_setup.stop()
        if self._dictation is not None:
            self._dictation.stop()
        if self._voice is not None:
            self._voice.stop()
        if getattr(self, "_sandro", None):
            self._sandro.stop()
        Adw.Application.do_shutdown(self)


def voice_available() -> bool:
    """The voice engine and GStreamer are installed (always in the Flatpak)."""
    import importlib.util

    if importlib.util.find_spec("sherpa_onnx") is None:
        return False
    try:
        gi.require_version("Gst", "1.0")
    except ValueError:
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    setup()
    crash.install()
    GLib.set_application_name("Gloxi")
    app = GloxiApp()
    # Closing the terminal or `kill` must stop the model and Sandro too:
    # quitting runs do_shutdown, which stops them.
    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, _quit, app)
    return app.run(sys.argv if argv is None else argv)


def _quit(app: Adw.Application) -> bool:
    app.quit()
    return GLib.SOURCE_REMOVE


if __name__ == "__main__":
    raise SystemExit(main())
