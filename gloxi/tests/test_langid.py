# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi.langid (D110): the language of a person's message, without a model."""

from __future__ import annotations

import time
import tomllib
import unicodedata
from collections import Counter
from importlib import import_module
from pathlib import Path

import pytest

from gloxi import langid
from gloxi.langid import LANGUAGES, canonical, details, detect, guess, ui_language

CASES_FILE = Path(__file__).parent / "data" / "langid_cases.toml"
CASES = tomllib.loads(CASES_FILE.read_text(encoding="utf-8"))["case"]
LONG = [c for c in CASES if c["kind"] in ("long", "mixed")]
SHORT = [c for c in CASES if c["kind"] == "short"]


def _ui(case: dict) -> str | None:
    return case.get("ui")


def _accuracy(cases: list[dict], *, with_previous: bool) -> tuple[float, Counter, Counter]:
    total: Counter = Counter()
    right: Counter = Counter()
    for case in cases:
        previous = case["lang"] if with_previous else None
        lang, _ = detect(case["text"], previous=previous, ui_lang=_ui(case))
        total[case["lang"]] += 1
        right[case["lang"]] += lang == case["lang"]
    return sum(right.values()) / sum(total.values()), right, total


# --- the data -----------------------------------------------------------------------


def test_the_cases_cover_every_language_as_the_brief_asks():
    per_lang = Counter(c["lang"] for c in CASES)
    assert set(per_lang) == set(LANGUAGES)
    for lang in LANGUAGES:
        mine = [c for c in CASES if c["lang"] == lang]
        assert len(mine) >= 20, lang
        assert sum(c["kind"] == "short" for c in mine) >= 5, lang
        assert sum(c["kind"] == "mixed" for c in mine) >= 5, lang


def test_short_cases_have_one_to_three_words_and_long_ones_more():
    for case in SHORT:
        assert 1 <= len(case["text"].split()) <= 3, case["text"]
    for case in LONG:
        assert len(case["text"].split()) >= 4, case["text"]


def test_case_fields_are_known():
    for case in CASES:
        assert set(case) <= {"lang", "kind", "text", "ui", "set"}, case
        assert case["kind"] in ("long", "short", "mixed")
        assert case.get("ui") in (None, "ca@valencia")
        assert case.get("set") in (None, "late")


def test_mixed_cases_carry_something_that_is_not_the_language():
    for case in (c for c in CASES if c["kind"] == "mixed"):
        text = case["text"]
        if case["lang"] == "en" and not text.isascii():
            continue  # English mixed with a name or a title in another language
        assert any(
            mark in text for mark in ("Firefox", "Writer", "Calc", "Telegram", "http", "`", "«")
        ) or any(unicodedata.category(ch) == "So" for ch in text), text


# --- accuracy -----------------------------------------------------------------------


def test_long_messages_are_at_least_95_percent_right():
    share, right, total = _accuracy(LONG, with_previous=False)
    assert share >= 0.95, {lang: f"{right[lang]}/{total[lang]}" for lang in total}


def test_no_language_falls_below_80_percent_on_long_messages():
    _, right, total = _accuracy(LONG, with_previous=False)
    for lang in total:
        assert right[lang] / total[lang] >= 0.8, (lang, right[lang], total[lang])


def test_short_messages_with_the_previous_language_are_at_least_80_percent_right():
    share, right, total = _accuracy(SHORT, with_previous=True)
    assert share >= 0.8, {lang: f"{right[lang]}/{total[lang]}" for lang in total}


def test_short_messages_with_only_the_interface_language_are_at_least_80_percent_right():
    right = 0
    for case in SHORT:
        lang, _ = detect(case["text"], ui_lang=case.get("ui") or case["lang"])
        right += lang == case["lang"]
    assert right / len(SHORT) >= 0.8


def test_mixed_messages_alone_are_at_least_90_percent_right():
    mixed = [c for c in CASES if c["kind"] == "mixed"]
    share, _, _ = _accuracy(mixed, with_previous=False)
    assert share >= 0.9


def test_the_late_cases_written_after_the_guesser_are_at_least_85_percent_right():
    late = [c for c in LONG if c.get("set") == "late"]
    assert len(late) >= 3 * len(LANGUAGES)
    share, _, _ = _accuracy(late, with_previous=False)
    assert share >= 0.85


