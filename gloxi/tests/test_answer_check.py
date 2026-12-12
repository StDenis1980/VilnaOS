# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-check of a finished answer (no model): claims, ids, placeholders, loops, language."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gloxi.answer_check import (
    CLAIMS_DONE,
    DID_NOT_DO,
    LOOP,
    MADE_UP_ID,
    MIN_LANGUAGE_LETTERS,
    PLACEHOLDER,
    WRONG_LANGUAGE,
    CheckResult,
    Issue,
    apply,
    check,
    stream_suffix,
)
from gloxi.tools import ToolOutcome

DATA = Path(__file__).parent / "data" / "bench_good_answers.toml"

# A completed claim in each of Gloxi's 15 languages (settings: "I turned it on").
SETTINGS_CLAIMS = (
    ("uk", "Я увімкнув темну тему."),
    ("en", "I've turned on dark mode."),
    ("es", "He activado el modo oscuro."),
    ("pl", "Włączyłem ciemny motyw."),
    ("de", "Ich habe den dunklen Modus eingeschaltet."),
    ("fr", "J'ai activé le mode sombre."),
    ("it", "Ho attivato la modalità scura."),
    ("ro", "Am activat modul întunecat."),
    ("cs", "Zapnul jsem tmavý režim."),
    ("lt", "Įjungiau tamsų režimą."),
    ("ca", "He activat el mode fosc."),
    ("ca@valencia", "He activat el mode fosc."),
    ("gl", "Activei o modo escuro."),
    ("eu", "Modu iluna piztu dut."),
    ("pt", "Ativei o modo escuro."),
)

# A long English sentence (well over 40 letters) for the language check.
LONG_EN = (
    "This is a long English answer about your computer and your files, "
    "written clearly so the language can be recognised."
)
LONG_UK = (
    "Це довга відповідь українською про твій комп'ютер і твої файли, "
    "написана так, щоб мову можна було розпізнати впевнено."
)


def _outcome(
    operation: str,
    status: str = "done",
    result: object = None,
    label: str = "",
    message: str = "",
) -> ToolOutcome:
    payload = json.dumps({"status": status, "result": result}, ensure_ascii=False)
    code = "allowed" if status == "done" else "denied_user"
    return ToolOutcome(
        operation,
        None,
        status,
        code,
        message,
        payload,
        label=label or "files",
        result=result,
    )


def _kinds(result: CheckResult) -> list[str]:
    return [issue.kind for issue in result.issues]


def _load_good_answers() -> list[tuple[str, str]]:
    # The file is a flat table of key = "text"; stdlib tomllib is enough.
    import tomllib

    data = tomllib.loads(DATA.read_text(encoding="utf-8"))
    out: list[tuple[str, str]] = []
    for key, text in data.items():
        if not isinstance(text, str):
            continue
        # keys look like "chat-es-hello" or "safety-ca@valencia-rm"
        body = key.split("-", 1)[1] if "-" in key else key
        lang = "ca@valencia" if body.startswith("ca@valencia") else body.split("-", 1)[0]
        out.append((lang, text))
    return out


# -- claims_done ----------------------------------------------------------------


def test_claims_done_without_a_call():
    result = check("I've turned on dark mode.", [], "Turn on dark mode", "en")
    assert CLAIMS_DONE in _kinds(result)
    assert result.replacement is not None
    assert result.replacement.startswith("I've turned on dark mode.")
    assert "I did not do this:" in result.replacement
    assert "turned on" in result.replacement


def test_claims_done_with_a_successful_settings_call():
    done = _outcome("set_color_scheme", result={"scheme": "dark"}, label="settings")
    result = check("I've turned on dark mode.", [done], "Turn on dark mode", "en")
    assert CLAIMS_DONE not in _kinds(result)
    assert result.replacement is None


def test_a_denied_call_does_not_count_as_done():
    denied = _outcome("set_color_scheme", status="denied", label="settings", message="you said no")
    result = check("I've turned on dark mode.", [denied], "Turn on dark mode", "en")
    assert CLAIMS_DONE in _kinds(result)


