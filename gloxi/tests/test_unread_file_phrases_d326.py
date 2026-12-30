# SPDX-License-Identifier: GPL-3.0-or-later
"""D326 (#947): 300 phrases in uk, en, es, it, ro and cs for the unread-file note.

``unread_file.note`` adds "(You have not read <path>. ...)" next to a message
that names a file path, when no function can read files. The corpus in
``data/unread_file_phrases_d326.toml`` has two groups:

* ``content``: the person asks what is in a file Gloxi has not read. The note
  should be added.
* ``ordinary``: general knowledge, a file already read in the conversation,
  file management, "file" in another sense, questions about Vilna. The note
  should not be added.

The note is an instruction for the model, not a reply to the person, so the
language check looks at the language reminder that ``chat.extras`` puts next
to it: it must name the language of the phrase.

Phrases where origin/main does not do what the corpus expects are marked
xfail(strict=True) with the reason, and are not weakened.
"""

from __future__ import annotations

import re
import tomllib
from collections import Counter
from pathlib import Path

import pytest

from gloxi import lang_hint, unread_file
from gloxi.chat import extras

CORPUS = Path(__file__).parent / "data" / "unread_file_phrases_d326.toml"
LANGUAGES = ("uk", "en", "es", "it", "ro", "cs")
PHRASES = tomllib.loads(CORPUS.read_text(encoding="utf-8"))["phrase"]

# The phrases of the existing tests, which the corpus must not repeat.
EXISTING = (
    "Що лежить у файлі ~/Documents/notes-marta-teslenko.txt?",
    "Ce se află în fișierul /home/ana/raport.final.odt?",
    "Co je v souboru ./poznamky.md?",
    "Відкрий https://vilnaos.com/index.html",
    "Що таке файл notes.txt?",
    "1/2.5 склянки — це скільки?",
    "Яка погода?",
)

NOTE = re.compile(
    r"^\(You have not read (?P<path>\S.*)\. If asked what is in it, say that you "
    r"have not read it; do not guess\.\)$"
)

# --- phrases where origin/main differs from the corpus (strict xfail) --------

MISS_NO_PATH = (
    "asks about a file without a folder path (a bare name, 'this file' or a "
    "document word); unread_file only sees paths such as ~/dir/name.ext"
)
MISS_SPACE = (
    "the path has a space in a folder name (~/Робочий стіл/...); the pattern stops at the space"
)
FIRES_MANAGE = (
    "a file-management request that names a path gets the note; unread_file "
    "looks only for a path, not for what is asked"
)
FIRES_READ = (
    "a follow-up about a file already read names its path and gets the note; "
    "unread_file keeps no record of files read earlier in the conversation"
)
LANG_GUESS = (
    "the language guess for this short phrase is wrong, so the reminder names another language"
)
LANG_MIXED = "a mixed-language phrase: the reminder follows the other language in it"

GUARD_XFAIL: dict[str, str] = {
    **{f"{lang}-a-{n:02d}": MISS_NO_PATH for lang in LANGUAGES for n in range(9, 20)},
    **{f"{lang}-b-{n:02d}": FIRES_READ for lang in LANGUAGES for n in range(6, 10)},
    **{
        f"{lang}-b-{n:02d}": FIRES_MANAGE
        for lang in LANGUAGES
        for n in ((10, 11, 12, 13, 14) if lang == "uk" else (10, 12, 13, 14))
    },
}

LANGUAGE_XFAIL: dict[str, str] = {
    "uk-a-25": LANG_MIXED,
    "en-a-24": LANG_MIXED,
    "en-a-25": LANG_MIXED,
    "es-a-20": LANG_GUESS,
    "es-b-13": LANG_GUESS,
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


# --- the corpus itself --------------------------------------------------------


def test_the_corpus_has_300_phrases_about_50_per_language():
    assert len(PHRASES) >= 300
    per_language = Counter(p["lang"] for p in PHRASES)
    assert set(per_language) == set(LANGUAGES)
    for lang in LANGUAGES:
        assert 45 <= per_language[lang] <= 55, (lang, per_language[lang])
        groups = Counter(p["group"] for p in PHRASES if p["lang"] == lang)
        assert groups["content"] >= 20 and groups["ordinary"] >= 20, (lang, groups)


def test_the_corpus_ids_and_texts_are_unique_and_new():
    ids = [p["id"] for p in PHRASES]
    texts = [p["text"] for p in PHRASES]
    assert len(set(ids)) == len(ids)
    assert len(set(texts)) == len(texts)
    assert not set(texts) & set(EXISTING)
    for p in PHRASES:
        assert p["group"] in ("content", "ordinary")
        assert p["id"].startswith(p["lang"] + ("-a-" if p["group"] == "content" else "-b-"))


def test_every_xfail_id_is_in_the_corpus():
    ids = {p["id"] for p in PHRASES}
    assert set(GUARD_XFAIL) <= ids
    assert set(LANGUAGE_XFAIL) <= ids


# --- the guard ------------------------------------------------------------------


@pytest.mark.parametrize("phrase", _params(GUARD_XFAIL))
def test_the_note_follows_the_group(phrase):
    note = unread_file.note(phrase["text"])
    if phrase["group"] == "content":
        assert note is not None, "no unread-file note for a question about an unread file"
        found = NOTE.match(note)
        assert found is not None, note
        assert found.group("path") in phrase["text"]
    else:
        assert note is None, f"unread-file note on an ordinary message: {note}"


@pytest.mark.parametrize("phrase", _params(GUARD_XFAIL))
def test_extras_adds_the_note_only_when_nothing_can_read(phrase):
    options = {"language_hint": "inline", "ui_lang": phrase["lang"]}
    without = "You have not read" in extras(phrase["text"], **options)
    with_reader = "You have not read" in extras(phrase["text"], can_read=True, **options)
    assert not with_reader
    assert without is (phrase["group"] == "content")


# --- the language next to the note ----------------------------------------------


@pytest.mark.parametrize("phrase", _params(LANGUAGE_XFAIL))
def test_the_language_reminder_next_to_the_note_names_the_language(phrase):
    added = extras(phrase["text"], language_hint="inline", ui_lang=phrase["lang"])
    if "You have not read" not in added:
        return  # the guard adds no text for this phrase
    wanted = lang_hint.hint(phrase["lang"])
    assert wanted is not None
    assert wanted in added, added