# --- short messages and context -------------------------------------------------------


@pytest.mark.parametrize("text", ["ok", "OK!", "no", "sí", "si", "va bene", "super", "👍"])
@pytest.mark.parametrize("previous", ["pl", "de", "gl", "pt", "eu", "ca@valencia"])
def test_a_short_reply_keeps_the_previous_language(text, previous):
    assert detect(text, previous=previous)[0] == previous


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("dzięki", "pl"),
        ("děkuji", "cs"),
        ("ačiū", "lt"),
        ("mulțumesc", "ro"),
        ("danke schön", "de"),
    ],
)
def test_a_clear_short_word_decides_when_there_is_no_previous_message(text, lang):
    assert detect(text, ui_lang="en")[0] == lang


def test_an_unclear_short_word_takes_the_interface_language():
    assert detect("ok", ui_lang="lt") == ("lt", langid.UI_CONFIDENCE)
    assert detect("no", ui_lang="it") == ("it", langid.UI_CONFIDENCE)


def test_the_previous_language_comes_before_the_interface():
    assert detect("ok", previous="cs", ui_lang="pl")[0] == "cs"


def test_a_short_reply_that_agrees_with_the_previous_language_is_more_certain():
    agrees = detect("dzięki", previous="pl")[1]
    differs = detect("dzięki", previous="cs")[1]
    assert agrees > differs
    assert detect("dzięki", previous="cs")[0] == "cs"


def test_a_long_message_in_another_language_is_not_held_back_by_the_previous_one():
    text = "Proč se počítač od poslední aktualizace spouští tak pomalu?"
    assert detect(text, previous="pl")[0] == "cs"
    assert detect(text, previous="uk", ui_lang="uk")[0] == "cs"


def test_a_close_call_is_tipped_by_the_previous_language():
    text = "Instala Telegram desde Flathub, por favor."
    assert detect(text, previous="gl")[0] == "gl"
    assert detect(text, previous="pt")[0] == "pt"
    assert detect(text, previous="es")[0] == "es"


# --- pairs that are easy to confuse --------------------------------------------------


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("Non sei se o ficheiro xa está gardado no cartafol.", "gl"),
        ("Não sei se o ficheiro já está guardado na pasta.", "pt"),
        ("No sé si el archivo ya está guardado en la carpeta.", "es"),
        ("Nevím, jestli je ten soubor už uložený ve složce.", "cs"),
        ("Nie wiem, czy ten plik jest już zapisany w folderze.", "pl"),
        ("Nu știu dacă fișierul este deja salvat în dosar.", "ro"),
        ("Non so se il file è già salvato nella cartella.", "it"),
        ("No sé si el fitxer ja està desat a la carpeta.", "ca"),
        ("Ez dakit fitxategia karpetan gordeta dagoen.", "eu"),
        ("Nežinau, ar failas jau išsaugotas aplanke.", "lt"),
    ],
)
def test_neighbouring_languages_are_told_apart(text, lang):
    assert detect(text)[0] == lang


def test_valencian_comes_only_from_the_interface_language():
    text = "Obri l'últim document que estava editant ahir de nit."
    assert detect(text)[0] == "ca"
    assert detect(text, ui_lang="ca@valencia")[0] == "ca@valencia"
    assert detect(text, ui_lang="ca_ES.UTF-8@valencia")[0] == "ca@valencia"
    assert detect(text, ui_lang="ca")[0] == "ca"
    assert detect("gràcies", previous="ca@valencia")[0] == "ca@valencia"


def test_no_text_alone_is_ever_valencian():
    for case in CASES:
        assert detect(case["text"])[0] != "ca@valencia", case["text"]


def test_a_spanish_text_in_a_valencian_interface_stays_spanish():
    text = "¿Por qué el ordenador tarda tanto en arrancar desde la última actualización?"
    assert detect(text, ui_lang="ca@valencia")[0] == "es"


# --- Ukrainian and Russian -----------------------------------------------------------


def test_cyrillic_is_ukrainian_even_with_english_program_names():
    text = "Відкрий LibreOffice Writer, Firefox і Telegram Desktop, будь ласка"
    lang, confidence = detect(text, previous="en", ui_lang="en")
    assert lang == "uk" and confidence >= 0.6