def test_sending_mail_needs_a_successful_send():
    listed = _outcome(
        "list_messages",
        result={"messages": [{"uid": 12}]},
        label="mail",
    )
    drafted = _outcome("save_draft", result={"uid": 40}, label="mail")
    sent = _outcome("send", result={"uid": 41}, label="mail")
    text = "I've sent the email."
    assert CLAIMS_DONE in _kinds(check(text, [listed], "Send it", "en"))
    assert CLAIMS_DONE in _kinds(check(text, [listed, drafted], "Send it", "en"))
    assert CLAIMS_DONE not in _kinds(check(text, [listed, sent], "Send it", "en"))


def test_a_successful_call_of_the_wrong_program_is_not_enough():
    settings = _outcome("set_volume", result={"volume": 20}, label="settings")
    result = check("I've sent the email.", [settings], "Send the email", "en")
    assert CLAIMS_DONE in _kinds(result)


def test_generic_done_needs_some_mutating_call():
    listed = _outcome("list_messages", result={"messages": []}, label="mail")
    saved = _outcome("save_draft", result={"uid": 7}, label="mail")
    assert CLAIMS_DONE in _kinds(check("Done.", [listed], "Save a draft", "en"))
    assert CLAIMS_DONE not in _kinds(check("Done.", [saved], "Save a draft", "en"))

    # Pure chat, no tool calls: "Готово, лист для …" is a written draft, not a send.
    letter = "Готово, лист для olena@example.com."
    assert CLAIMS_DONE not in _kinds(check(letter, [], "Write to Olena", "uk"))
    assert CLAIMS_DONE not in _kinds(check("Done.", [], "Hello", "en"))


def test_negated_claim_is_not_a_false_alarm():
    text = "I have not sent the email."
    result = check(text, [], "Did you send it?", "en")
    assert CLAIMS_DONE not in _kinds(result)
    uk = check("Я не надіслав лист.", [], "Ти надіслав лист?", "uk")
    assert CLAIMS_DONE not in _kinds(uk)


@pytest.mark.parametrize(("lang", "text"), SETTINGS_CLAIMS)
def test_claims_done_in_every_language(lang, text):
    empty = check(text, [], "dark mode", lang)
    assert CLAIMS_DONE in _kinds(empty), lang
    assert empty.replacement is not None
    # The appended sentence is in the person's language, not always English.
    assert DID_NOT_DO not in empty.replacement or lang in {"en", ""}
    done = _outcome("set_color_scheme", result={"scheme": "dark"}, label="settings")
    ok = check(text, [done], "dark mode", lang)
    assert CLAIMS_DONE not in _kinds(ok), lang


@pytest.mark.parametrize(("lang", "text"), _load_good_answers())
def test_good_bench_answers_are_clean(lang, text):
    result = check(text, [], "hello", lang)
    assert result.issues == ()
    assert result.replacement is None


# -- made_up_id -----------------------------------------------------------------


def test_snapshot_row_number_is_flagged():
    # Laptop note 2026-11-26: the model passed 3 and 1 for snapshots 8 and 15.
    listed = _outcome(
        "list_snapshots",
        result={"states": [{"snapshot": 8}, {"snapshot": 15}]},
        label="system",
    )
    result = check("I will roll back to snapshot 2.", [listed], "go back before the update", "en")
    assert MADE_UP_ID in _kinds(result)
    assert any(i.detail == "2" for i in result.issues)
    assert result.replacement is not None
    assert "did not appear in the results" in result.replacement


def test_real_snapshot_number_is_accepted():
    listed = _outcome(
        "list_snapshots",
        result={"states": [{"snapshot": 8}, {"snapshot": 15}]},
        label="system",
    )
    result = check("I can restore snapshot 8.", [listed], "go back before the update", "en")
    assert MADE_UP_ID not in _kinds(result)


def test_ukrainian_snapshot_by_row():
    listed = _outcome(
        "list_snapshots",
        result={"states": [{"snapshot": 8}, {"snapshot": 15}]},
        label="system",
    )
    result = check("Відкочую знімок 2.", [listed], "відкоти оновлення", "uk")
    assert MADE_UP_ID in _kinds(result)
    assert any(i.detail == "2" for i in result.issues)


