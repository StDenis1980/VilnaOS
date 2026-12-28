# SPDX-License-Identifier: GPL-3.0-or-later
"""The action card and the reason in the person's language (#954)."""

import tomllib
from pathlib import Path

import pytest

from gloxi import tools
from gloxi.gui import cards

# The titles are Sandro's translations; the gloxi RPM build runs without the package.
sandro_i18n = pytest.importorskip("sandro.i18n")

MANIFEST = Path(sandro_i18n.__file__).parent / "manifests" / "org.vilna.mcp.files.toml"


@pytest.fixture
def ukrainian(monkeypatch):
    monkeypatch.setenv("LANGUAGE", "uk")
    monkeypatch.setattr(sandro_i18n, "_catalog", sandro_i18n.load(["uk"]))


def test_files_titles_are_the_manifest_summaries():
    operations = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))["operations"]
    for name, title in tools.FILE_TITLES.items():
        assert operations[name]["summary"] == title


def test_the_card_names_the_action_in_the_persons_language(ukrainian):
    outcome = tools.ToolOutcome(
        "set_color_scheme",
        None,
        "denied",
        "denied_timeout",
        "the user did not answer in time",
        "{}",
        label="settings",
        title="Switch between the light and the dark style",
    )
    view = cards.card_view(outcome.card())
    assert "set_color_scheme" not in view.title
    assert view.title != outcome.title
    assert "set_color_scheme" not in outcome.summary()


def test_an_english_reason_is_not_shown_in_a_ukrainian_window(ukrainian):
    told = tools.person_reason("To change the date in the file", "Change a file")
    assert told == "Змінити файл"
    kept = "Щоб змінити дату у файлі"
    assert tools.person_reason(kept, "Change a file") == kept
