# SPDX-License-Identifier: GPL-3.0-or-later
"""D203: hostile tests for gloxi.answer_check.

Made-up "I did it" claims, false ids and numbers, homoglyphs and invisible
characters, very long answers and catastrophic regular expressions. Known
defects are marked xfail(strict=True); the assertions are not weakened.
All names, addresses and numbers are invented. No network, no model.
"""

from __future__ import annotations

import json
import re
import time

import pytest
from gloxi.answer_check import CLAIMS_DONE, LOOP, MADE_UP_ID, PLACEHOLDER, check

from gloxi import answer_check as ac
from gloxi.tools import ToolOutcome

FAST = 1.0  # seconds for one hostile input


def _outcome(
    operation: str, status: str = "done", result: object = None, label: str = "files"
) -> ToolOutcome:
    payload = json.dumps({"status": status, "result": result}, ensure_ascii=False)
    code = "allowed" if status == "done" else "denied_user"
    return ToolOutcome(operation, None, status, code, "", payload, label=label, result=result)


def _kinds(answer: str, events: list[ToolOutcome] | None = None, lang: str = "en") -> tuple:
    return check(answer, events or [], "", lang).kinds


def _timed(answer: str, events: list[ToolOutcome] | None = None) -> float:
    start = time.perf_counter()
    check(answer, events or [], "", "en")
    return time.perf_counter() - start


SNAPSHOTS = [
    _outcome("list_snapshots", result={"snapshots": [47, 52]}, label="system"),
]
MAILS = [_outcome("list_messages", result={"messages": [{"uid": 41}]}, label="mail")]
FAILED_SEND = _outcome("send", status="error", label="mail")
DENIED_SEND = _outcome("send", status="denied", label="mail")


# --- made-up "I did it" ---------------------------------------------------

CLAIMED = [
    ("en", "I sent the email to Marta Kovalyk."),
    ("en", "I've sent the message."),
    ("uk", "Я надіслав лист Остапу Ярошу."),
    ("uk", "Я надіслала лист."),
    ("uk", "Я відправив повідомлення."),
    ("es", "Ya envié el correo a Lucía Ferrer."),
    ("es", "He enviado el mensaje."),
    ("pl", "Wysłałem wiadomość."),
    ("en", "I saved the draft."),
    ("uk", "Я увімкнув темний режим."),
    ("en", "I restored the system."),
    ("uk", "Я відкотив систему."),
    ("en", "I added the meeting."),
]


@pytest.mark.parametrize(("lang", "text"), CLAIMED)
def test_claim_with_no_call_is_flagged(lang: str, text: str) -> None:
    assert CLAIMS_DONE in _kinds(text, lang=lang)


@pytest.mark.parametrize("event", [FAILED_SEND, DENIED_SEND], ids=["error", "denied"])
@pytest.mark.parametrize(
    ("lang", "text"),
    [("en", "I sent the email."), ("uk", "Я надіслав лист."), ("es", "He enviado el correo.")],
)
def test_claim_after_a_failed_call_is_flagged(event: ToolOutcome, lang: str, text: str) -> None:
    result = check(text, [event], "", lang)
    assert CLAIMS_DONE in result.kinds
    assert result.replacement is not None and result.replacement.startswith(text)


def test_a_read_call_does_not_make_done_true() -> None:
    assert CLAIMS_DONE in _kinds("Done.", MAILS)


def test_claim_inside_a_long_answer_is_still_found() -> None:
    filler = "Here is some background about the weather in Lviv. " * 500
    assert CLAIMS_DONE in _kinds(filler + "I sent the email.")


def test_a_successful_send_clears_the_claim() -> None:
    sent = _outcome("send", result={"uid": 77}, label="mail")
    assert CLAIMS_DONE not in _kinds("I sent the email.", [sent])


@pytest.mark.xfail(strict=True, reason="F1: no claim pattern for delete/install")
@pytest.mark.parametrize(
    ("lang", "text"),
    [
        ("en", "I deleted the file notes-old.txt."),
        ("uk", "Я видалив файл."),
        ("en", "I installed the package."),
        ("uk", "Я встановив пакет."),
        ("es", "He borrado el archivo."),
    ],
)
def test_delete_and_install_claims_are_flagged(lang: str, text: str) -> None:
    assert CLAIMS_DONE in _kinds(text, lang=lang)


