# SPDX-License-Identifier: GPL-3.0-or-later
"""The model download keeps the banner and its Cancel button (gui/model_banner.py)."""

from __future__ import annotations

from gloxi.gui.model_banner import ModelBanner


class FakeBanner:
    def __init__(self) -> None:
        self.title = ""
        self.button: str | None = None
        self.shown = False

    def set_title(self, title: str) -> None:
        self.title = title

    def set_button_label(self, label: str | None) -> None:
        self.button = label

    def set_revealed(self, revealed: bool) -> None:
        self.shown = revealed


def test_a_status_neither_covers_nor_hides_a_download() -> None:
    banner = FakeBanner()
    line = ModelBanner(banner)
    line.progress("Downloading", "Cancel")
    line.status("Calculating…")
    line.status(None)
    line.warming("Waking up")
    line.warming(None)
    assert (banner.title, banner.button, banner.shown) == ("Downloading", "Cancel", True)


def test_a_download_that_starts_during_a_status_stays_after_it() -> None:
    banner = FakeBanner()
    line = ModelBanner(banner)
    line.status("Calculating…")
    line.progress("Downloading", "Cancel")
    line.status(None)
    assert (banner.title, banner.shown) == ("Downloading", True)


def test_the_status_shows_and_leaves_when_nothing_else_is_there() -> None:
    banner = FakeBanner()
    line = ModelBanner(banner)
    line.progress("Starting", None)
    line.hide_progress()
    line.status("Calculating…")
    assert (banner.title, banner.button, banner.shown) == ("Calculating…", None, True)
    line.status(None)
    assert not banner.shown
