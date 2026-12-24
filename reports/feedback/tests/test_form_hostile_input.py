# SPDX-License-Identifier: GPL-3.0-or-later
"""What the form sends is what the person sees, and catalogues come only from the package."""

from __future__ import annotations

from vilna_feedback import texts as t
from vilna_feedback.form import Form


def test_a_catalogue_outside_the_package_is_never_read(tmp_path):
    evil = tmp_path / "evil.po"
    evil.write_text('msgid "Feedback about Vilna"\nmsgstr "PWNED"\n', encoding="utf-8")
    for code in (str(tmp_path / "evil"), "../" * 12 + str(tmp_path / "evil").lstrip("/")):
        assert t.catalog(code) == {}
        assert t.Texts(code)(t.TITLE) == t.TITLE


def test_a_language_with_a_hyphen_is_found():
    assert t.language({"LANGUAGE": "pt-BR"}) == "pt"


def test_unseen_signs_do_not_make_a_message():
    assert Form(text="  \x00 \u202e \u200b ").problem() == t.EMPTY_TEXT


def test_unseen_signs_are_not_sent():
    body = Form(text="до\u202eпобачення\x00", locale="uk").body()
    assert "\x00" not in body["text"] and "\u202e" not in body["text"]
    assert "побачення" in body["text"]


def test_an_unknown_locale_is_sent_as_english():
    assert Form(text="x", locale="../etc/passwd").body()["locale"] == "en"


def test_an_address_with_unseen_signs_or_too_long_is_refused():
    for contact in ("a\x00b@example.org", "a\u202eb@example.org", "a@" + "b" * 250 + ".org"):
        assert Form(text="x", reply=True, contact=contact).problem() == t.BAD_EMAIL
    assert Form(text="x", reply=True, contact="ana@example.org").problem() is None