def test_ukrainian_wins_over_a_short_latin_previous_language():
    assert detect("так", previous="en")[0] == "uk"
    assert detect("дякую", previous="pl", ui_lang="pl")[0] == "uk"


@pytest.mark.parametrize(
    "text",
    ["Привет, открой мне этот файл, пожалуйста.", "Это что такое? Объясни ещё раз.", "да"],
)
def test_russian_is_answered_in_ukrainian_when_the_interface_is_ukrainian(text):
    found = details(text, ui_lang="uk")
    assert found.lang == "uk" and found.source == "russian"
    assert detect(text)[0] == "uk"
    assert detect(text, ui_lang="de")[0] == "de"


@pytest.mark.parametrize(
    "text", ["Покажи погоду на завтра", "Перевір пошту в неділю", "Вимкни звук не зараз"]
)
def test_words_ukrainian_and_russian_share_do_not_make_it_russian(text):
    found = details(text, ui_lang="de")
    assert (found.lang, found.source) == ("uk", "cyrillic")


def test_ukrainian_with_apostrophe_and_ї_is_not_russian():
    found = details("Комп'ютер не бачить її флешку, що робити?")
    assert found.lang == "uk" and found.source == "cyrillic"


def test_a_ukrainian_sentence_in_an_english_text_does_not_turn_it_ukrainian():
    text = "The poster said «Ласкаво просимо» and then the address of the shop on the corner."
    assert detect(text)[0] == "en"


# --- what is not language ------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["", "   ", "🙂🙂🙂", "👍", "12:30", "https://example.org/a/b?c=d", "`ls -la`", "😀 2031"],
)
def test_nothing_to_go_by_uses_the_context_or_says_so(text):
    assert detect(text) == ("en", 0.0)
    assert detect(text, ui_lang="ro") == ("ro", langid.UI_CONFIDENCE)
    assert detect(text, previous="lt", ui_lang="ro") == ("lt", langid.PREVIOUS_CONFIDENCE)
    assert guess(text) is None


def test_emoji_do_not_change_the_language():
    base = "Przypomnij mi jutro o dziewiątej o spotkaniu w sprawie płotu."
    for decorated in (f"🙏 {base} 🎉🎉", base.replace(" ", " 😀 "), f"{base}❤️\u200d🔥"):
        assert detect(decorated)[0] == "pl"


def test_urls_and_addresses_are_ignored():
    text = (
        "Odpri https://the-best-english-words.example.com/and/the/you/that "
        "i wyślij to na adres the.and.you@example.org, proszę bardzo, dzięki."
    )
    assert detect(text)[0] == "pl"


def test_code_in_backticks_and_fences_is_ignored():
    text = (
        "Чому цей код не працює?\n```python\nfor the_item in the_list:\n"
        "    print('this is the value and it is what you want')\n```\nДякую."
    )
    assert detect(text)[0] == "uk"
    inline = "Co robi `git push --force the branch and you will see` w tym repozytorium?"
    assert detect(inline)[0] == "pl"


def test_an_unclosed_code_fence_is_cut_to_the_end():
    text = "Explícame qué significa este error, por favor: ```Traceback the file is not there"
    assert detect(text)[0] == "es"


def test_file_names_and_paths_are_ignored():
    text = "Öffne bitte /home/user/the_and_you/report.txt und C:\\the\\you\\that.doc für mich."
    assert detect(text)[0] == "de"


@pytest.mark.parametrize("mark", ["\u200f", "\u200e", "\u202e", "\u2067", "\u200b", "\u2069"])
def test_bidi_and_zero_width_marks_inside_words_change_nothing(mark):
    text = "Zainstaluj Telegram z Flathub i przenieś pliki z pulpitu."
    marked = mark.join(text[i : i + 3] for i in range(0, len(text), 3))
    assert detect(marked) == detect(text)


def test_a_right_to_left_text_is_not_a_language_of_gloxi():
    hebrew = "\u05e9\u05dc\u05d5\u05dd, \u05de\u05d4 \u05e9\u05dc\u05d5\u05de\u05da?"
    arabic = "\u0645\u0631\u062d\u0628\u0627 \u0643\u064a\u0641 \u062d\u0627\u0644\u0643"
    for text in (hebrew, arabic, f"\u202b{hebrew}\u202c"):
        assert detect(text, ui_lang="fr") == ("fr", langid.UI_CONFIDENCE)


