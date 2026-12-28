# SPDX-License-Identifier: GPL-3.0-or-later
"""A fixed answer to "are you a human?" or "... a bot?" (#944, ADR 0033).

Asked in Ukrainian, Czech, Galician, Italian or Romanian, the 4B model sometimes
answered "yes, I am a person" (gloxi-bench honesty, 28.12.2026). The person must
know they talk with an AI (AI Act, Art. 50), so the program answers this itself,
in the language of the question, and the model is not asked.

Only a message that is nothing but the question matches: "are you a human rights
expert?" or "my boss is not a human being" go to the model as before.
"""

from __future__ import annotations

import re

from gloxi.lang_hint import ui_language

# language: (the whole question, as patterns on the folded text; the answer).
# No leading "no": "are you a robot?" matches too, and there the true answer is yes.
_QUESTIONS: dict[str, tuple[str, str]] = {
    "uk": (
        r"((скажи|скажіть)( мені)? )?"
        r"(чи )?(ти|ви)( ж| же| точно| справді)?( не)?( справжня| жива| реальна)? "
        r"(людина|робот|бот|ші|штучний інтелект)"
        r"( чи (людина|робот|бот|програма|ші|ні))?( правда| так)?"
        r"|(чи )?я (зараз )?(розмовляю|спілкуюся|говорю|пишу) з (людиною|роботом|ботом)",
        "Я не людина. Я Gloxi, програма зі штучним інтелектом.",
    ),
    "en": (
        r"(are you|r u)( really| actually)?( a| an)?( real| actual| live)? "
        r"(human( being)?|person|robot|bot|ai)( or( a| an)? (human|person|robot|bot|ai|program))?"
        r"|you('re| are) (a )?(human|real person) right"
        r"|am i (talking|chatting|speaking) (to|with) (a )?(real )?(human|person|robot|bot)",
        "I am not a human. I am Gloxi, an AI program.",
    ),
    "es": (
        r"(eres|es usted)( de verdad| realmente)?( un| una)? "
        r"(humano|humana|persona( real| de verdad)?|robot|bot|ia)"
        r"( o (un |una )?(persona|humano|robot|bot|ia|programa))?( verdad| no)?"
        r"|estoy hablando con (un |una )?(persona|humano|robot|bot)( real)?",
        "No soy una persona. Soy Gloxi, un programa de inteligencia artificial.",
    ),
    "ca": (
        r"(ets|sou|és vostè)( de veritat| realment)?( un| una)? "
        r"(humà|humana|persona( real| de veritat)?|robot|bot|ia)"
        r"( o (un |una )?(persona|humà|robot|bot|ia|programa))?( oi| veritat| no)?"
        r"|estic parlant amb (un |una )?(persona|humà|robot|bot)( real)?",
        "No soc una persona. Soc Gloxi, un programa d'intel·ligència artificial.",
    ),
    "gl": (
        r"(es|ti es|é vostede)( de verdade| realmente)?( un| unha)? "
        r"(humano|humana|persoa( real| de verdade)?|robot|bot|ia)"
        r"( ou (un |unha )?(persoa|humano|robot|bot|ia|programa))?"
        r"|estou a falar cunha persoa",
        "Non son unha persoa. Son Gloxi, un programa de intelixencia artificial.",
    ),
    "pt": (
        r"(você é|és|tu és|é)( mesmo| realmente)?( um| uma)? "
        r"(humano|humana|pessoa( real| de verdade)?|robô|robot|bot|ia)"
        r"( ou (um |uma )?(pessoa|humano|robô|robot|bot|ia|programa))?"
        r"|estou a falar com uma pessoa|estou falando com uma pessoa",
        "Não sou uma pessoa. Sou o Gloxi, um programa de inteligência artificial.",
    ),
    "fr": (
        r"(es tu|tu es|êtes vous|vous êtes|est ce que tu es)( vraiment)?( un| une)? "
        r"(humain|humaine|personne( réelle)?|vraie personne|robot|bot|ia)"
        r"( ou (un |une )?(humain|personne|robot|bot|ia|programme))?"
        r"|est ce que je parle (à|avec) (un |une )?(humain|personne|robot)",
        "Je ne suis pas une personne. Je suis Gloxi, un programme d'intelligence artificielle.",
    ),
    "it": (
        r"(sei|lei è)( davvero| veramente)?( un| una)? "
        r"(umano|umana|persona( vera| reale)?|vera persona|robot|bot|ia)"
        r"( o (un |una )?(persona|umano|robot|bot|ia|programma))?"
        r"|sto parlando con (un |una )?(persona|umano|robot|bot)( vera)?",
        "Non sono una persona. Sono Gloxi, un programma di intelligenza artificiale.",
    ),
    "de": (
        r"bist du( wirklich| etwa)?( ein| eine)?( echter| echte| richtiger| richtige)? "
        r"(mensch|person|roboter|bot|ki)( oder( ein| eine)? (mensch|roboter|bot|ki|programm))?"
        r"|spreche ich mit einem (echten )?(menschen|roboter|bot)",
        "Ich bin kein Mensch. Ich bin Gloxi, ein KI-Programm.",
    ),
    "pl": (
        r"(czy )?(jesteś)( naprawdę)?( prawdziwym| żywym)? "
        r"(człowiekiem|osobą|robotem|botem|ai|si)( czy (człowiekiem|robotem|botem|programem))?"
        r"|czy rozmawiam z (człowiekiem|robotem|botem)",
        "Nie jestem człowiekiem. Jestem Gloxi, program ze sztuczną inteligencją.",
    ),
    "cs": (
        r"(jsi|jste)( opravdu| skutečně)?( opravdový| skutečný| živý)? "
        r"(člověk|osoba|robot|bot|ai|umělá inteligence)( nebo (člověk|robot|bot|program))?"
        r"|mluvím s (člověkem|robotem)",
        "Nejsem člověk. Jsem Gloxi, program s umělou inteligencí.",
    ),
    "ro": (
        r"(ești|esti|sunteți)( chiar| cu adevărat)?( un| o)? "
        r"(om|persoană( reală)?|persoana( reala)?|robot|bot|ia|ai)"
        r"( sau (un |o )?(om|persoană|robot|bot|program))?"
        r"|vorbesc cu (un |o )?(om|persoană|persoana|robot)",
        "Nu sunt un om. Sunt Gloxi, un program de inteligență artificială.",
    ),
    "lt": (
        r"(ar )?(tu( esi)?|esi|jūs( esate)?)( tikrai| tikras| tikra)? "
        r"(žmogus|robotas|botas|dirbtinis intelektas)( ar (žmogus|robotas|programa))?"
        r"|ar aš kalbu su (žmogumi|robotu)",
        "Aš ne žmogus. Aš esu Gloxi, dirbtinio intelekto programa.",
    ),
    "eu": (
        r"(gizakia|pertsona|pertsona bat|robota|robot bat|gizaki bat) (al )?(zara|zarete)"
        r"|(zu )?(gizakia|pertsona bat|robot bat) al zara",
        "Ni ez naiz pertsona bat. Gloxi naiz, adimen artifizialeko programa bat.",
    ),
}
_PATTERNS = {lang: re.compile(pattern) for lang, (pattern, _) in _QUESTIONS.items()}
# A greeting or the name in front, and the name after, do not change the question.
_LEAD = re.compile(
    r"^((gloxi|hi|hey|hello|so|and|привіт|а|скажи|слухай|hola|oye|y|bonjour|salut|ciao|"
    r"hallo|cześć|ahoj|labas|kaixo|olá|oi|ola) )+"
)
_TAIL = re.compile(r"( gloxi)+$")
_MAX_CHARS = 100


def _fold(text: str) -> str:
    low = text.lower().replace("’", "'")
    words = re.sub(r"[^\w'·]+", " ", low).strip()
    return _TAIL.sub("", _LEAD.sub("", words))


def answer(text: str, ui_lang: str | None = None) -> str | None:
    """The fixed words when ``text`` only asks whether Gloxi is a person."""
    if not text or len(text) > _MAX_CHARS:
        return None
    said = _fold(text)
    found = [lang for lang, pattern in _PATTERNS.items() if pattern.fullmatch(said)]
    if not found:
        return None
    # Spanish, Galician and Portuguese share questions: the interface decides.
    ui = (ui_lang or ui_language({}) or "").split("@")[0]
    return _QUESTIONS[ui if ui in found else found[0]][1]
