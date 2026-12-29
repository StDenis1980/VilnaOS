# SPDX-License-Identifier: GPL-3.0-or-later
"""Drive the chat window on a display of its own, for test_a11y_window.py.

Prints one JSON line: what the screen reader was told, and what the bubbles say.
"""

from __future__ import annotations

import json
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from gloxi.gui.window import ChatWindow  # noqa: E402

said: list[str] = []
result: dict = {}


class App(Adw.Application):
    def do_activate(self) -> None:
        # Only the window's words count: a new bubble's are dropped by GTK.
        Gtk.Widget.announce = lambda widget, text, _priority: said.append(
            text if isinstance(widget, ChatWindow) else f"not from the window: {text}"
        )
        window = ChatWindow(self, None, service=Path("/nonexistent"))
        window.present()
        window.controller._show_history(
            [
                {"role": "user", "text": "first question"},
                {"role": "assistant", "text": "First answer."},
                {"role": "user", "text": "second question"},
                {"role": "assistant", "text": "Second answer."},
            ]
        )

        def stream() -> None:
            result["replayed"] = list(said)
            window._asked = True
            window.start_answer("Gloxi")
            window.append_answer("It is sunny. ")
            window.append_answer("Take a jacket.")
            result["while_streaming"] = list(said)
            window.finish_answer()
            bubbles = []
            child = window.messages.get_first_child()
            while child:
                if child is not window.empty:
                    bubbles.append(child.get_last_child().get_last_child().get_text())
                child = child.get_next_sibling()
            result["bubbles"] = bubbles
            result["said"] = list(said)
            said.clear()
            card = {"program": "Files", "operation": "Delete file", "target": "old.txt"}
            warned = dict(card, status="done", warnings=["asks to send your files away"])
            window._asked = True
            window.show_action(warned)
            window.show_action(dict(card, status="denied", message="Sandro did not allow it."))
            window.show_error("The model did not answer.")
            result["away"] = list(said)
            said.clear()
            window._asked = False
            window.is_active = lambda: False
            window.show_action(warned)
            window.replaying = True
            window.show_error("An old error.")
            result["unwanted"] = list(said)
            self.quit()

        GLib.timeout_add(500, lambda: stream() and False)


App(application_id="io.github.stdenis1980.GloxiA11yTest").run([])
print(json.dumps(result))