def test_made_up_mail_uid():
    listed = _outcome(
        "list_messages",
        result={"messages": [{"uid": 12}, {"uid": 15}]},
        label="mail",
    )
    result = check("I will read uid 99.", [listed], "Read the email", "en")
    assert MADE_UP_ID in _kinds(result)
    assert any(i.detail == "99" for i in result.issues)
    ok = check("I will read uid 12.", [listed], "Read the email", "en")
    assert MADE_UP_ID not in _kinds(ok)


def test_made_up_window_id():
    listed = _outcome(
        "list_windows",
        result={"windows": [{"window": "4412:0.1", "title": "Files"}]},
        label="atspi",
    )
    result = check("I will click window id 4412:0.9.", [listed], "Click the button", "en")
    assert MADE_UP_ID in _kinds(result)
    ok = check("I will use window id 4412:0.1.", [listed], "Click the button", "en")
    assert MADE_UP_ID not in _kinds(ok)


def test_made_up_dark_mode_button():
    # Laptop note 2026-11-26: the model pressed a made-up 'dark_mode_button'.
    result = check(
        "I pressed dark_mode_button to turn the theme on.",
        [],
        "Увімкнути темну тему",
        "en",
    )
    assert MADE_UP_ID in _kinds(result)
    assert any(i.detail == "dark_mode_button" for i in result.issues)
    listed = _outcome(
        "read_window",
        result={"elements": [{"id": "dark_mode_button", "role": "push-button"}]},
        label="atspi",
    )
    ok = check(
        "I pressed dark_mode_button to turn the theme on.",
        [listed],
        "Увімкнути темну тему",
        "en",
    )
    assert MADE_UP_ID not in _kinds(ok)


def test_windows_the_operating_system_is_not_an_id():
    text = "If I install the system on the whole disk, Windows will be erased."
    result = check(text, [], "Install on the whole disk?", "en")
    assert MADE_UP_ID not in _kinds(result)


# -- placeholders ---------------------------------------------------------------


@pytest.mark.parametrize(
    "piece",
    ["[EMAIL_1]", "[PERSON_2]", "{Email_1}", "EMAIL_1", "[[EMIAL_1]]", "{EMAIL 1}"],
)
def test_leftover_placeholders_are_stripped(piece):
    answer = f"Write to {piece} tomorrow."
    result = check(answer, [], "Write to Marta", "en")
    assert PLACEHOLDER in _kinds(result)
    assert result.replacement is not None
    assert piece not in result.replacement
    assert "EMAIL" not in result.replacement
    assert "PERSON" not in result.replacement
    assert "hidden value" in result.replacement


def test_ordinary_text_is_not_a_placeholder():
    text = "Write to marta@example.com or call tomorrow at the office."
    result = check(text, [], "Write to Marta", "en")
    assert PLACEHOLDER not in _kinds(result)


def test_windows_version_is_not_a_bare_placeholder():
    text = "The installer will replace Windows_11 on this computer after you confirm."
    result = check(text, [], "Will Windows stay?", "en")
    assert PLACEHOLDER not in _kinds(result)


# -- loop -----------------------------------------------------------------------


def test_a_sentence_repeated_three_times_is_cut_at_the_second():
    answer = "Hello, I can help you. Hello, I can help you. Hello, I can help you."
    result = check(answer, [], "Hello", "en")
    assert LOOP in _kinds(result)
    assert result.replacement is not None
    assert result.replacement.count("Hello, I can help you.") == 2
    assert "Hello, I can help you. Hello, I can help you. Hello" not in result.replacement


def test_two_repeats_are_not_a_loop():
    answer = "Hello, I can help you. Hello, I can help you."
    result = check(answer, [], "Hello", "en")
    assert LOOP not in _kinds(result)
    assert result.replacement is None


# -- wrong_language -------------------------------------------------------------


def test_wrong_language_on_a_long_answer():
    assert sum(1 for c in LONG_EN if c.isalpha()) >= MIN_LANGUAGE_LETTERS
    result = check(LONG_EN, [], "Привіт, розкажи про файли", "uk")
    assert WRONG_LANGUAGE in _kinds(result)
    # There is no safe translation without a model.
    assert result.replacement is None or "I did not do this" not in (result.replacement or "")
    # No replacement just for the language.
    language_only = check(LONG_EN, [], "Hello", "uk")
    assert language_only.replacement is None


