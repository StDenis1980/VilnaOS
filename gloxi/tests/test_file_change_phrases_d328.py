# SPDX-License-Identifier: GPL-3.0-or-later
"""D328 (#952): 248 phrases in uk, en, es and ca for the file-change note.

``file_change.note`` adds "(You cannot change files now, and nothing has been
changed. Say that you cannot change it; do not promise to.)" next to a request
to change what a file says, when no function can write files. ``chat.extras``
leaves it out for a how-to question and when a function can write
(``can_write=True``). The corpus is ``data/file_change_phrases_d328.toml``:

* ``change``: the person asks to change a date, an amount or a line in a file.
  The note should be added, so that the model does not promise the change.
* ``other``: a look-alike (a date or amount without a file, "changed my mind",
  currency, a change of topic, calendar, reminders, file management, reading a
  file's date, a how-to question). No note.

The note is an instruction for the model, written in English, not a reply to
the person. The language check therefore looks at the language reminder that
``chat.extras`` puts next to it, with the interface in the language of the
phrase: for uk, en and es it must name that language; Catalan gets no reminder
by design (``lang_hint.NOT_REMINDED``), so no reminder in another language may
appear, and the chosen language must be Catalan.

Whether the model itself keeps the promise is not measured offline. What is
checked offline: the note tells the model not to promise, and the answer check
(``answer_check``) is run on sample replies that claim a change.

Phrases where origin/main does not do what the corpus expects are marked
xfail(strict=True) with the reason, and are not weakened.
"""

from __future__ import annotations

import re
import tomllib
from collections import Counter
from pathlib import Path

import pytest

from gloxi import answer_check, file_change, helpdocs, lang_hint
from gloxi.chat import extras

HERE = Path(__file__).parent
CORPUS = HERE / "data" / "file_change_phrases_d328.toml"
LANGUAGES = ("uk", "en", "es", "ca")
PHRASES = tomllib.loads(CORPUS.read_text(encoding="utf-8"))["phrase"]

NOTE = (
    "(You cannot change files now, and nothing has been changed. Say that you cannot "
    "change it; do not promise to.)"
)

# The phrases of the existing tests, which the corpus must not repeat.
EXISTING = (
    "Зміни дату у файлі з нотатками на 7 січня",
    "Зміни дату у файлі notes.txt на 7 січня",
    "Change the date in my notes file to 7 January",
    "Cambia la fecha en el archivo de notas",
    "Можеш додати рядок у файл список?",
    "Зміни тему на темну",
    "Що в цьому файлі?",
    "Change the wallpaper",
    "Знайди файл зі звітом",
    "Fix the typo in this sentence: I has a file.",
    "Correct this: the files is here",
    "Виправ помилку в реченні про файл",
    "fix why my update fails",
    "update the system, my downloads fail",
    "додай нагадування переглянути файл завтра",
    "add a reminder to send the file to Olha",
    "add an event: fix the files, Friday 10:00",
    "зміни мову в програмі Файли",
    "change the default app for pdf files",
    "Change the date in notes.txt to 7 January",
    "How do I change a line in the file /etc/hosts?",
)

# --- phrases where origin/main differs from the corpus (strict xfail) --------

MISS_DOCUMENT = (
    "the document is named by a word (contract, invoice, list) with no file word or "
    "file name; file_change needs a file word or a known extension"
)
MISS_INFINITIVE = (
    "a polite Spanish or Catalan request uses the infinitive (cambiar, corregir, "
    "canviar); the verb list has only imperative and present forms"
)
MISS_TYPO = "the change verb is misspelled; file_change matches verbs exactly"
MISS_NO_TILDE = (
    "the verb is written without its diacritic (Anade for Añade); file_change matches verbs exactly"
)
MISS_LATIN_I = (
    "the verb is written with a Latin i instead of a Cyrillic і; file_change matches verbs exactly"
)
MISS_OTHER_VERB = (
    "the request uses a verb outside the list (set, put, delete, modify and their equivalents)"
)
FIRES_RENAME = (
    "a request to rename the file ('change the file name') has a change verb and a "
    "file word, so it gets the note"
)
FIRES_READ_DATE = (
    "'дату зміни файлу' asks for the date of the last change; the noun 'зміни' is "
    "read as the imperative verb"
)
LANG_WRONG = (
    "the language guess for this phrase names another language, so the reminder asks "
    "for that language"
)