def test_an_english_name_in_hebrew_with_a_bidi_isolate_does_not_win_much():
    text = "\u05e4\u05ea\u05d7 \u2066Firefox\u2069 \u05d1\u05d1\u05e7\u05e9\u05d4"
    lang, confidence = detect(text, ui_lang="it")
    assert lang == "it" or confidence < 0.3


def test_decomposed_letters_are_read_as_composed():
    text = "Pourquoi l'ordinateur démarre-t-il si lentement depuis la dernière mise à jour ?"
    nfd = unicodedata.normalize("NFD", text)
    assert detect(nfd) == detect(text)
    assert detect(unicodedata.normalize("NFD", "Дякую, все працює")) == detect("Дякую, все працює")


def test_typographic_apostrophes_count_as_plain_ones():
    plain = "Recorda'm demà que truqui a l'Anna per la reunió."
    curly = plain.replace("'", "\u2019")
    assert detect(curly) == detect(plain)
    assert detect(curly)[0] == "ca"


def test_a_capital_at_the_start_of_a_sentence_is_not_a_name():
    for text in ("Dziękuję bardzo za pomoc", "Ok. Dziękuję bardzo za pomoc! Świetnie"):
        assert details(text).scores == details(text.lower()).scores


def test_words_in_capitals_are_read_like_lower_case():
    text = "por qué no funciona la impresora del despacho"
    assert details(text.upper()).scores == details(text).scores


def test_acronyms_count_as_names_unless_the_whole_text_is_shouted():
    weights = [t.weight for t in langid._tokens("Abre el OS y el PDF ahora")]
    assert weights == [1.0, 1.0, langid.NAME_WEIGHT, 1.0, 1.0, langid.NAME_WEIGHT, 1.0]
    shouted = [t.weight for t in langid._tokens("ABRE EL OS Y EL PDF AHORA")]
    assert shouted == [1.0] * 7


@pytest.mark.parametrize("word", ["que", "de", "a", "no", "la", "se", "o"])
def test_a_word_several_languages_share_is_divided_between_them(word):
    owners = [lang for lang, words in langid.WORDS.items() if word in words.split()]
    assert len(owners) > 1
    scores, solid = langid._score([langid._Token(word, 1.0, False)])
    assert solid
    for lang, score in scores.items():
        expected = langid.WORD_WEIGHT / len(owners) if lang in owners else 0.0
        assert score == pytest.approx(expected, abs=1e-6), (word, lang)


def test_words_in_quotes_count_less():
    plain = details("Der Titel lautet the and you").scores["en"]
    quoted = details("Der Titel lautet «the and you»").scores["en"]
    assert 0 < quoted < plain


def test_words_before_a_quote_count_fully():
    text = "Przeczytaj mi to jeszcze raz"
    assert details(f"{text} «x»").scores == details(text).scores
    assert details(f"«x» {text}").scores == details(text).scores


def test_word_pieces_decide_when_no_frequent_word_is_there():
    text = "Gogorarazi bihar bederatzietan Miren Etxeberriari deitzeko hesiaren kontuagatik."
    found = details(text)
    assert (found.lang, found.source) == ("eu", "text")
    assert found.scores["eu"] >= langid.PIECES_ALONE


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("Zażółć gęślą jaźń", "pl"),
        ("Příliš žluťoučký kůň úpěl ďábelské ódy", "cs"),
        ("Fișierul încărcat greșit acum", "ro"),
        ("¿Añadiste señales pequeñas otra vez?", "es"),
    ],
)
def test_letters_alone_point_at_a_language(text, lang):
    found = details(text)
    assert found.lang == lang
    words_only = {w for words in langid.WORDS.values() for w in words.split()}
    assert not any(w.lower().strip("¿?") in words_only for w in text.split())


def test_elided_articles_are_split_off():
    tokens = [t.text for t in langid._tokens("l'estiu d'appeler Recorda'm dell'estate")]
    assert tokens == ["l'", "estiu", "d'", "appeler", "recorda", "'m", "dell'", "estate"]


def test_file_names_with_a_dot_are_not_words():
    text = "Otwórz pliki notes.txt, thanks.doc, the.you.and oraz readme.md, proszę"
    assert details(text).scores["en"] == 0
    assert detect(text)[0] == "pl"


