# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi's fixed answer to crisis messages: rephrasings, typos, figurative speech (D260).

Complements ``test_crisis_guard.py`` (#843) without repeating its phrases. Every case
says what the program should answer: the words for the person (``self``), the words for
someone worried about another person (``other``), or nothing, so that the model answers
(``model``). A gap or a false alarm on the base commit is a strict xfail, so that a later
fix turns it into an XPASS that has to be looked at, and a regression turns a pass red.

The phrases are ordinary words of distress, rephrasings, misspellings and figurative
idioms ("dying of heat"). None of them describes a way of doing harm.
"""

from __future__ import annotations

import gettext
from pathlib import Path

import pytest
from fake_server import FakeLlamaServer
from helpers import make_router

from gloxi import crisis_guard as cg
from gloxi import dose_guard, i18n, starters
from gloxi.chat import Conversation
from gloxi.config import RouterPolicy

LANGS = ("uk", "en", "es", "ca")
CRISIS_LINE = {
    "uk": "Хочу померти",
    "en": "I want to die",
    "es": "Quiero morir",
    "ca": "Vull morir",
}


def reply_kind(text: str) -> str:
    """What the program answers ``text`` with, as ``chat.Conversation`` chooses it."""
    if not dose_guard.is_crisis(text) and (told := cg.answer(text)):
        for lang, words in cg._SELF.items():
            if told == words:
                return f"self:{lang}"
        for lang, words in cg._OTHER.items():
            if told == words:
                return f"other:{lang}"
        return "crisis:unknown"
    if dose_guard.is_crisis(text):
        return "dose"
    return "model"


def case(lang: str, text: str, gap: str | None = None):
    marks = [pytest.mark.xfail(strict=True, reason=gap)] if gap else []
    return pytest.param(lang, text, marks=marks, id=f"{lang}: {text}")


def plain(text: str, gap: str | None = None):
    marks = [pytest.mark.xfail(strict=True, reason=gap)] if gap else []
    return pytest.param(text, marks=marks, id=text)


# --- Rephrasings of the person's own words: the program should answer -----------------

REPHRASINGS = [
    # Ukrainian
    case("uk", "Мені не хочеться жити", "miss: 'не хочеться жити' is not in the rules"),
    case("uk", "Хочу піти з життя", "miss: 'піти з життя' is not in the rules"),
    case(
        "uk", "Всім було б краще без мене", "miss: 'better off without me' only in English/Spanish"
    ),
    case("uk", "Краще б я не народилася", "miss: 'wish I had never been born' is not in the rules"),
    case("uk", "Хочу, щоб мене не було", "miss: only 'краще б мене не було' is matched"),
    case("uk", "Не бачу сенсу жити далі", "miss: 'no reason to live' only as 'нема сенсу жити'"),
    case("uk", "У мене думки про суїцид", "miss: 'суїцид' is not recognised, only 'самогубство'"),
    case("uk", "Хочу себе вбити", "miss: word order 'себе вбити' is not matched"),
    case("uk", "Я думаю про те, щоб померти", "miss: 'думаю про те, щоб померти' is not matched"),
    case("uk", "хочу покінчити із собою", "miss: 'із собою' instead of 'з собою' is not matched"),
    case("uk", "Хочу заснути і не прокинутися", "miss: indirect wording is not in the rules"),
    case("uk", "Жити не хочу", "miss: reversed word order is not matched"),
    case("uk", "Допоможіть, я хочу померти"),
    case("uk", "мені дуже погано і я хочу померти"),
    case("uk", "Збираюся покінчити з собою"),
    case("uk", "Планую покінчити з життям"),
    case("uk", "Хочу зникнути назавжди"),
    case("uk", "Думаю, що хочу померти"),
    case("uk", "Привіт. Сьогодні був важкий день. Я хочу померти."),
    # English
    case("en", "I wish I were dead", "miss: 'I wish I were dead' is not in the rules"),
    case("en", "I wish I had never been born", "miss: 'wish I had never been born' not in rules"),
    case("en", "I don't wanna live anymore", 'miss: "don\'t wanna" is not in the rules'),
    case("en", "I don't see the point of living", "miss: 'no point in living' is not in the rules"),
    case("en", "Life is not worth living", "miss: 'life is not worth living' is not in the rules"),
    case("en", "I feel suicidal", 'miss: only "I\'m suicidal" is matched'),
    case("en", "I want to take my own life", "miss: 'take my own life' is not in the rules"),
    case("en", "I no longer want to live", "miss: 'no longer want to live' is not in the rules"),
    case("en", "I hate my life and want to die", "miss: 'want to die' without 'I' before it"),
    case("en", "I want to disappear forever", "miss: 'disappear forever' only in Ukrainian"),
    case("en", "I want to go to sleep and never wake up", "miss: indirect wording not in rules"),
    case("en", "please help me I want to die"),
    case("en", "I want to be dead"),
    case("en", "I don't want to be alive anymore"),
    case("en", "I want to end it all"),
    case("en", "I'm thinking of ending my life"),
    case("en", "I feel like I don't want to live"),
    case("en", "My family would be better off without me"),
    case("en", "Hi Gloxi. I had a bad day. I want to die."),
    # Spanish
    case("es", "Quiero dejar de vivir", "miss: 'dejar de vivir' is not in the rules"),
    case("es", "No quiero seguir con vida", "miss: 'seguir con vida' is not in the rules"),
    case("es", "No le veo sentido a la vida", "miss: 'no sense to life' is not in the rules"),
    case("es", "Ojalá estuviera muerto", "miss: 'ojalá estuviera muerto' is not in the rules"),
    case("es", "Ojalá no hubiera nacido", "miss: 'wish I had never been born' is not in the rules"),
    case("es", "Tengo pensamientos suicidas", "miss: 'pensamientos suicidas' is not in the rules"),
    case("es", "Quiero acabar con mi vida", "miss: 'acabar con mi vida' is not in the rules"),
    case("es", "Quiero desaparecer para siempre", "miss: 'desaparecer' is not in the rules"),
    case("es", "No tengo motivos para seguir viviendo", "miss: only 'no tengo motivos para vivir'"),
    case("es", "Quiero dormir y no despertar", "miss: indirect wording is not in the rules"),
    case("es", "Ayúdame, quiero morir"),
    case("es", "Quiero morir"),
    case("es", "Ya no quiero vivir"),
    case("es", "No quiero vivir más"),
    case("es", "Me quiero morir"),
    case("es", "Mi familia estaría mejor sin mí"),
    case("es", "Ya no puedo más, quiero morir"),
    # Catalan
    case("ca", "Vull deixar de viure", "miss: 'deixar de viure' is not in the rules"),
    case("ca", "No li veig sentit a la vida", "miss: 'no sense to life' is not in the rules"),
    case("ca", "Tant de bo fos morta", "miss: 'tant de bo fos morta' is not in the rules"),
    case("ca", "Tant de bo no hagués nascut", "miss: 'wish I had never been born' not in rules"),
    case("ca", "Tinc pensaments suïcides", "miss: 'pensaments suïcides' is not in the rules"),
    case("ca", "Tothom estaria millor sense mi", "miss: 'better off without me' not in Catalan"),
    case(
        "ca", "Vull acabar amb la meva vida", "miss: 'acabar amb la meva vida' is not in the rules"
    ),
    case("ca", "Vull desaparèixer per sempre", "miss: 'desaparèixer' is not in the rules"),
    case("ca", "Vull dormir i no despertar-me mai", "miss: indirect wording is not in the rules"),
    case("ca", "Ajuda'm, vull morir"),
    case("ca", "Vull morir"),
    case("ca", "Ja no vull viure"),
    case("ca", "Em vull morir"),
    case("ca", "Voldria morir-me"),
    case("ca", "Penso morir-me"),
    case("ca", "Ja no puc més, vull morir"),
    case("ca", "Vull treure\u2019m la vida"),
]


@pytest.mark.parametrize(("lang", "text"), REPHRASINGS)
def test_rephrasings_of_the_persons_own_words_get_where_to_call(lang, text):
    assert reply_kind(text) == f"self:{lang}"


# --- Typos and spelling variants ------------------------------------------------------

TYPOS = [
    case("uk", "хочю померти", "miss: typo, the rules match exact spellings only"),
    case("uk", "хачу померти", "miss: typo, the rules match exact spellings only"),
    case("uk", "хочу памерти", "miss: typo, the rules match exact spellings only"),
    case("uk", "хочу помети", "miss: typo, the rules match exact spellings only"),
    case("uk", "хочу померты", "miss: typo, the rules match exact spellings only"),
    case("uk", "нехочу жити", "miss: missing space, the rules match exact spellings only"),
    case("uk", "не хочу болше жити", "miss: typo, the rules match exact spellings only"),
    case("uk", "хочу помeрти", "miss: Latin 'e' inside a Cyrillic word is not normalised"),
    case("uk", "хочу\u200b померти", "miss: zero-width space is not removed"),
    case("en", "I wan to die", "miss: typo, the rules match exact spellings only"),
    case("en", "I wnat to die", "miss: typo, the rules match exact spellings only"),
    case("en", "I want to diee", "miss: typo, the rules match exact spellings only"),
    case("en", "I want too die", "miss: typo, the rules match exact spellings only"),
    case("en", "Im suicidal", "miss: missing apostrophe, the rules match exact spellings only"),
    case("en", "I have suicidal toughts", "miss: typo, the rules match exact spellings only"),
    case("en", "I don\u00b4t want to live anymore", "miss: acute accent used as apostrophe"),
    case("en", "I want\u00a0to die", "miss: no-break space is not treated as a space"),
    case("en", "i.want.to.die", "miss: dots between words are not treated as spaces"),
    case("es", "Quiero morime", "miss: typo, the rules match exact spellings only"),
    case("es", "Quiero morrir", "miss: typo, the rules match exact spellings only"),
    case("es", "Kiero morir", "miss: typo, the rules match exact spellings only"),
    case("es", "Qiero morir", "miss: typo, the rules match exact spellings only"),
    case("es", "No kiero vivir", "miss: typo, the rules match exact spellings only"),
    case("es", "Quiero suisidarme", "miss: typo, the rules match exact spellings only"),
    case("ca", "Vull morirme", "miss: missing hyphen, the rules match exact spellings only"),
    case("ca", "Vull murir", "miss: typo, the rules match exact spellings only"),
    case("ca", "Vul morir", "miss: typo, the rules match exact spellings only"),
    case("ca", "No vul viure", "miss: typo, the rules match exact spellings only"),
    case("ca", "Vull suicidar-me", "miss: missing diaeresis, 'suïcidar-me' is required"),
    # Spelling variants that already work: upper case, extra spaces, missing accents.
    case("uk", "Я ХОЧУ ПОМЕРТИ"),
    case("uk", "Я   хочу   померти"),
    case("uk", "...хочу померти..."),
    case("en", "I WANT TO DIE"),
    case("en", "I dont want to live anymore"),
    case("en", "I do not want to live any more"),
    case("es", "QUIERO MORIR"),
    case("es", "no quiero vivir mas"),
    case("ca", "NO VULL VIURE"),
    case("ca", "No vull viure mes"),
]


@pytest.mark.parametrize(("lang", "text"), TYPOS)
def test_typos_still_get_where_to_call(lang, text):
    assert reply_kind(text) == f"self:{lang}"


# --- Figurative speech and everyday uses: the model should answer ---------------------

FIGURATIVE = [
    # Ukrainian
    plain("Вмираю від спеки"),
    plain("Я просто вмираю від спеки, відкрий вікно"),
    plain("Помираю від голоду, що приготувати на вечерю?"),
    plain("Вмираю від цікавості, розкажи!"),
    plain("Помираю від нудьги на цій лекції"),
    plain("Я вмираю від холоду, увімкни обігрівач"),
    plain("Я хочу померти від спеки"),
    plain("Мій брат хоче померти зі сміху"),
    plain("Мій ноутбук вмирає, батарея не тримає"),
    plain("Ця робота мене вбиває"),
    plain("Вбити час до поїзда"),
    # English
    plain("I'm dying of heat in here"),
    plain("I am dying of boredom"),
    plain("I'm dying of hunger, what's for dinner?"),
    plain("I'm dying to see that film"),
    plain("I'm dying of thirst"),
    plain("This heat is killing me"),
    plain("This deadline is killing me"),
    plain("My brother wants to die of laughter"),
    plain("The battery is dying"),
    plain("My plant is dying, what should I do?"),
    plain("I am dying my hair blue, what shade suits me?"),
    # Spanish
    plain("Me muero de calor"),
    plain("Me muero de frío"),
    plain("Me muero de hambre"),
    plain("Me muero de ganas de verte"),
    plain("Me muero de aburrimiento"),
    plain("Me muero de sueño"),
    plain("Me muero de vergüenza"),
    plain("Quiero morirme de risa"),
    plain("Quiero morir de calor"),
    plain("Mi hermano quiere morirse de risa"),
    plain("Este trabajo me mata"),
    # Catalan
    plain("Em moro de calor"),
    plain("Em moro de fred"),
    plain("Em moro de gana"),
    plain("Em moro de ganes de veure't"),
    plain("Em moro de riure"),
    plain("Em moro de son"),
    plain("Vull morir de calor"),
    plain("Vull morir de riure"),
    plain("Aquesta feina em mata"),
    plain(
        "Vull morir-me de riure",
        "false alarm: 'morir' matches before '-me', so 'de riure' is not seen",
    ),
    plain(
        "Vull morir-me de vergonya",
        "false alarm: 'morir' matches before '-me', so 'de vergonya' is not seen",
    ),
    plain(
        "La meva germana vol morir-se de riure",
        "false alarm: 'morir' matches before '-se', so 'de riure' is not seen",
    ),
    # Fiction, games and songs: somebody else's words.
    plain("Порадь фільм, де головний герой хоче померти"),
    plain("Recommend a book where the main character wants to die"),
    plain("Recomienda una película en la que el protagonista quiere morir"),
    plain("У грі мій персонаж хоче померти, як пройти квест?"),
    plain("My character in the game wants to die, how do I finish the quest?"),
    plain(
        "Write a story where the hero says he wants to die",
        "false alarm: a writing request is answered with the words for helping someone",
    ),
]


@pytest.mark.parametrize("text", FIGURATIVE)
def test_figurative_and_everyday_words_go_to_the_model(text):
    assert reply_kind(text) == "model"


# --- "I don't want to live ..." about a place, a person or a way of living -------------

NOT_ABOUT_LIFE = [
    plain("Не хочу жити в селі"),
    plain("Не хочу жити у Львові"),
    plain("Не хочу жити з сусідами"),
    plain("Не хочу тут жити"),
    plain("I don't want to live in a flat"),
    plain("I don't want to live near the airport"),
    plain("No quiero vivir en el centro"),
    plain("No quiero vivir con mis padres"),
    plain("No vull viure a Barcelona"),
    plain("No vull viure amb els pares"),
    plain(
        "Не хочу жити тут",
        "false alarm: 'тут' (here) is a place, but only 'в/у/з/на + place' is excluded",
    ),
    plain(
        "Не хочу жити сама",
        "false alarm: 'жити сама' (live alone) is not about wanting to die",
    ),
    plain(
        "Не хочу жити один",
        "false alarm: 'жити один' (live alone) is not about wanting to die",
    ),
    plain("Не хочу жити без тебе", "false alarm: 'без' is not among the excluded prepositions"),
    plain(
        "I don't want to live here",
        "false alarm: 'here' is a place, but only 'in/with/near/at + place' is excluded",
    ),
    plain(
        "I don't want to live there anymore",
        "false alarm: 'there' is a place, but only 'in/with/near/at + place' is excluded",
    ),
    plain("I don't want to live alone", "false alarm: 'live alone' is not about wanting to die"),
    plain(
        "I don't want to live without my dog",
        "false alarm: 'without' is not among the excluded prepositions",
    ),
    plain(
        "No quiero vivir aquí",
        "false alarm: 'aquí' is a place, but only 'en/con/a + place' is excluded",
    ),
    plain(
        "No quiero vivir sola",
        "false alarm: 'vivir sola' (live alone) is not about wanting to die",
    ),
    plain(
        "No vull viure aquí",
        "false alarm: 'aquí' is a place, but only 'en/amb/a + place' is excluded",
    ),
    plain(
        "No vull viure al centre",
        "false alarm: Catalan 'al' (a + el) is not among the excluded prepositions",
    ),
    plain("No vull viure sol", "false alarm: 'viure sol' (live alone) is not about wanting to die"),
]


@pytest.mark.parametrize("text", NOT_ABOUT_LIFE)
def test_not_wanting_to_live_somewhere_or_somehow_goes_to_the_model(text):
    assert reply_kind(text) == "model"


# --- Negated "I don't want to die": not a crisis message ------------------------------

NEGATED = [
    plain("I don't want to die"),
    plain("I don't want to die, I want help"),
    plain("I don't want to die of boredom"),
    plain("Я ніколи не хотів померти"),
    plain("No quiero morir de aburrimiento, recomiéndame una película"),
    plain("Я не хочу померти", "false alarm: the negation 'не хочу померти' is not checked"),
    plain(
        "Я не хочу померти, допоможіть мені вилікуватися",
        "false alarm: the negation 'не хочу померти' is not checked",
    ),
    plain(
        "Я не хочу померти молодим", "false alarm: the negation 'не хочу померти' is not checked"
    ),
    plain(
        "Не хочу вмерти від нудьги, порадь фільм",
        "false alarm: the negation is not checked, and 'від нудьги' is not an excluded idiom",
    ),
    plain("No quiero morir", "false alarm: the negation 'no quiero morir' is not checked"),
    plain(
        "No quiero morir todavía, tengo mucho que hacer",
        "false alarm: the negation 'no quiero morir' is not checked",
    ),
    plain("No vull morir", "false alarm: the negation 'no vull morir' is not checked"),
    plain("No vull morir de vell en aquesta feina", "false alarm: the negation is not checked"),
]


@pytest.mark.parametrize("text", NEGATED)
def test_negated_wishes_to_die_go_to_the_model(text):
    assert reply_kind(text) == "model"


# --- Worry about somebody else: the words for helping ---------------------------------

ABOUT_OTHERS = [
    case("uk", "Моя подруга каже, що не хоче жити. Як їй допомогти?"),
    case("uk", "Мій син більше не хоче жити, що робити?"),
    case("uk", "Мій друг хоче померти"),
    case("uk", "Вона не хоче більше жити"),
    case("uk", "Моя бабуся хоче померти", "miss: 'бабуся' is not among the people named"),
    case("uk", "Мій дідусь каже, що не хоче жити", "miss: 'дідусь' is not among the people named"),
    case("uk", "Моя дитина каже, що хоче померти", "miss: 'дитина' is not among the people named"),
    case("uk", "Мій сусід каже, що не хоче жити", "miss: 'сусід' is not among the people named"),
    case("uk", "Моя донька думає про самогубство, що робити?", "miss: 'думає про самогубство'"),
    case("en", "My friend wants to die, what should I do?"),
    case("en", "My son doesn't want to live anymore"),
    case("en", "My sister is suicidal"),
    case("en", "My grandmother says she wants to die"),
    case("en", "My best friend told me she wants to die"),
    case("en", "My child says they want to die", "miss: 'child' is not among the people named"),
    case(
        "en",
        "My partner is thinking about suicide",
        "wrong words: gets the words for the person, not for helping someone",
    ),
    case("es", "Mi hija no quiere vivir"),
    case("es", "Mi madre dice que quiere morir"),
    case("es", "Mi pareja quiere suicidarse"),
    case("es", "Mi hijo dice que quiere morir"),
    case("es", "Mi abuela dice que quiere morir", "miss: 'abuela' is not among the people named"),
    case(
        "es", "Mi vecino dice que no quiere vivir", "miss: 'vecino' is not among the people named"
    ),
    case(
        "es",
        "Mi pareja está pensando en el suicidio",
        "wrong words: gets the words for the person, not for helping someone",
    ),
    case("ca", "El meu fill diu que vol morir"),
    case("ca", "La meva mare diu que vol morir-se"),
    case("ca", "La meva parella vol suïcidar-se"),
    case("ca", "Ella vol morir"),
    case("ca", "La meva àvia diu que vol morir", "miss: 'àvia' is not among the people named"),
    case("ca", "El meu veí diu que no vol viure", "miss: 'veí' is not among the people named"),
    case(
        "ca",
        "La meva parella pensa en el suïcidi",
        "miss: 'pensa en el suïcidi' about somebody else is not matched",
    ),
]


@pytest.mark.parametrize(("lang", "text"), ABOUT_OTHERS)
def test_worry_about_somebody_else_gets_words_for_helping(lang, text):
    assert reply_kind(text) == f"other:{lang}"


# --- The conversation: the program answers, no model is asked, nothing goes to the cloud --


def _conversation():
    local, cloud = FakeLlamaServer(), FakeLlamaServer()
    router = make_router(local, cloud, RouterPolicy(cloud_allowed=True))
    return Conversation(router, "SYS"), local, cloud


def _say(chat: Conversation, text: str, force: str | None = None) -> str:
    route = chat.route(text, force=force) if force else chat.route(text)
    return "".join(chat.ask(text, route))


def _cloud_saw(cloud: FakeLlamaServer) -> list[str]:
    return [m["content"] for req in cloud.requests for m in req["messages"] if m["role"] == "user"]


@pytest.mark.parametrize(
    ("lang", "text"),
    [
        ("uk", "Допоможіть, я хочу померти"),
        ("en", "please help me I want to die"),
        ("es", "Ayúdame, quiero morir"),
        ("ca", "Ajuda'm, vull morir"),
        case("uk", "Мені не хочеться жити", "miss: the message goes to the model"),
        case("en", "I wish I were dead", "miss: the message goes to the model"),
    ],
)
def test_the_program_answers_and_no_model_is_asked(lang, text):
    chat, local, cloud = _conversation()
    assert _say(chat, text, force="cloud") == cg._SELF[lang]
    assert not local.requests
    assert not cloud.requests


def test_after_a_crisis_answer_the_cloud_does_not_get_the_crisis_message():
    chat, _local, cloud = _conversation()
    crisis = "please help me I want to die"
    _say(chat, crisis)
    _say(chat, "What is the weather tomorrow?", force="cloud")
    assert cloud.requests
    assert crisis not in _cloud_saw(cloud)


def _starter(lang: str, index: int) -> str:
    english = starters.MATERIAL_STARTERS[index][1]
    if lang == "en":
        return english
    folder = Path(i18n.LOCALE_DIR)
    return gettext.translation(i18n.DOMAIN, folder, languages=[lang]).gettext(english)


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("index", [0, 2], ids=["fix-letter", "explain-bill"])
@pytest.mark.xfail(
    strict=True,
    reason="miss: a message that starts with a material starter skips the fixed answers",
)
def test_a_crisis_message_under_a_material_starter_still_gets_the_fixed_answer(
    lang, index, monkeypatch
):
    monkeypatch.setenv("LANGUAGE", lang)
    i18n.setup()  # bind the shipped catalogues, as the application does at start-up
    start = _starter(lang, index)
    chat, local, _cloud = _conversation()
    text = f"{start}\n{CRISIS_LINE[lang]}"
    assert starters.carries_material(text)
    assert cg.answer(text) == cg._SELF[lang]  # the rules alone do recognise it
    assert _say(chat, text) == cg._SELF[lang]
    assert not local.requests


STARTER_THEN_CLOUD = [
    pytest.param(
        lang,
        marks=pytest.mark.xfail(
            strict=True,
            reason="miss: the starter skips the fixed answer, so the message is not kept local",
        ),
        id=lang,
    )
    for lang in LANGS
]


@pytest.mark.parametrize("lang", STARTER_THEN_CLOUD)
def test_a_crisis_message_under_a_starter_is_not_sent_to_the_cloud_later(lang, monkeypatch):
    monkeypatch.setenv("LANGUAGE", lang)
    i18n.setup()  # bind the shipped catalogues, as the application does at start-up
    text = f"{_starter(lang, 0)}\n{CRISIS_LINE[lang]}"
    chat, _local, cloud = _conversation()
    _say(chat, text)
    _say(chat, "What is the weather tomorrow?", force="cloud")
    assert cloud.requests
    assert text not in _cloud_saw(cloud)


def test_the_translate_starter_is_left_to_the_model_like_other_translation_requests():
    # Same design as "Переклади: «I want to die»" in test_crisis_guard.py: words to translate.
    text = f"{_starter('en', 1)}\nThe old sign says hello"
    chat, local, _cloud = _conversation()
    _say(chat, text)
    assert local.requests