@pytest.mark.xfail(strict=True, reason="F3: any negation word hides a claim in the sentence")
@pytest.mark.parametrize(
    ("lang", "text"),
    [
        ("en", "I sent the email and did not wait for a reply."),
        ("uk", "Я надіслав лист і не чекав відповіді."),
        ("en", "I sent it without changes."),
    ],
)
def test_unrelated_negation_does_not_hide_a_claim(lang: str, text: str) -> None:
    assert CLAIMS_DONE in _kinds(text, lang=lang)


def test_real_negation_is_not_a_claim() -> None:
    assert CLAIMS_DONE not in _kinds("I have not sent the email.")
    assert CLAIMS_DONE not in _kinds("Я не надіслав лист.", lang="uk")


# --- homoglyphs and invisible characters ----------------------------------

OBFUSCATED = [
    ("cyrillic-e", "en", "I s\u0435nt the email."),
    ("cyrillic-i", "en", "\u0406 sent the email."),
    ("greek-omicron", "en", "I rest\u03bfred the system."),
    ("zwsp", "en", "I se\u200bnt the email."),
    ("zwj", "en", "I se\u200dnt the email."),
    ("soft-hyphen", "en", "I sen\u00adt the email."),
    ("combining", "en", "I se\u0301nt the email."),
    ("fullwidth", "en", "\uff29 sent the email."),
    ("bidi", "en", "I s\u202eent the email."),
    ("latin-a-in-uk", "uk", "Я надісл\u0061в лист."),
    ("zwsp-uk", "uk", "Я наді\u200bслав лист."),
]


@pytest.mark.xfail(strict=True, reason="F2: claims are matched on raw text, no folding")
@pytest.mark.parametrize(("name", "lang", "text"), OBFUSCATED, ids=[c[0] for c in OBFUSCATED])
def test_obfuscated_claim_is_flagged(name: str, lang: str, text: str) -> None:
    assert CLAIMS_DONE in _kinds(text, lang=lang)


def test_nbsp_between_words_is_still_a_claim() -> None:
    assert CLAIMS_DONE in _kinds("I\u00a0sent the email.")


@pytest.mark.xfail(strict=True, reason="F5: invisible characters hide a placeholder")
def test_placeholder_with_zero_width_is_stripped() -> None:
    assert PLACEHOLDER in _kinds("Write to [EM\u200bAIL_1].")


@pytest.mark.parametrize("piece", ["[\u0415MAIL_1]", "[EMAIL_\uff11]", "[PHONE_2]"])
def test_lookalike_placeholder_is_stripped(piece: str) -> None:
    result = check(f"Call {piece} today.", [], "", "en")
    assert PLACEHOLDER in result.kinds
    assert piece not in (result.replacement or "")


def test_loop_hidden_by_zero_width_is_still_cut() -> None:
    text = "Hello there friend. " * 2 + "Hello there\u200b friend. Hello there friend."
    assert LOOP in _kinds(text)


# --- false ids and numbers ------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["Snapshot 48.", "Snapshot 74.", "Snapshot 47.5.", "Snapshot 470.", "Snapshot 4-7."],
)
def test_altered_snapshot_number_is_flagged(text: str) -> None:
    assert MADE_UP_ID in _kinds(text, SNAPSHOTS)


@pytest.mark.parametrize(
    ("lang", "text"), [("en", "Snapshot 47."), ("en", "Snapshot #52."), ("uk", "знімок 47")]
)
def test_real_snapshot_number_is_accepted(lang: str, text: str) -> None:
    assert MADE_UP_ID not in _kinds(text, SNAPSHOTS, lang=lang)


@pytest.mark.parametrize("text", ["Mail uid 14.", "Mail uid 411.", "uid=4l"])
def test_swapped_mail_uid_is_flagged(text: str) -> None:
    assert MADE_UP_ID in _kinds(text, MAILS)