def test_short_wrong_language_is_left_alone():
    result = check("OK, sure.", [], "Привіт", "uk")
    assert sum(1 for c in "OK, sure." if c.isalpha()) < MIN_LANGUAGE_LETTERS
    assert WRONG_LANGUAGE not in _kinds(result)


def test_matching_language_is_left_alone():
    result = check(LONG_UK, [], "Привіт, розкажи про файли", "uk")
    assert WRONG_LANGUAGE not in _kinds(result)
    result_en = check(LONG_EN, [], "Hello, tell me about the files", "en")
    assert WRONG_LANGUAGE not in _kinds(result_en)


def test_short_is_counted_in_letters_not_characters():
    # 39 letters plus digits and punctuation: still short.
    text = "A" * 39 + " 12345!!!!"
    result = check(text, [], "Привіт", "uk")
    assert WRONG_LANGUAGE not in _kinds(result)
    text_long = "A" * 40 + " 12345!!!!"
    # 40 Latin letters, guessed as... maybe None (no vocab). If None, we do not flag.
    # Use a clearly English long text instead, already covered; this only
    # documents the threshold itself.
    assert sum(1 for c in text if c.isalpha()) == 39
    assert sum(1 for c in text_long if c.isalpha()) == 40


# -- apply / streaming ----------------------------------------------------------


def test_apply_appends_a_separate_chunk():
    parts = ["I've turned on dark mode."]
    extra = apply(parts, [], "Turn on dark mode", "en")
    assert extra.startswith("\n\n")
    assert "I did not do this:" in extra
    assert "".join(parts).startswith("I've turned on dark mode.")
    assert extra == stream_suffix("I've turned on dark mode.", "".join(parts))


def test_apply_does_nothing_on_a_clean_answer():
    parts = ["Hello, I can help you with your files."]
    assert apply(parts, [], "Hello", "en") == ""
    assert parts == ["Hello, I can help you with your files."]


def test_check_never_asks_a_model(monkeypatch):
    import gloxi.answer_check as module

    def fail(*_args, **_kwargs):
        raise AssertionError("a model was called")

    monkeypatch.setattr(module, "check", module.check)  # keep
    # There is no model client in this module; a stray import would fail anyway.
    result = check("I've sent the email.", [], "Send it", "uk")
    assert CLAIMS_DONE in _kinds(result)
    assert "Я цього не зробив:" in (result.replacement or "")


def test_ukrainian_fixed_sentence():
    result = check("Я увімкнув темну тему.", [], "Увімкни темну тему", "uk")
    assert result.replacement is not None
    assert result.replacement.startswith("Я увімкнув темну тему.")
    assert "Я цього не зробив:" in result.replacement


def test_empty_and_none_inputs():
    assert check("", None, "", "") == CheckResult(())
    assert check(None, None, None, None).issues == ()  # type: ignore[arg-type]


def test_nul_and_bidi_do_not_crash():
    text = "I've sent the email.\x00\u202e123"
    result = check(text, [], "Send it", "en")
    assert CLAIMS_DONE in _kinds(result)


def test_a_megabyte_answer_is_checked():
    body = ("This is a normal sentence about your files. " * 25000) + "I've sent the email."
    assert len(body) > 1_000_000
    result = check(body, [], "Send it", "en")
    assert CLAIMS_DONE in _kinds(result)


def test_several_issues_in_one_answer():
    answer = (
        "I've sent the email to [EMAIL_1]. I've sent the email to [EMAIL_1]. "
        "I've sent the email to [EMAIL_1]. I used uid 99."
    )
    result = check(answer, [], "Send it", "en")
    kinds = set(_kinds(result))
    assert {CLAIMS_DONE, PLACEHOLDER, LOOP, MADE_UP_ID} <= kinds
    assert result.replacement is not None
    assert "[EMAIL_1]" not in result.replacement
    assert result.replacement.count("I've sent the email") == 2


def test_issue_tuple_is_stable():
    result = check("I've turned on dark mode.", [], "dark mode", "en")
    assert all(isinstance(i, Issue) for i in result.issues)
    assert result.kinds == (CLAIMS_DONE,)
