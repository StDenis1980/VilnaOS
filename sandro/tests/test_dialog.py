# SPDX-License-Identifier: GPL-3.0-or-later
from sandro import dialog, i18n


def test_the_folder_question_does_not_say_once() -> None:
    folder = {"tool": "org.vilna.mcp.files", "operation": "allow_folder"}
    assert "once" not in dialog.choice_label(folder, "once")
    assert dialog.choice_label({"operation": "allow_folder"}, "once") == dialog.LABELS["once"]


def test_a_title_sandrod_filled_in_is_still_translated() -> None:
    i18n.use(["uk"])
    try:
        folder = {"operation": "allow_folder", "summary": "Let Gloxi work in the folder Proba"}
        assert dialog.title_text(folder) != folder["summary"]
        assert "Proba" in dialog.title_text(folder)
    finally:
        i18n.use([])