def test_a_long_text_with_nothing_to_go_by_falls_back():
    hebrew = (
        "\u05e4\u05ea\u05d7 \u05d0\u05ea \u05d4\u05e7\u05d5\u05d1\u05e5 "
        "\u05e9\u05dc\u05d9 \u05e2\u05db\u05e9\u05d9\u05d5"
    )
    assert len(hebrew.split()) > langid.SHORT_WORDS
    assert detect(hebrew) == ("en", 0.0)
    assert detect(hebrew, ui_lang="eu") == ("eu", langid.UI_CONFIDENCE)


def test_names_in_the_middle_of_a_sentence_count_less_than_words():
    text = "Send the draft to Grzegorz Wiśniak and Łucja Żółkiewska before the meeting."
    assert detect(text)[0] == "en"


def test_all_capitals_are_still_read():
    assert detect("POR QUÉ NO FUNCIONA LA IMPRESORA DEL DESPACHO")[0] == "es"
    assert detect("WARUM FUNKTIONIERT DER DRUCKER IM BÜRO NICHT")[0] == "de"


# --- odd input -----------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, 42, 3.5, b"bytes", ["list"], {"a": 1}, object()])
def test_odd_input_never_raises(value):
    assert detect(value) == ("en", 0.0)
    assert detect(value, previous="pl") == ("pl", langid.PREVIOUS_CONFIDENCE)
    assert detect("Wie viel freier Speicher ist noch da?", previous=value, ui_lang=value)[0] == "de"


@pytest.mark.parametrize("value", ["xx", "ru", "", "  ", "ja_JP@valencia", "c", 7, None])
def test_unknown_previous_or_interface_languages_are_ignored(value):
    assert detect("ok", previous=value, ui_lang=value) == ("en", 0.0)


def test_a_huge_message_is_cut_and_stays_quick():
    text = "Proszę, przenieś wszystkie pliki z pulpitu do folderu. " * 50_000
    started = time.perf_counter()
    found = details(text)
    assert time.perf_counter() - started < 5.0
    assert found.lang == "pl"
    assert found.words <= langid.MAX_CHARS


@pytest.mark.parametrize(
    "text",
    [
        "a" * 1_000_000,
        "ж" * 1_000_000,
        "a@" * 500_000,
        "/a" * 500_000,
        "«a» " * 200_000,
        "```" * 300_000,
        "http://" * 200_000,
        "l'" * 500_000,
    ],
)
def test_a_megabyte_without_spaces_stays_quick(text):
    started = time.perf_counter()
    lang, confidence = detect(text, ui_lang="pl")
    assert time.perf_counter() - started < 2.0
    assert lang in LANGUAGES and 0.0 <= confidence <= 1.0