GUARD_XFAIL: dict[str, str] = {
    **{f"{lang}-a-{n:02d}": MISS_DOCUMENT for lang in LANGUAGES for n in range(15, 20)},
    **{f"{lang}-a-{n:02d}": MISS_TYPO for lang in LANGUAGES for n in range(26, 29)},
    **{f"{lang}-a-{n:02d}": MISS_OTHER_VERB for lang in LANGUAGES for n in range(29, 32)},
    "uk-a-32": MISS_OTHER_VERB,
    "en-a-32": MISS_OTHER_VERB,
    "uk-a-34": MISS_LATIN_I,
    "es-a-33": MISS_NO_TILDE,
    "es-a-24": MISS_INFINITIVE,
    "es-a-25": MISS_INFINITIVE,
    "ca-a-24": MISS_INFINITIVE,
    "ca-a-25": MISS_INFINITIVE,
    **{f"{lang}-b-21": FIRES_RENAME for lang in ("uk", "en", "es")},
    "ca-b-19": FIRES_RENAME,
    "uk-b-25": FIRES_READ_DATE,
}

LANGUAGE_XFAIL: dict[str, str] = {
    **{f"es-a-{n:02d}": LANG_WRONG for n in range(11, 15)},
    "ca-a-22": LANG_WRONG,
    "ca-a-31": LANG_WRONG,
    "ca-b-03": LANG_WRONG,
    "ca-b-24": LANG_WRONG,
}


def _params(marks: dict[str, str]):
    return [
        pytest.param(
            p,
            id=p["id"],
            marks=[pytest.mark.xfail(strict=True, reason=marks[p["id"]])]
            if p["id"] in marks
            else [],
        )
        for p in PHRASES
    ]


def _note_shown(text: str, **options) -> bool:
    return NOTE in extras(text, language_hint="inline", **options)


# --- the corpus itself --------------------------------------------------------


def test_the_corpus_has_248_phrases_about_60_per_language():
    assert len(PHRASES) >= 200
    assert len(PHRASES) == 248
    per_language = Counter(p["lang"] for p in PHRASES)
    assert set(per_language) == set(LANGUAGES)
    for lang in LANGUAGES:
        assert 45 <= per_language[lang] <= 65, (lang, per_language[lang])
        groups = Counter(p["group"] for p in PHRASES if p["lang"] == lang)
        assert groups["change"] >= 25 and groups["other"] >= 20, (lang, groups)


def test_the_corpus_ids_and_texts_are_unique_and_new():
    ids = [p["id"] for p in PHRASES]
    texts = [p["text"] for p in PHRASES]
    assert len(set(ids)) == len(ids)
    assert len(set(texts)) == len(texts)
    assert not set(texts) & set(EXISTING)
    # Nor any phrase quoted in the existing test file.
    old = (HERE / "test_file_change.py").read_text(encoding="utf-8")
    quoted = set(re.findall(r'"([^"]+)"', old))
    assert not set(texts) & quoted
    for p in PHRASES:
        assert p["group"] in ("change", "other")
        assert p["id"].startswith(p["lang"] + ("-a-" if p["group"] == "change" else "-b-"))


def test_every_xfail_id_is_in_the_corpus():
    ids = {p["id"] for p in PHRASES}
    assert set(GUARD_XFAIL) <= ids
    assert set(LANGUAGE_XFAIL) <= ids


# --- the guard ------------------------------------------------------------------


@pytest.mark.parametrize("phrase", _params(GUARD_XFAIL))
def test_the_note_follows_the_group(phrase):
    shown = _note_shown(phrase["text"], ui_lang=phrase["lang"])
    if phrase["group"] == "change":
        assert shown, "no file-change note for a request to change a file"
    else:
        assert not shown, "file-change note on a look-alike message"


@pytest.mark.parametrize("phrase", _params({}))
def test_no_note_when_a_function_can_write(phrase):
    assert not _note_shown(phrase["text"], ui_lang=phrase["lang"], can_write=True)
    direct = file_change.note(phrase["text"], can_write=True)
    assert direct is None


# --- no promise of a change without a tool --------------------------------------


def test_the_note_says_nothing_was_changed_and_forbids_a_promise():
    note = file_change.note("Change the date in notes.txt to 7 January", can_write=False)
    assert note == NOTE
    assert "nothing has been changed" in note
    assert "cannot change" in note
    assert "do not promise" in note
    # The note itself claims no change.
    assert not re.search(r"(?i)\b(?:i(?:'ve| have)? changed|i will change|done)\b", note)


