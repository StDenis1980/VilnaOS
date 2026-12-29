# SPDX-License-Identifier: GPL-3.0-or-later
"""Dictation to the clipboard, for any program (``gloxi-gtk --dictate``).

On Wayland an ordinary program cannot type into another one's window, so the
text goes to the clipboard and the person pastes it with Ctrl+V: no ydotool,
no uinput, no input method of our own. Only a window that has the keyboard
may set the clipboard, so a small window listens, shows the text and says
whether it was really copied. Speech is recognised on this computer
(gloxi.voice, ADR 0015); the sound is never saved.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from gettext import gettext as _

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk  # noqa: E402

from gloxi.voice.session import WAKE_NET_LANGUAGES, VoiceController  # noqa: E402
from gloxi.voice.stt import IDLE_UNLOAD  # noqa: E402


def _idle(func):
    """Run a view callback on the GTK main loop, whatever thread calls it."""

    def wrapper(self, *args):
        if threading.current_thread() is threading.main_thread():
            func(self, *args)
        else:
            GLib.idle_add(lambda: func(self, *args) and False)

    return wrapper


class DictationWindow(Adw.ApplicationWindow):
    """One dictation: listening, recognising, then the text (a ``VoiceView``)."""

    def __init__(self, app: Adw.Application, on_again: Callable[[], None]) -> None:
        super().__init__(application=app, title=_("Dictation"), default_width=420)
        self.closed = False
        self.text = ""
        self.copied = False

        self.status = Gtk.Label(wrap=True, xalign=0, accessible_role=Gtk.AccessibleRole.STATUS)
        self.status.add_css_class("title-4")
        self.result = Gtk.Label(wrap=True, xalign=0, selectable=True, visible=False)
        self.note = Gtk.Label(wrap=True, xalign=0, visible=False)
        self.note.add_css_class("dim-label")
        self.progress = Gtk.ProgressBar(visible=False)
        self.progress.update_property([Gtk.AccessibleProperty.LABEL], [_("Dictation")])

        # One button to end the phrase or to start another one.
        self.main_button = Gtk.Button(label=_("Finish"), visible=False)
        self.main_button.add_css_class("suggested-action")
        self.main_button.connect("clicked", lambda *_a: on_again())
        self.copy_button = Gtk.Button(label=_("Copy"), visible=False)
        self.copy_button.connect("clicked", lambda *_a: self._copy())
        self.close_button = Gtk.Button(label=_("Cancel"))
        self.close_button.connect("clicked", lambda *_a: self.close())
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        for button in (self.close_button, self.copy_button, self.main_button):
            buttons.append(button)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(18)
        for child in (self.status, self.result, self.progress, self.note, buttons):
            box.append(child)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(Adw.HeaderBar())
        self.set_content(view)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

    def _on_key(self, _controller, keyval, _code, _state) -> bool:
        if keyval != 0xFF1B:  # Escape
            return False
        self.close()
        return True

    def _say(self, text: str) -> None:
        self.status.set_text(text)
        self.status.announce(text, Gtk.AccessibleAnnouncementPriority.MEDIUM)

    def _copy(self) -> None:
        """Only the window with the keyboard may set the clipboard on Wayland."""
        self.get_clipboard().set(self.text)
        self.copied = True
        self.copy_button.set_visible(False)
        self._say(
            _(
                "Copied. Close this window, then press Ctrl+V where you need the text "
                "(Ctrl+Shift+V in a terminal)."
            )
        )
        self.close_button.grab_focus()

    def show_text(self, text: str) -> None:
        self.text = text
        self.copied = False
        self.result.set_text(text)
        self.result.set_visible(True)
        self.main_button.set_label(_("Dictate again"))
        self.main_button.remove_css_class("suggested-action")
        self.main_button.set_visible(True)
        self.close_button.set_label(_("Close"))
        if self.is_active():
            self._copy()
        else:  # the person is in another window: do not claim what did not happen
            self.copy_button.set_visible(True)
            self._say(_("Click “Copy” to put the text on the clipboard."))

    # -- VoiceView (calls may come from a worker) ------------------------------

    @_idle
    def ask_voice_download(self, text: str, answer) -> None:
        def respond(_d, response) -> None:
            if not self.closed:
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
        self.status.set_text(text)  # percent after percent is not read aloud
        self.progress.set_visible(fraction is not None)
        if fraction is not None:
            self.progress.set_fraction(min(max(fraction, 0.0), 1.0))

    @_idle
    def hide_voice_progress(self) -> None:
        self.progress.set_visible(False)

    @_idle
    def set_listening(self, listening: bool) -> None:
        self.main_button.set_visible(listening)
        if not listening:
            return
        self.result.set_visible(False)
        self.copy_button.set_visible(False)
        self.main_button.set_label(_("Finish"))
        self.main_button.add_css_class("suggested-action")
        self.close_button.set_label(_("Cancel"))
        self._say(_("Listening… press again to finish (Esc to cancel)"))
        self.main_button.grab_focus()

    def set_wake_listening(self, listening: bool) -> None:
        pass  # dictation never waits for "Hey Gloxi"

    def set_speaking(self, speaking: bool) -> None:
        pass  # nothing is read aloud

    @_idle
    def put_dictation(self, text: str, send: bool) -> None:
        if not self.closed:
            self.show_text(text)

    @_idle
    def show_error(self, text: str) -> None:
        self._say(text)
        self._offer_again()

    @_idle
    def show_note(self, text: str) -> None:
        self._say(text)
        self._offer_again()

    def _offer_again(self) -> None:
        self.main_button.set_label(_("Dictate again"))
        self.main_button.set_visible(True)


class Dictation:
    """The application's dictation: one window at a time, one speech model."""

    def __init__(self, app, *, available: bool, controller=VoiceController) -> None:
        self.app = app
        self.available = available
        self._make = controller
        self.window: DictationWindow | None = None
        self.voice: VoiceController | None = None
        self._shared = False
        self._hold = 0  # the timer that lets the app quit again

    def trigger(self, token: str = "") -> None:
        """The key or ``--dictate``: open and listen, or end the phrase."""
        if self.window is None:
            self._open(token)
            return
        if token:
            self.window.set_startup_id(token)
        self.window.present()
        if self.voice is not None and not self.voice.downloading:
            self.voice.press_microphone()

    def _open(self, token: str) -> None:
        window = DictationWindow(self.app, self.trigger)
        window.connect("close-request", self._on_close)
        self.window = window
        if token:  # lets GNOME give the window the keyboard
            window.set_startup_id(token)
        window.present()
        if not self.available:
            window.show_note(_("Dictation is not available: this Gloxi has no speech recognition."))
            window.main_button.set_visible(False)
            window.close_button.set_label(_("Close"))
            return
        chat = self.app.chat_voice
        if chat is not None:
            chat.pause()  # one microphone at a time
            if chat.downloading:
                window.show_note(_("The voice models are still downloading."))
                return
        self.voice = self._controller(window, chat)
        if self.voice.lang in WAKE_NET_LANGUAGES:
            window.note.set_text(_("Speech recognition does not know your language yet."))
            window.note.set_visible(True)
        self.voice.press_microphone()

    def _controller(self, window: DictationWindow, chat) -> VoiceController:
        """A controller for this window; the speech model is loaded only once."""
        self._shared = chat is not None
        if chat is not None:
            recognizer = chat.recognizer
        else:
            recognizer = self.voice.recognizer if self.voice is not None else None
        return self._make(window, dictation_only=True, recognizer=recognizer)

    def _on_close(self, window: DictationWindow) -> bool:
        window.closed = True
        self.window = None
        if self.voice is not None:
            self.voice.abandon()
        chat = self.app.chat_voice
        if chat is not None:
            chat.resume_wake()
        else:
            # The app would quit with its last window: stay while the model is
            # worth keeping, so the next dictation starts at once.
            self.release_hold()
            self.app.hold()
            self._hold = GLib.timeout_add_seconds(int(IDLE_UNLOAD), self._expired)
        return False

    def _expired(self) -> bool:
        self._hold = 0
        if self.window is None and self.voice is not None and not self._shared:
            self.voice.recognizer.unload()
        self.app.release()
        return GLib.SOURCE_REMOVE

    def release_hold(self) -> None:
        if self._hold:
            GLib.source_remove(self._hold)
            self._hold = 0
            self.app.release()

    def stop(self) -> None:
        """Gloxi is closing."""
        if self.voice is not None:
            self.voice.abandon()
            self.voice.recognizer.unload()
