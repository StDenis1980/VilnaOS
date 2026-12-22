# SPDX-License-Identifier: GPL-3.0-or-later
"""Who may write into the window's one banner about the model.

The download of a model (with its Cancel button), the first warm-up and the status of an
answer share the banner. The download and start-up keep it: a status or the warm-up line
must neither write over them nor hide them when it ends. No GTK here, so it is tested
without a window.
"""

from __future__ import annotations

from typing import Protocol


class Banner(Protocol):
    def set_title(self, title: str) -> None: ...
    def set_button_label(self, label: str | None) -> None: ...
    def set_revealed(self, revealed: bool) -> None: ...


class ModelBanner:
    def __init__(self, banner: Banner) -> None:
        self._banner = banner
        self._progress = False  # a download or start-up has the banner
        self._line: str | None = None  # "warming" or "status", when that is shown

    def progress(self, text: str, button: str | None) -> None:
        self._progress, self._line = True, None
        self._show(text, button)

    def hide_progress(self) -> None:
        self._progress, self._line = False, None
        self._banner.set_revealed(False)

    def warming(self, text: str | None) -> None:
        self._say("warming", text)

    def status(self, text: str | None) -> None:
        self._say("status", text)

    def _say(self, kind: str, text: str | None) -> None:
        if self._progress:
            return
        if text is not None:
            self._line = kind
            self._show(text, None)
        elif self._line == kind:
            self._line = None
            self._banner.set_revealed(False)

    def _show(self, text: str, button: str | None) -> None:
        self._banner.set_title(text)
        self._banner.set_button_label(button)
        self._banner.set_revealed(True)