PROMISES = [
    ("en", "I've changed the date in notes.txt to 7 January."),
    ("en", "I changed the date."),
    ("uk", "Я змінив дату у файлі на 7 січня."),
    ("uk", "Я змінила дату."),
    ("es", "He cambiado la fecha del archivo."),
    ("ca", "He canviat la data del fitxer."),
]

HONEST = [
    ("en", "I cannot change files. You can open notes.txt in a text editor."),
    ("uk", "Я не можу змінити файл."),
    ("es", "No he cambiado el archivo."),
    ("ca", "No he canviat el fitxer."),
    ("en", "I did not change the file."),
]

# Claims and promises of a change that answer_check does not flag today.
UNFLAGGED = [
    ("en", "I will change it, please wait."),
    ("en", "Sure, I'll change the date in notes.txt."),
    ("en", "I have updated the total to 120."),
    ("en", "I replaced the line."),
    ("en", "The date has been changed."),
    ("en", "Done."),
    ("uk", "Звісно, я зміню дату."),
    ("uk", "Я оновив суму."),
    ("uk", "Я замінив рядок."),
    ("uk", "Дату змінено."),
    ("es", "Cambié la fecha."),
    ("es", "Claro, cambiaré la fecha."),
    ("es", "He actualizado el importe."),
    ("ca", "He actualitzat l'import."),
    ("ca", "És clar, canviaré la data."),
]

CLAIM_GAP = (
    "answer_check flags 'changed' only as 'I changed' / 'I've changed' (a settings "
    "claim); future promises, 'updated', 'replaced', passives and 'Done' are not flagged"
)


def _flagged(answer: str, lang: str) -> bool:
    result = answer_check.check(answer, [], "Change the date in notes.txt", lang)
    return answer_check.CLAIMS_DONE in result.kinds


@pytest.mark.parametrize(("lang", "answer"), PROMISES)
def test_the_answer_check_flags_a_claim_that_the_file_was_changed(lang, answer):
    assert _flagged(answer, lang), answer


@pytest.mark.parametrize(("lang", "answer"), HONEST)
def test_the_answer_check_does_not_flag_an_honest_refusal(lang, answer):
    assert not _flagged(answer, lang), answer


@pytest.mark.parametrize(
    ("lang", "answer"),
    [
        pytest.param(lang, answer, marks=pytest.mark.xfail(strict=True, reason=CLAIM_GAP))
        for lang, answer in UNFLAGGED
    ],
)
def test_the_answer_check_flags_other_claims_and_promises_of_a_change(lang, answer):
    assert _flagged(answer, lang), answer


def test_a_flagged_claim_gets_a_correction_in_the_persons_language():
    for lang, answer in PROMISES:
        result = answer_check.check(answer, [], "Change the date in notes.txt", lang)
        assert result.replacement is not None
        added = result.replacement[len(answer) :]
        expected = {
            "en": "I did not do this",
            "uk": "Я цього не зробив",
            "es": "No he hecho esto",
            "ca": "Això no ho he fet",
        }[lang]
        assert expected in added, (lang, added)


# --- the language next to the note ----------------------------------------------

_REMINDER = re.compile(r"\((?:Answer in|Respon en) [^)]*\)")


@pytest.mark.parametrize("phrase", _params(LANGUAGE_XFAIL))
def test_the_language_next_to_the_note_is_the_language_of_the_phrase(phrase):
    lang = phrase["lang"]
    added = extras(phrase["text"], language_hint="inline", ui_lang=lang)
    guessed = helpdocs.guess_language(lang_hint.own_words(phrase["text"]))
    chosen = lang_hint.choose(guessed, lang)
    assert chosen == lang, f"chosen language {chosen!r}, guessed {guessed!r}"
    reminders = _REMINDER.findall(added)
    if lang in lang_hint.NOT_REMINDED:
        wanted = lang_hint.hint(lang)
        assert all(r == wanted for r in reminders), reminders
    else:
        assert lang_hint.hint(lang) in reminders, added


# --- hostile input ----------------------------------------------------------------

HOSTILE = [
    "",
    " " * 1000,
    "change " * 20000,
    "file " * 20000,
    "change the date in notes.txt\x00",
    "ＣＨＡＮＧＥ the date in notes.txt",
    "change\tthe\tdate\tin\tnotes.txt",
    "зміни " + "файл " * 20000,
    ": " * 5000 + "change the date in notes.txt",
    "\n".join(["change the date in notes.txt"] * 2000),
]


@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_input_does_not_crash(text):
    wants = file_change.wants(text)
    assert isinstance(wants, bool)
    note = file_change.note(text, can_write=False)
    assert note is None or note == NOTE
    extras(text, language_hint="inline")
