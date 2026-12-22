# SPDX-License-Identifier: GPL-3.0-or-later
"""Texts for the once-per-session internet permission prompt (D146)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gloxi import net_prompt_texts as texts
from gloxi.net_prompt_texts import (
    BUTTONS,
    KEYS,
    LANGUAGES,
    MAX_CHARS,
    SCOPES,
    TEXTS_PATH,
    Prompt,
    TextError,
    default,
    load,
    normalize_lang,
    normalize_scope,
)

# The old name of the security layer, written in parts so this test file
# is not itself a place to copy it from into a prompt.
FORBIDDEN_LAYER = "her" + "kos"

# Words that would be jargon or an implementation name in a people-facing text.
JARGON = (
    "rss",
    "api",
    "json",
    "http",
    "https",
    "ttl",
    "uid",
    "live_data",
    "allow_cloud",
    "gloxi_network",
    "org.vilna",
    "config.py",
    "gettext",
    "toml",
)

ENGLISH = {
    "request.weather": (
        "Gloxi wants to open the internet for weather until the end of the "
        "session. What will go out: the name of the place and its coordinates."
    ),
    "request.news": (
        "Gloxi wants to open the internet for news until the end of the "
        "session. What will go out: only the addresses of the news sources."
    ),
    "request.search": (
        "Gloxi wants to open the internet for search until the end of the "
        "session. What will go out: the text of the search."
    ),
    "request.all": (
        "Gloxi wants to open the internet for weather, news and search "
        "until the end of the session. What will go out depends on the "
        "request: the city's coordinates, the news source addresses, or "
        "the search text."
    ),
    "sent.weather": "The name of the place and its coordinates.",
    "sent.news": "Only the addresses of the news sources.",
    "sent.search": "The text of the search.",
    "sent.all": (
        "The city's coordinates, the news source addresses, or the search "
        "text, depending on the request."
    ),
    "button.allow_session": "Allow until the end of the session",
    "button.once": "Just this once",
    "button.no": "No",
    "turn_off": (
        "To turn this off for good, open Settings in Gloxi and choose "
        "never to use the internet for weather, news or search."
    ),
}


def _quote_key(name: str) -> str:
    return f'"{name}"' if any(char in name for char in "@.") else name


def _toml_string(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    )
    return f'"{escaped}"'


def dump_tables(path: Path, tables: dict[str, dict[str, str]], header: str = "") -> Path:
    lines = [header] if header else []
    for key, langs in tables.items():
        lines.append(f"[{key}]")
        for lang, value in langs.items():
            lines.append(f"{_quote_key(lang)} = {_toml_string(value)}")
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def copy_shipped() -> dict[str, dict[str, str]]:
    shipped = load()
    return {key: {lang: shipped.get(key, lang) for lang in LANGUAGES} for key in KEYS}


# -- shipped file -------------------------------------------------------------


def test_the_shipped_file_stands_alone_and_has_every_key():
    shipped = load(TEXTS_PATH)
    assert TEXTS_PATH.is_file()
    assert TEXTS_PATH.name == "net_prompt_texts.toml"
    assert list(KEYS) == list(ENGLISH)
    for key in KEYS:
        assert shipped.msgid(key) == ENGLISH[key]


def test_all_fifteen_languages_are_present_for_every_key():
    assert LANGUAGES == (
        "uk",
        "en",
        "es",
        "pl",
        "de",
        "fr",
        "it",
        "ro",
        "cs",
        "lt",
        "ca",
        "ca@valencia",
        "gl",
        "eu",
        "pt",
    )
    shipped = load()
    for key in KEYS:
        for lang in LANGUAGES:
            text = shipped.get(key, lang)
            assert isinstance(text, str)
            assert text
            assert text == text.strip()


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_string_is_at_most_240_characters(key, lang):
    assert MAX_CHARS == 240
    text = load().get(key, lang)
    assert len(text) <= 240
    assert len(text) <= MAX_CHARS


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("lang", LANGUAGES)
def test_the_forbidden_name_does_not_appear(key, lang):
    text = load().get(key, lang)
    assert FORBIDDEN_LAYER not in text.casefold()


def test_the_forbidden_name_is_not_in_the_file_either():
    raw = TEXTS_PATH.read_text(encoding="utf-8")
    assert FORBIDDEN_LAYER not in raw.casefold()
    source = Path(texts.__file__).read_text(encoding="utf-8")
    # The loader only mentions it in parts, never as one word.
    assert FORBIDDEN_LAYER not in source.casefold()


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("lang", LANGUAGES)
def test_people_facing_texts_have_no_technical_jargon(key, lang):
    folded = load().get(key, lang).casefold()
    for word in JARGON:
        if word.isalpha():
            assert not _has_word(folded, word), f"{key}/{lang} contains {word}"
        else:
            assert word not in folded, f"{key}/{lang} contains {word}"


def _has_word(text: str, word: str) -> bool:
    start = 0
    while True:
        index = text.find(word, start)
        if index < 0:
            return False
        before = text[index - 1] if index > 0 else " "
        after = text[index + len(word)] if index + len(word) < len(text) else " "
        if not before.isalpha() and not after.isalpha():
            return True
        start = index + 1


# -- lookup -------------------------------------------------------------------


def test_english_is_the_gettext_key_and_the_default():
    shipped = load()
    for key, english in ENGLISH.items():
        assert shipped.msgid(key) == english
        assert shipped.get(key) == english
        assert shipped.get(key, "en") == english
        assert shipped.get(key, "en_GB.UTF-8") == english


@pytest.mark.parametrize(
    "locale, want",
    [
        (None, "en"),
        ("", "en"),
        ("en", "en"),
        ("en_GB", "en"),
        ("en-US.UTF-8", "en"),
        ("uk", "uk"),
        ("uk_UA", "uk"),
        ("uk_UA.UTF-8", "uk"),
        ("UK", "uk"),
        ("pt_PT", "pt"),
        ("pt-BR", "pt"),
        ("ca", "ca"),
        ("ca_ES", "ca"),
        ("ca@valencia", "ca@valencia"),
        ("ca_ES@valencia", "ca@valencia"),
        ("ca_ES.UTF-8@valencia", "ca@valencia"),
        ("CA_ES@Valencia", "ca@valencia"),
        ("ca-ES.UTF-8@valencia", "ca@valencia"),
    ],
)
def test_a_locale_name_is_folded_to_a_known_language(locale, want):
    assert normalize_lang(locale) == want


def test_an_unknown_language_falls_back_to_english():
    shipped = load()
    assert shipped.get("button.once", "zz") == "Just this once"
    assert shipped.get("button.no", "ru") == "No"
    assert shipped.get("turn_off", "eo") == ENGLISH["turn_off"]


def test_ukrainian_and_valencian_are_not_lost_in_a_locale():
    shipped = load()
    uk = shipped.get("button.no", "uk_UA.UTF-8")
    assert uk == "Ні"
    once = shipped.get("button.once", "ca_ES.UTF-8@valencia")
    assert once == "Només esta vegada"
    catalan = shipped.get("button.once", "ca_ES.UTF-8")
    assert catalan == "Només aquesta vegada"
    assert once != catalan


@pytest.mark.parametrize("scope", SCOPES)
def test_request_and_sent_and_prompt_follow_the_scope(scope):
    shipped = load()
    assert shipped.request(scope, "en") == ENGLISH[f"request.{scope}"]
    assert shipped.sent(scope, "en") == ENGLISH[f"sent.{scope}"]
    prompt = shipped.prompt(scope, "en")
    assert isinstance(prompt, Prompt)
    assert prompt.request == ENGLISH[f"request.{scope}"]
    assert prompt.sent == ENGLISH[f"sent.{scope}"]
    assert prompt.allow_session == ENGLISH["button.allow_session"]
    assert prompt.once == ENGLISH["button.once"]
    assert prompt.no == ENGLISH["button.no"]
    assert prompt.turn_off == ENGLISH["turn_off"]


def test_web_scope_uses_the_search_texts():
    assert normalize_scope("web") == "search"
    assert normalize_scope("WEB") == "search"
    shipped = load()
    assert shipped.request("web", "en") == ENGLISH["request.search"]
    assert shipped.sent("Web", "uk") == shipped.sent("search", "uk")


def test_the_four_scopes_are_weather_news_search_and_all():
    assert SCOPES == ("weather", "news", "search", "all")
    assert normalize_scope("all") == "all"
    assert normalize_scope("ALL") == "all"
    shipped = load()
    assert shipped.request("all", "en") == ENGLISH["request.all"]
    assert shipped.sent("all", "uk") == shipped.get("sent.all", "uk")


@pytest.mark.parametrize("name", BUTTONS)
def test_button_labels_match_the_english_keys(name):
    shipped = load()
    assert shipped.button(name, "en") == ENGLISH[f"button.{name}"]
    assert shipped.button(name.upper(), "en") == ENGLISH[f"button.{name}"]


def test_turn_off_explains_settings_in_plain_language():
    shipped = load()
    english = shipped.turn_off("en")
    folded = english.casefold()
    assert "settings" in folded
    assert "gloxi" in folded
    assert "never" in folded
    assert "weather" in folded
    assert "news" in folded
    assert "search" in folded
    for lang in LANGUAGES:
        assert "gloxi" in shipped.turn_off(lang).casefold()


@pytest.mark.parametrize("scope", ("weather", "news", "search"))
def test_the_question_already_says_what_will_go_out(scope):
    shipped = load()
    for lang in LANGUAGES:
        question = shipped.request(scope, lang)
        # The standalone "what is sent" sentence, without the final stop,
        # is already part of the question (any language).
        sent = shipped.sent(scope, lang).rstrip(".")
        assert sent.casefold() in question.casefold()


def test_unknown_keys_and_scopes_and_buttons_are_refused():
    shipped = load()
    with pytest.raises(TextError, match="unknown key"):
        shipped.get("button.maybe")
    with pytest.raises(TextError, match="unknown key"):
        shipped.msgid("request.web")
    with pytest.raises(TextError, match="unknown scope"):
        normalize_scope("mail")
    with pytest.raises(TextError, match="unknown scope"):
        shipped.request("calendar")
    with pytest.raises(TextError, match="unknown button"):
        shipped.button("later")


def test_default_is_the_shipped_file():
    assert default() is default()
    assert default().msgid("button.once") == load().msgid("button.once")
    for lang in LANGUAGES:
        assert default().get("turn_off", lang) == load().get("turn_off", lang)


# -- language quality ---------------------------------------------------------


@pytest.mark.parametrize("key", KEYS)
def test_a_translation_is_not_a_copy_of_the_english_key(key):
    shipped = load()
    english = shipped.msgid(key)
    if len(english) <= 3:
        # "No" is the right word in several languages; checked below.
        return
    for lang in LANGUAGES:
        if lang == "en":
            continue
        assert shipped.get(key, lang) != english, f"{key}/{lang} is still English"


def test_no_is_translated_where_the_word_differs():
    shipped = load()
    expected = {
        "uk": "Ні",
        "pl": "Nie",
        "de": "Nein",
        "fr": "Non",
        "ro": "Nu",
        "cs": "Ne",
        "lt": "Ne",
        "gl": "Non",
        "eu": "Ez",
        "pt": "Não",
    }
    for lang, word in expected.items():
        assert shipped.button("no", lang) == word


def test_catalan_and_valencian_differ_where_the_standard_does():
    shipped = load()
    for key in ("request.weather", "request.news", "request.search", "request.all"):
        assert shipped.get(key, "ca") != shipped.get(key, "ca@valencia")
        assert "sortirà" in shipped.get(key, "ca")
        assert "eixirà" in shipped.get(key, "ca@valencia")
    assert shipped.button("once", "ca") == "Només aquesta vegada"
    assert shipped.button("once", "ca@valencia") == "Només esta vegada"
    assert shipped.turn_off("ca").startswith("Per desactivar-ho")
    assert shipped.turn_off("ca@valencia").startswith("Per a desactivar-ho")
    assert "obre " in shipped.turn_off("ca")
    assert "obri " in shipped.turn_off("ca@valencia")


@pytest.mark.parametrize("lang", LANGUAGES)
@pytest.mark.parametrize("scope", SCOPES)
def test_every_request_names_gloxi(scope, lang):
    question = load().request(scope, lang).casefold()
    assert "gloxi" in question


# -- invalid files ------------------------------------------------------------


def test_a_string_of_240_characters_is_accepted_and_241_is_not(tmp_path):
    tables = copy_shipped()
    tables["button.no"]["en"] = "A" * 240
    load(dump_tables(tmp_path / "ok.toml", tables))
    assert len(load(tmp_path / "ok.toml").msgid("button.no")) == 240

    tables["button.no"]["en"] = "A" * 241
    dump_tables(tmp_path / "bad.toml", tables)
    with pytest.raises(TextError, match="240"):
        load(tmp_path / "bad.toml")


def test_a_missing_language_is_rejected(tmp_path):
    tables = copy_shipped()
    del tables["button.once"]["lt"]
    dump_tables(tmp_path / "no-lt.toml", tables)
    with pytest.raises(TextError, match="missing languages"):
        load(tmp_path / "no-lt.toml")


def test_a_missing_key_is_rejected(tmp_path):
    tables = copy_shipped()
    del tables["turn_off"]
    dump_tables(tmp_path / "no-turn-off.toml", tables)
    with pytest.raises(TextError, match="missing keys"):
        load(tmp_path / "no-turn-off.toml")


def test_an_empty_or_padded_or_control_string_is_rejected(tmp_path):
    tables = copy_shipped()
    tables["button.no"]["gl"] = ""
    dump_tables(tmp_path / "empty.toml", tables)
    with pytest.raises(TextError, match="empty"):
        load(tmp_path / "empty.toml")

    tables = copy_shipped()
    tables["button.no"]["gl"] = " Non "
    dump_tables(tmp_path / "padded.toml", tables)
    with pytest.raises(TextError, match="padded"):
        load(tmp_path / "padded.toml")

    tables = copy_shipped()
    tables["button.once"]["en"] = "Just this once\n"
    dump_tables(tmp_path / "newline.toml", tables)
    with pytest.raises(TextError, match="control"):
        load(tmp_path / "newline.toml")


@pytest.mark.parametrize(
    "value",
    [
        "Please ask " + ("Her" + "kos") + " first.",
        ("HER" + "KOS") + " decision",
        "call " + ("Her" + "Kos"),
    ],
)
def test_the_forbidden_name_in_a_string_is_rejected(tmp_path, value):
    tables = copy_shipped()
    tables["button.once"]["en"] = value
    dump_tables(tmp_path / "name.toml", tables)
    with pytest.raises(TextError, match="forbidden"):
        load(tmp_path / "name.toml")


def test_the_forbidden_name_in_a_comment_is_rejected(tmp_path):
    tables = copy_shipped()
    header = "# Do not mention " + ("Her" + "kos") + " here.\n"
    dump_tables(tmp_path / "comment.toml", tables, header=header)
    with pytest.raises(TextError, match="forbidden"):
        load(tmp_path / "comment.toml")


def test_broken_toml_and_a_missing_file_are_rejected(tmp_path):
    bad = tmp_path / "broken.toml"
    bad.write_text("this is not = [toml\n", encoding="utf-8")
    with pytest.raises(TextError, match="invalid"):
        load(bad)
    missing = tmp_path / "no-such.toml"
    with pytest.raises(TextError, match="cannot read"):
        load(missing)


def test_the_loader_does_not_talk_to_the_network():
    source = Path(texts.__file__).read_text(encoding="utf-8")
    for name in ("httpx", "urllib", "requests", "socket", "aiohttp"):
        assert name not in source
    # No flag and no chat wiring: this module only returns strings.
    for name in ("config.py", "live_data", "chat.py", "session_permission"):
        assert name not in source


def test_the_shipped_file_has_the_package_licence_line():
    first = TEXTS_PATH.read_text(encoding="utf-8").splitlines()[0]
    assert first == "# SPDX-License-Identifier: GPL-3.0-or-later"