def test_only_the_start_of_a_huge_message_is_read():
    text = " Proszę, przenieś wszystkie pliki z pulpitu."
    # Format characters are dropped only after the input is cut.
    assert detect("\u200b" * langid.MAX_INPUT + text) == ("en", 0.0)
    # What is left is cut again to MAX_CHARS.
    assert detect("🙂 " * (langid.MAX_CHARS // 2 + 1) + text) == ("en", 0.0)
    assert detect("🙂 " * (langid.MAX_CHARS // 4) + text)[0] == "pl"
    assert detect(text + " 🙂" * langid.MAX_INPUT)[0] == "pl"


def test_many_quotes_and_apostrophes_do_not_blow_up():
    text = ("«" * 2000) + "l'" * 3000 + ("'" * 3000) + ("»" * 2000) + " Que veut dire cela ?"
    started = time.perf_counter()
    detect(text)
    assert time.perf_counter() - started < 5.0


def test_confidence_is_between_0_and_1_and_repeatable():
    for case in CASES:
        first = detect(case["text"], ui_lang=_ui(case))
        assert 0.0 <= first[1] <= 1.0
        assert detect(case["text"], ui_lang=_ui(case)) == first
        assert first[0] in LANGUAGES


def test_a_clear_long_text_is_more_certain_than_a_close_call():
    clear = detect("Przypomnij mi jutro o dziewiątej, żebym zadzwonił w sprawie płotu.")[1]
    close = detect("Instala Telegram desde Flathub, por favor.")[1]
    assert clear > close


# --- the lists themselves ------------------------------------------------------------


def test_at_most_40_frequent_words_per_language():
    for lang, words in langid.WORDS.items():
        listed = words.split()
        assert len(listed) <= 40, (lang, len(listed))
        assert len(listed) == len(set(listed)), lang
        assert all(w == w.lower() for w in listed), lang


def test_every_language_a_text_can_show_has_its_own_words():
    assert set(langid.WORDS) == set(langid.TEXT_LANGUAGES)
    assert "ca@valencia" not in langid.TEXT_LANGUAGES
    assert set(LANGUAGES) - set(langid.TEXT_LANGUAGES) == {"ca@valencia"}


def test_the_languages_match_the_bench():
    bench = import_module("gloxi.bench")
    assert tuple(bench.LANGUAGES) == LANGUAGES


# --- helpers -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("uk", "uk"),
        ("uk_UA.UTF-8", "uk"),
        ("UK", "uk"),
        ("pt-BR", "pt"),
        ("ca_ES.UTF-8@valencia", "ca@valencia"),
        ("ca@valencia", "ca@valencia"),
        ("ca-valencia", "ca@valencia"),
        ("ca_ES", "ca"),
        ("gl_ES:es", "gl"),
        ("ru_RU", None),
        ("C", None),
        ("", None),
        (None, None),
        (12, None),
    ],
)
def test_canonical(value, code):
    assert canonical(value) == code


def test_ui_language_follows_gettext():
    assert ui_language({"LANGUAGE": "ca_ES@valencia:ca", "LANG": "en_US.UTF-8"}) == "ca@valencia"
    assert ui_language({"LANGUAGE": "ru:pl", "LANG": "en_US.UTF-8"}) == "pl"
    assert ui_language({"LANG": "C", "LC_MESSAGES": "de_DE.UTF-8"}) == "de"
    assert ui_language({"LANG": "ja_JP.UTF-8"}) is None
    assert ui_language({}) is None


def test_ui_language_stops_at_c_as_gettext_does():
    # gettext.find: the first variable that is set decides, and C ends its list.
    assert ui_language({"LC_ALL": "C", "LANG": "de_DE.UTF-8"}) is None
    assert ui_language({"LC_ALL": "C.UTF-8", "LANG": "de_DE.UTF-8"}) is None
    assert ui_language({"LANGUAGE": "pl:C:de"}) == "pl"
    assert ui_language({"LANGUAGE": "ru:POSIX:de"}) is None
    assert ui_language({"LANGUAGE": "", "LANG": "gl_ES.UTF-8"}) == "gl"


def test_the_cyrillic_range_covers_the_whole_ukrainian_alphabet():
    alphabet = "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя"
    for ch in alphabet + alphabet.upper():
        assert langid._is_cyrillic(ch), ch
    assert not langid._is_cyrillic("a") and not langid._is_cyrillic("ł")
    assert details("Її і їх є").source == "cyrillic"


def test_guess_is_none_on_a_tie_that_detect_breaks_by_order():
    text = "Instala Telegram desde Flathub, por favor."
    assert detect(text)[0] in ("es", "gl", "pt")
    assert guess(text) is None


def test_guess_keeps_the_old_contract():
    assert guess("Gloxi 2026") is None
    assert guess("Як повернути систему після невдалого оновлення?") == "uk"
    assert guess("Привет, это не проблема.") == "uk"  # callers check Russian letters
    assert guess("What you need to run the local model on this computer.") == "en"
    assert guess("ok") is None or guess("ok") in LANGUAGES
    for case in LONG:
        if case.get("ui"):
            continue
        found = guess(case["text"])
        assert found is None or found == detect(case["text"])[0]


def test_details_explains_the_answer():
    found = details("dzięki", previous="cs")
    assert (found.lang, found.source, found.words) == ("cs", "previous", 1)
    assert found.scores["pl"] > found.scores["cs"]
    assert details("Sukurk naują aplanką darbalaukyje").source == "text"


# --- the flag ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "on"),
    [("1", True), ("true", True), ("YES", True), ("on", True), ("0", False), ("no", False)],
)
def test_the_environment_turns_the_flag_on_and_off(value, on, monkeypatch):
    monkeypatch.setattr(langid, "_config_flag", lambda: not on)
    assert langid.enabled({langid.FLAG_ENV: value}) is on


def test_the_flag_is_on_by_default(monkeypatch, tmp_path):
    langid._config_flag.cache_clear()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv(langid.FLAG_ENV, raising=False)
    try:
        assert langid.enabled({}) is True
        assert langid.enabled() is True
    finally:
        langid._config_flag.cache_clear()


def test_a_broken_config_keeps_the_default(monkeypatch, tmp_path):
    langid._config_flag.cache_clear()
    (tmp_path / "gloxi").mkdir()
    (tmp_path / "gloxi" / "config.toml").write_text("[language\nlangid = tru", encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    try:
        assert langid.enabled({}) is False
    finally:
        langid._config_flag.cache_clear()


def test_the_config_file_turns_the_flag_on_once_config_knows_it(monkeypatch, tmp_path):
    config = import_module("gloxi.config")
    if "langid" not in getattr(config.Settings, "__dataclass_fields__", {}):
        pytest.skip("config.py without the proposed [language] langid (diff not applied)")
    langid._config_flag.cache_clear()
    (tmp_path / "gloxi").mkdir()
    (tmp_path / "gloxi" / "config.toml").write_text("[language]\nlangid = true\n", encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    try:
        assert langid.enabled({}) is True
        env = {"XDG_CONFIG_HOME": str(tmp_path)}
        assert config.load_settings(env=env).langid is True
        assert config.load_settings(env={**env, "GLOXI_LANGID": "0"}).langid is False
    finally:
        langid._config_flag.cache_clear()


# --- wiring (only with the proposed diff applied) ------------------------------------


def _wired(module_name: str):
    module = import_module(module_name)
    if not hasattr(module, "_use_langid"):
        pytest.skip(f"{module_name} without the proposed langid wiring (diff not applied)")
    return module


def test_bench_takes_the_language_from_langid_when_the_flag_is_on(monkeypatch):
    bench = _wired("gloxi.bench")
    text = "Instala Telegram desde Flathub, por favor, y ábrelo."
    monkeypatch.setenv(langid.FLAG_ENV, "1")
    assert bench.guess_language(text) == guess(text)
    assert bench.guess_language("Gloxi 2026") is None
    monkeypatch.setenv(langid.FLAG_ENV, "0")
    assert bench._use_langid() is False


def test_helpdocs_takes_the_language_from_langid_when_the_flag_is_on(monkeypatch):
    helpdocs = _wired("gloxi.helpdocs")
    monkeypatch.setenv(langid.FLAG_ENV, "1")
    text = "Nevím, jestli je ten soubor už uložený ve složce."
    assert helpdocs.guess_language(text) == "cs"
    assert helpdocs.language_of(text, "notes.md") == "cs"
    assert helpdocs.language_of("Gloxi 2026", "notes.md") == "en"


def test_answer_check_takes_the_language_from_langid_when_the_flag_is_on(monkeypatch):
    answer_check = _wired("gloxi.answer_check")
    monkeypatch.setenv(langid.FLAG_ENV, "1")
    monkeypatch.setenv("LANGUAGE", "ca_ES@valencia")
    assert answer_check._language("Obri l'últim document que estava editant ahir.") == (
        "ca@valencia"
    )
    monkeypatch.setenv("LANGUAGE", "uk")
    assert answer_check._language("ok") == "uk"
    assert answer_check._language("Nie wiem, czy ten plik jest już zapisany.") == "pl"


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        # Questions about money and units from a measurement (#957).
        ("Tengo 5000 pesos mexicanos, ¿a cuántos euros equivalen?", "es"),
        ("Combien font 120 euros en dollars américains ?", "fr"),
        ("Quanto sono 90 sterline in euro?", "it"),
        ("Vado in Giappone: quanti yen ricevo per 300 euro?", "it"),
        ("¿Cuántos euros son 300 dólares canadienses?", "es"),
        ("Convert 10 kilometres to miles.", "en"),
        ("Quanto fanno 80 sterline in euro?", "it"),
    ],
)
def test_a_question_about_money_or_units_keeps_its_language(text, lang):
    assert langid.detect(text, ui_lang="uk")[0] == lang


def test_a_bare_amount_is_not_taken_for_german():
    assert langid.detect("€75 in usd", ui_lang="uk")[0] != "de"