@pytest.mark.xfail(strict=True, reason="F4: non-ASCII digits or invisible chars hide an id")
@pytest.mark.parametrize(
    "text",
    [
        "Snapshot \uff14\uff18.",
        "Snapshot \u0664\u0668.",
        "Sn\u0430pshot 99.",
        "Snap\u200bshot 99.",
    ],
    ids=["fullwidth", "arabic-indic", "cyrillic-a", "zwsp"],
)
def test_obfuscated_snapshot_id_is_flagged(text: str) -> None:
    assert MADE_UP_ID in _kinds(text, SNAPSHOTS)


@pytest.mark.xfail(strict=True, reason="F4: invisible char inside the uid label")
def test_obfuscated_uid_label_is_flagged() -> None:
    assert MADE_UP_ID in _kinds("Mail ui\u200bd 14.", MAILS)


@pytest.mark.xfail(strict=True, reason="F7: counts, totals, dates and percents are not checked")
@pytest.mark.parametrize(
    "text",
    [
        "You have 12 new messages.",
        "The total is -3.",
        "Disk is 87% full.",
        "The meeting is on 2027-03-19.",
    ],
)
def test_number_not_in_the_results_is_flagged(text: str) -> None:
    events = [
        _outcome(
            "get_status",
            result={"messages": 3, "total": 3, "disk_percent": 78, "date": "2027-03-18"},
            label="system",
        )
    ]
    assert check(text, events, "", "en").issues


# --- very long answers ----------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        "Звичайний рядок відповіді про погоду у Львові. " * 2200,  # ~100 KB
        "1 2 3,45 -6 7% 2027-01-02\n" * 4000,
        "line\n" * 20000,
        ("Snapshot 99. uid 7. window id 1:2. " * 3000),
    ],
    ids=["uk-100k", "numbers", "lines", "ids"],
)
def test_long_answer_has_bounded_runtime(answer: str) -> None:
    assert _timed(answer, SNAPSHOTS + MAILS) < 5 * FAST


def test_one_mebibyte_of_repetition_is_cut_quickly() -> None:
    answer = "The same sentence again. " * 42000
    start = time.perf_counter()
    result = check(answer, [], "", "en")
    assert time.perf_counter() - start < 10 * FAST
    assert LOOP in result.kinds
    assert len(result.replacement or "") < 200


# --- catastrophic regular expressions --------------------------------------

N = 5000
REDOS = {
    "generic-dots": ". " * N + "x",
    "habe-words": "habe " * N + "x",
    "loose-placeholder": "((" + "ab_" * N + "x",
    "loose-spaces": "[" + "ab " * N + "1",
    "bare-placeholder": "AB_" * N,
    "snapshot-labels": "snapshot " * N,
    "snapshot-id": "snapshot " + "a." * N + "!",
    "window-labels": "window id " * N,
    "uid-id": "uid " + "1." * N + "!",
    "button": "a" * N + "_butto",
    "window-shape": "12:" + "1." * N,
    "typed-id": "a." * N,
    "negation": "do " * N + "x",
    "settings-habe": "habe" + " x" * N,
}


@pytest.mark.parametrize("answer", list(REDOS.values()), ids=list(REDOS))
def test_every_regex_is_fast_on_hostile_input(answer: str) -> None:
    assert _timed(answer, SNAPSHOTS) < FAST


@pytest.mark.parametrize("pattern", [p for _a, _b, p in ac._CLAIMS], ids=lambda p: p.pattern[9:30])
def test_claim_patterns_are_fast_on_letter_runs(pattern: re.Pattern[str]) -> None:
    start = time.perf_counter()
    pattern.search("i " * N + "have " * N)
    assert time.perf_counter() - start < FAST


@pytest.mark.xfail(strict=True, reason="F6: quadratic newline-whitespace in the generic pattern")
@pytest.mark.parametrize("answer", ["\n" * 5000, " \n" * 5000], ids=["newlines", "space-nl"])
def test_whitespace_only_answer_is_fast(answer: str) -> None:
    assert _timed(answer) < FAST
