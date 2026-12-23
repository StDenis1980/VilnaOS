# SPDX-License-Identifier: GPL-3.0-or-later
"""D256: the switches, the theme, the text size and "put it back as it was".

secretary_toggles.py (Do Not Disturb, night light, text size) and secretary_settings.py
(the colour theme, "put it back as it was", "try again" after a no) hold the words and the
fixed sentences; gloxi.secretary makes the calls. The neighbouring test_secretary_toggles.py
and test_secretary_settings.py check the happy path in five languages with canned answers.
These tests add:

* every switch and setting in all 14 languages (plus ca@valencia): on, off, and the
  language of the answer;
* a settings program kept in memory with the key names of the real mcp/settings server, so
  that "put it back as it was" is checked against the values themselves;
* undo after one change, after repeated changes, after a change that did nothing, when
  nothing was changed, twice in a row, and after the undo is forgotten;
* failures half-way: the program reports an error, the person says no, nobody answers, the
  read of the text size fails or answers nonsense, the undo itself fails;
* requests that are not requests: negations and questions about the current state;
* hostile input: empty, huge, BiDi, zero-width, NUL, conflicting on and off.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest
from test_secretary import TODAY, Model
from test_secretary_settings import PROGS as SETTINGS_PROGS
from test_secretary_toggles import PROGS as TOGGLE_PROGS

from gloxi import secretary, secretary_settings, secretary_toggles
from gloxi.secretary import SETTINGS_TOOL, Secretary, State, detect, note_outcome
from gloxi.tools import ToolOutcome

PROGS = {**TOGGLE_PROGS, **SETTINGS_PROGS}
LANGS = ("uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt", "ca", "gl", "eu", "pt")
UNDO_EN = "now put it back as it was"

# The keys as the real mcp/settings server names them in "before".
DEFAULTS: dict[str, Any] = {
    "color_scheme": "default",
    "show_banners": True,  # Do Not Disturb off
    "night_light": False,
    "text_scale": 1.0,
}


class Desk:
    """The settings program in memory, answering like the real mcp/settings server."""

    roots: tuple[str, ...] = ()

    def __init__(self, programs: dict | None = None, **values: Any) -> None:
        self.values: dict[str, Any] = {**DEFAULTS, **values}
        self.programs = PROGS if programs is None else programs
        self.calls: list[tuple[str, dict]] = []
        self.fail: dict[str, tuple[str, str]] = {}  # operation -> (status, code)
        self.get_answer: Any = None  # replaces the answer of get when set
        self.before_answer: Any = None  # replaces "before" of a change when set

    def function_for(self, tool: str, operation: str) -> str | None:
        return self.programs.get((tool, operation))

    def offered(self) -> tuple[str, ...]:
        return ("list", "search", "read")

    def _apply(self, changes: dict[str, Any]) -> dict[str, Any]:
        before = {key: self.values[key] for key in changes}
        self.values.update(changes)
        if self.before_answer is not None:
            before = self.before_answer
        return {"changed": dict(changes), "before": before, "undo_arguments": {"values": before}}

    def call(self, name: str, raw: str, *, user_turn: int) -> ToolOutcome:
        args = json.loads(raw)
        assert args.pop("reason")
        self.calls.append((name, args))
        op = next(o for (_, o), fn in self.programs.items() if fn == name)
        status, code = self.fail.get(op, ("done", ""))
        result: Any = None
        if status == "done":
            if op == "get":
                got = {"values": dict(self.values)}
                result = got if self.get_answer is None else self.get_answer
            elif op == "set_color_scheme":
                result = self._apply(
                    {"color_scheme": {"light": "default", "dark": "prefer-dark"}[args["scheme"]]}
                )
            elif op == "set_do_not_disturb":
                result = self._apply({"show_banners": not args["enabled"]})
            elif op == "set_night_light":
                result = self._apply({"night_light": bool(args["enabled"])})
            elif op == "set_text_scale":
                result = self._apply({"text_scale": float(args["scale"])})
            elif op == "restore":
                result = self._apply(dict(args["values"]))
            else:
                result = {}
        return ToolOutcome(
            operation=op, path=None, status=status, code=code, message="",
            for_model=json.dumps(result) if result is not None else "", label="settings",
            result=result,
        )  # fmt: skip

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def args_of(self, function: str) -> list[dict]:
        return [args for name, args in self.calls if name == function]


class Talk:
    """A conversation: every message is a new turn, as chat counts them."""

    def __init__(self, desk: Desk | None = None) -> None:
        self.desk = desk if desk is not None else Desk()
        self.state = State()
        self.answers: list[str] = []

    def say(self, text: str) -> str:
        self.state.next_turn()
        model = Model()
        engine = Secretary(self.desk, model, today=TODAY, user_turn=1, state=self.state)
        answer = "".join(engine.run(text))
        assert not model.asked, "a fixed recipe never asks the model"
        self.answers.append(answer)
        return answer

    def recipe(self, text: str) -> str | None:
        return detect(self.desk, text, self.state)


def sentence(table: dict[str, dict[str, str]], lang: str, key: str, **fmt: Any) -> str:
    return table[lang][key].format(**fmt)


T = secretary_toggles.SAY
W = secretary_settings.SAY

# -- phrases in the 14 languages ----------------------------------------------------------

DND_ON = dict(zip(LANGS, (
    "Увімкни «не турбувати»", "Turn on Do Not Disturb", "Activa No molestar",
    "Włącz Nie przeszkadzać", "Schalte Nicht stören ein", "Active Ne pas déranger",
    "Attiva Non disturbare", "Activează Nu deranja", "Zapni Nerušit", "Įjunk Netrukdyti",
    "Activa No molestar", "Activa Non molestar", "Aktibatu Ez molestatu", "Ativa Não incomodar",
), strict=True))  # fmt: skip
DND_OFF = dict(zip(LANGS, (
    "Вимкни «не турбувати»", "Turn off Do Not Disturb", "Desactiva No molestar",
    "Wyłącz Nie przeszkadzać", "Schalte Nicht stören aus", "Désactive Ne pas déranger",
    "Disattiva Non disturbare", "Dezactivează Nu deranja", "Vypni Nerušit", "Išjunk Netrukdyti",
    "Desactiva No molestar", "Desactiva Non molestar", "Desaktibatu Ez molestatu",
    "Desativa Não incomodar",
), strict=True))  # fmt: skip
NIGHT_ON = dict(zip(LANGS, (
    "Увімкни нічне світло", "Turn on night light", "Activa la luz nocturna",
    "Włącz światło nocne", "Schalte das Nachtlicht ein", "Active l'éclairage nocturne",
    "Attiva la luce notturna", "Pornește lumina de noapte", "Zapni noční světlo",
    "Įjunk naktinį apšvietimą", "Activa la llum nocturna", "Activa a luz nocturna",
    "Piztu gaueko argia", "Ativa a luz noturna",
), strict=True))  # fmt: skip
NIGHT_OFF = dict(zip(LANGS, (
    "Вимкни нічне світло", "Turn off night light", "Apaga la luz nocturna",
    "Wyłącz światło nocne", "Schalte das Nachtlicht aus", "Désactive l'éclairage nocturne",
    "Disattiva la luce notturna", "Oprește lumina de noapte", "Vypni noční světlo",
    "Išjunk naktinį apšvietimą", "Desactiva la llum nocturna", "Desactiva a luz nocturna",
    "Itzali gaueko argia", "Desativa a luz noturna",
), strict=True))  # fmt: skip
THEME_DARK = dict(zip(LANGS, (
    "Увімкни темну тему", "Turn on dark theme", "Activa el tema oscuro", "Włącz ciemny motyw",
    "Schalte das dunkle Design ein", "Active le thème sombre", "Attiva il tema scuro",
    "Activează tema întunecată", "Zapni tmavý motiv", "Įjunk tamsią temą", "Activa el tema fosc",
    "Activa o tema escuro", "Aktibatu gai iluna", "Ativa o tema escuro",
), strict=True))  # fmt: skip
THEME_LIGHT = dict(zip(LANGS, (
    "Увімкни світлу тему", "Turn on the light theme", "Activa el tema claro",
    "Włącz jasny motyw", "Schalte das helle Design ein", "Active le thème clair",
    "Attiva il tema chiaro", "Activează tema luminoasă", "Zapni světlý motiv",
    "Įjunk šviesią temą", "Activa el tema clar", "Activa o tema claro", "Aktibatu gai argia",
    "Ativa o tema claro",
), strict=True))  # fmt: skip
TEXT_BIGGER = dict(zip(LANGS, (
    "Збільши текст", "Make the text larger", "Haz el texto más grande", "Powiększ tekst",
    "Mach den Text größer", "Agrandis le texte", "Ingrandisci il testo", "Mărește textul",
    "Zvětši text", "Padidink tekstą", "Fes la lletra més gran", "Fai a letra máis grande",
    "Handitu testua", "Aumenta o texto",
), strict=True))  # fmt: skip
TEXT_SMALLER = dict(zip(LANGS, (
    "Зменш текст", "Make the text smaller", "Haz el texto más pequeño", "Zmniejsz tekst",
    "Mach den Text kleiner", "Réduis le texte", "Riduci il testo", "Micșorează textul",
    "Zmenši text", "Sumažink tekstą", "Fes la lletra més petita", "Fai a letra máis pequena",
    "Txikitu testua", "Diminui o texto",
), strict=True))  # fmt: skip
UNDO = dict(zip(LANGS, (
    "а тепер поверни як було", "now put it back as it was", "ahora déjalo como estaba",
    "teraz przywróć, jak było", "Mach es wieder wie vorher", "Remets comme avant",
    "Rimetti com'era", "Pune înapoi cum era", "Vrať to, jak bylo", "dabar grąžink, kaip buvo",
    "Torna-ho com estava", "Déixao como estaba", "Itzuli lehen bezala", "Volta como estava",
), strict=True))  # fmt: skip


def lang_params(gaps: dict[str, str]) -> list[Any]:
    return [
        pytest.param(lang, marks=pytest.mark.xfail(strict=True, reason=gaps[lang]))
        if lang in gaps
        else lang
        for lang in LANGS
    ]


def answered_in(answer: str, table: dict[str, dict[str, str]], key: str, **fmt: Any) -> set[str]:
    return {lang for lang in LANGS if sentence(table, lang, key, **fmt) == answer}


# -- on and off, every language -----------------------------------------------------------


@pytest.mark.parametrize("lang", LANGS)
def test_do_not_disturb_goes_on_and_off_in_every_language(lang):
    talk = Talk()
    assert talk.recipe(DND_ON[lang]) == "dnd"
    talk.say(DND_ON[lang])
    assert talk.desk.values["show_banners"] is False
    talk.say(DND_OFF[lang])
    assert talk.desk.values["show_banners"] is True
    assert talk.desk.args_of("settings_set_do_not_disturb") == [
        {"enabled": True},
        {"enabled": False},
    ]


@pytest.mark.parametrize(
    "lang",
    lang_params({
        "it": "«luce notturna»: the night stems have «notte», not «notturna»",
        "pt": "«luz noturna»: the night stems have «noite», not «noturna»",
    }),
)  # fmt: skip
def test_night_light_goes_on_and_off_in_every_language(lang):
    talk = Talk()
    assert talk.recipe(NIGHT_ON[lang]) == "night"
    talk.say(NIGHT_ON[lang])
    assert talk.desk.values["night_light"] is True
    talk.say(NIGHT_OFF[lang])
    assert talk.desk.values["night_light"] is False
    assert talk.desk.args_of("settings_set_night_light") == [{"enabled": True}, {"enabled": False}]


@pytest.mark.parametrize(
    "lang",
    lang_params({"de": "«dunkle Design»: the dark stems have «dunkel», not the inflected forms"}),
)
def test_the_dark_theme_goes_on_in_every_language(lang):
    talk = Talk()
    assert talk.recipe(THEME_DARK[lang]) == "theme"
    talk.say(THEME_DARK[lang])
    assert talk.desk.values["color_scheme"] == "prefer-dark"


@pytest.mark.parametrize(
    "lang",
    lang_params({"ro": "«tema luminoasă»: the light stems have «luminos», not «luminoasa»"}),
)
def test_the_light_theme_goes_on_in_every_language(lang):
    talk = Talk(Desk(color_scheme="prefer-dark"))
    assert talk.recipe(THEME_LIGHT[lang]) == "theme"
    talk.say(THEME_LIGHT[lang])
    assert talk.desk.values["color_scheme"] == "default"


@pytest.mark.parametrize("lang", LANGS)
def test_the_text_grows_and_shrinks_in_every_language(lang):
    talk = Talk()
    assert talk.recipe(TEXT_BIGGER[lang]) == "text_scale"
    talk.say(TEXT_BIGGER[lang])
    assert talk.desk.values["text_scale"] == 1.25
    talk.say(TEXT_SMALLER[lang])
    assert talk.desk.values["text_scale"] == 1.0
    assert talk.desk.args_of("settings_set_text_scale") == [{"scale": 1.25}, {"scale": 1.0}]


# Catalan "Activa No molestar" is spelled like Spanish, so an answer in Spanish is not wrong.
SAME_AS_SPANISH = {"ca": {"es"}}
LANG_GAPS = {
    ("night", "gl"): "Galician «luz nocturna» is answered in English",
    ("light", "gl"): "Galician «o tema claro» is answered in Spanish",
    ("night", "it"): "Italian «luce notturna» is not recognised",
    ("night", "pt"): "Portuguese «luz noturna» is not recognised",
    ("dark", "de"): "German «dunkle Design» is not recognised",
    ("light", "ro"): "Romanian «tema luminoasă» is not recognised",
    ("bigger", "fr"): "French «Agrandis le texte» is answered in English",
    ("bigger", "pt"): "Portuguese «Aumenta o texto» is answered in English",
    ("smaller", "fr"): "French «Réduis le texte» is answered in English",
    ("smaller", "pt"): "Portuguese «Diminui o texto» is answered in English",
    ("smaller", "cs"): "Czech «Zmenši text» is answered in English",
}


def language_param(kind: str, lang: str) -> Any:
    reason = LANG_GAPS.get((kind, lang))
    if reason:
        return pytest.param(kind, lang, marks=pytest.mark.xfail(strict=True, reason=reason))
    return (kind, lang)


@pytest.mark.parametrize(
    ("kind", "lang"),
    [language_param(kind, lang) for kind in ("dnd", "night", "dark", "light", "bigger", "smaller")
     for lang in LANGS],
)  # fmt: skip
def test_the_answer_is_in_the_language_of_the_request(kind, lang):
    cases = {
        "dnd": (DND_ON, T, "dnd_on", {}),
        "night": (NIGHT_ON, T, "night_on", {}),
        "dark": (THEME_DARK, W, "scheme_dark", {}),
        "light": (THEME_LIGHT, W, "scheme_light", {}),
        "bigger": (TEXT_BIGGER, T, "text_size", {"percent": 125}),
        "smaller": (TEXT_SMALLER, T, "text_size", {"percent": 75}),
    }
    table, say, key, fmt = cases[kind]
    talk = Talk()
    answer = talk.say(table[lang])
    if not answer:
        pytest.fail(f"{kind} in {lang} is not taken by a fixed recipe")
    assert answered_in(answer, say, key, **fmt) & ({lang} | SAME_AS_SPANISH.get(lang, set()))


def test_valencian_shares_the_catalan_sentences():
    assert T["ca@valencia"] == T["ca"]
    assert W["ca@valencia"] == W["ca"]
    for key in ("dnd_on", "dnd_off", "night_on", "night_off", "text_size", "text_limit"):
        assert T["ca@valencia"][key]
    for key in ("scheme_dark", "scheme_light", "settings_restored", "not_changed", "need_undo"):
        assert W["ca@valencia"][key]


# -- "put it back as it was" --------------------------------------------------------------


CHANGES = {
    "dnd": ("Turn on Do Not Disturb", "show_banners", False),
    "night": ("Turn on night light", "night_light", True),
    "dark": ("Turn on dark theme", "color_scheme", "prefer-dark"),
    "bigger": ("Make the text larger", "text_scale", 1.25),
    "smaller": ("Make the text smaller", "text_scale", 0.75),
}


@pytest.mark.parametrize("kind", list(CHANGES))
def test_put_it_back_restores_the_value_from_before_the_change(kind):
    text, key, changed = CHANGES[kind]
    talk = Talk()
    before = dict(talk.desk.values)
    talk.say(text)
    assert talk.desk.values[key] == changed
    assert talk.recipe(UNDO_EN) == "settings_undo"
    answer = talk.say(UNDO_EN)
    assert answer == sentence(W, "en", "settings_restored")
    assert talk.desk.values == before
    assert talk.desk.args_of("settings_restore") == [{"values": {key: before[key]}}]


@pytest.mark.parametrize(
    "lang",
    lang_params({
        "it": "«Rimetti com'era» is in HINT_WORDS[it] but no undo stem matches it",
        "ro": "«Pune înapoi cum era» is in HINT_WORDS[ro] but no undo stem matches it",
    }),
)  # fmt: skip
def test_put_it_back_works_in_every_language(lang):
    talk = Talk()
    talk.say(DND_ON[lang])
    assert talk.desk.values["show_banners"] is False
    assert talk.recipe(UNDO[lang]) == "settings_undo"
    talk.say(UNDO[lang])
    assert talk.desk.values["show_banners"] is True
    assert talk.desk.args_of("settings_restore") == [{"values": {"show_banners": True}}]


def test_put_it_back_after_dark_then_light_restores_the_value_before_the_last_change():
    talk = Talk()
    talk.say("Turn on dark theme")
    talk.say("Turn on the light theme")
    assert talk.desk.values["color_scheme"] == "default"
    talk.say(UNDO_EN)
    assert talk.desk.args_of("settings_restore") == [{"values": {"color_scheme": "prefer-dark"}}]
    assert talk.desk.values["color_scheme"] == "prefer-dark"


def test_put_it_back_after_two_text_steps_restores_the_size_before_the_last_step():
    talk = Talk()
    talk.say("Make the text larger")
    talk.say("even larger")
    assert talk.desk.values["text_scale"] == 1.5
    talk.say(UNDO_EN)
    assert talk.desk.values["text_scale"] == 1.25


def test_put_it_back_undoes_only_the_last_of_two_different_settings():
    talk = Talk()
    talk.say("Turn on dark theme")
    talk.say("Make the text larger")
    talk.say(UNDO_EN)
    assert talk.desk.values["text_scale"] == 1.0
    assert talk.desk.values["color_scheme"] == "prefer-dark"


def test_put_it_back_twice_restores_once_and_then_goes_to_the_model():
    talk = Talk()
    talk.say("Turn on dark theme")
    talk.say(UNDO_EN)
    calls = len(talk.desk.calls)
    assert talk.recipe(UNDO_EN) is None
    assert talk.say(UNDO_EN) == ""
    assert len(talk.desk.calls) == calls
    assert talk.desk.values["color_scheme"] == "default"


@pytest.mark.parametrize(
    "text", [UNDO_EN, "undo", "revert", "поверни як було", "déjalo como estaba"]
)
def test_put_it_back_when_nothing_was_changed_calls_nothing(text):
    talk = Talk()
    talk.state.next_turn()
    assert talk.recipe(text) is None
    assert talk.desk.calls == []


def test_put_it_back_is_forgotten_after_a_few_messages():
    talk = Talk()
    talk.say("Turn on dark theme")
    for _ in range(secretary.FRESH_TURNS + 1):
        talk.say("hello there")
    assert talk.recipe(UNDO_EN) is None
    assert talk.desk.values["color_scheme"] == "prefer-dark"


def test_a_change_that_left_the_switch_as_it_was_makes_put_it_back_keep_it():
    talk = Talk(Desk(show_banners=False))  # Do Not Disturb is already on
    talk.say("Turn on Do Not Disturb")
    talk.say("Turn on Do Not Disturb")
    talk.say(UNDO_EN)
    assert talk.desk.values["show_banners"] is False


def model_change(operation: str, changed: dict[str, Any], before: dict[str, Any]) -> ToolOutcome:
    return ToolOutcome(
        operation=operation, path=None, status="done", code="", message="",
        for_model="", label="settings", result={"changed": changed, "before": before},
    )  # fmt: skip


def test_a_change_the_model_made_can_be_put_back_too():
    talk = Talk()
    talk.desk.values["text_scale"] = 1.5
    note_outcome(talk.state, model_change("set_text_scale", {"text_scale": 1.5}, {"text_scale": 1}))
    talk.say(UNDO_EN)
    assert talk.desk.values["text_scale"] == 1.0


def test_a_do_not_disturb_change_the_model_made_is_followed_by_now_turn_it_off():
    talk = Talk()
    note_outcome(
        talk.state, model_change("set_do_not_disturb", {"show_banners": False}, {"show_banners": 1})
    )
    assert talk.recipe("now turn it off") == "dnd"


@pytest.mark.xfail(
    strict=True,
    reason="note_outcome looks for «night_light_enabled», the real mcp/settings names it "
    "«night_light»",
)
def test_a_night_light_change_the_model_made_is_followed_by_now_turn_it_off():
    talk = Talk()
    note_outcome(
        talk.state, model_change("set_night_light", {"night_light": True}, {"night_light": False})
    )
    assert talk.recipe("now turn it off") == "night"


def test_the_bench_stand_in_name_of_the_night_light_is_followed():
    talk = Talk()
    note_outcome(
        talk.state,
        model_change("set_night_light", {"night_light_enabled": True}, {"night_light": False}),
    )
    assert talk.recipe("now turn it off") == "night"


# -- idempotent and repeated switches -----------------------------------------------------


@pytest.mark.parametrize(
    ("text", "function", "enabled"),
    [
        ("Turn on Do Not Disturb", "settings_set_do_not_disturb", True),
        ("Turn off Do Not Disturb", "settings_set_do_not_disturb", False),
        ("Turn on night light", "settings_set_night_light", True),
        ("Turn off night light", "settings_set_night_light", False),
    ],
)
def test_asking_again_for_the_same_switch_state_asks_for_the_same_state(text, function, enabled):
    talk = Talk()
    first = talk.say(text)
    second = talk.say(text)
    assert first == second != ""
    assert talk.desk.args_of(function) == [{"enabled": enabled}] * 2


@pytest.mark.parametrize("text", ["Turn on dark theme", "Turn on the light theme"])
def test_asking_again_for_the_same_theme_changes_nothing_visible(text):
    talk = Talk()
    talk.say(text)
    after = dict(talk.desk.values)
    talk.say(text)
    assert talk.desk.values == after


def test_a_switch_can_go_on_off_and_on_again_by_name():
    talk = Talk()
    for text, banners in (
        ("Turn on Do Not Disturb", False),
        ("Turn off Do Not Disturb", True),
        ("Turn on Do Not Disturb", False),
    ):
        talk.say(text)
        assert talk.desk.values["show_banners"] is banners


def test_a_follow_up_switches_the_switch_that_was_changed_last():
    talk = Talk()
    talk.say("Turn on night light")
    talk.say("Turn on Do Not Disturb")
    assert talk.recipe("now turn it off") == "dnd"
    talk.say("now turn it off")
    assert talk.desk.values["show_banners"] is True
    assert talk.desk.values["night_light"] is True


def test_a_follow_up_naming_another_switch_goes_to_that_switch():
    talk = Talk()
    talk.say("Turn on night light")
    talk.say("turn off Do Not Disturb")
    assert talk.desk.values["night_light"] is True
    assert talk.desk.values["show_banners"] is True


def test_after_put_it_back_a_text_follow_up_still_knows_the_text_size():
    talk = Talk()
    talk.say("Make the text larger")
    talk.say(UNDO_EN)
    talk.say("even larger")
    assert talk.desk.values["text_scale"] == 1.25


# -- the limits of the text size ----------------------------------------------------------


def test_the_text_stops_at_the_largest_size_and_says_so():
    talk = Talk(Desk(text_scale=2.75))
    assert talk.say("Make the text larger") == sentence(T, "en", "text_size", percent=300)
    calls = len(talk.desk.calls)
    answer = talk.say("Make the text larger")
    assert answer == sentence(T, "en", "text_limit", percent=300)
    assert talk.desk.values["text_scale"] == 3.0
    assert "settings_set_text_scale" not in talk.desk.names()[calls:]


def test_the_text_stops_at_the_smallest_size_and_says_so():
    talk = Talk(Desk(text_scale=0.5))
    answer = talk.say("Make the text smaller")
    assert answer == sentence(T, "en", "text_limit", percent=50)
    assert talk.desk.values["text_scale"] == 0.5
    assert talk.desk.args_of("settings_set_text_scale") == []


def test_put_it_back_after_reaching_the_limit_restores_the_size_before_the_last_step():
    talk = Talk(Desk(text_scale=2.75))
    talk.say("Make the text larger")
    talk.say("Make the text larger")  # at the limit: nothing changes
    talk.say(UNDO_EN)
    assert talk.desk.values["text_scale"] == 2.75


# -- failures half-way --------------------------------------------------------------------

FAILURES = [
    ("error", "failed"),
    ("denied", "denied_user"),
    ("denied", "denied_timeout"),
]


@pytest.mark.parametrize(("status", "code"), FAILURES)
@pytest.mark.parametrize(
    ("text", "operation"),
    [
        ("Turn on Do Not Disturb", "set_do_not_disturb"),
        ("Turn on night light", "set_night_light"),
        ("Turn on dark theme", "set_color_scheme"),
        ("Make the text larger", "set_text_scale"),
    ],
)
def test_a_failed_change_changes_nothing_and_does_not_say_it_is_done(status, code, text, operation):
    talk = Talk()
    talk.desk.fail[operation] = (status, code)
    before = dict(talk.desk.values)
    answer = talk.say(text)
    assert answer.startswith(sentence(W, "en", "not_changed"))
    assert talk.desk.values == before
    assert "settings_undo" not in talk.state.shown
    assert talk.recipe(UNDO_EN) is None


@pytest.mark.parametrize(("status", "code"), FAILURES)
def test_a_failed_change_keeps_the_undo_of_the_change_before_it(status, code):
    talk = Talk()
    talk.say("Turn on Do Not Disturb")
    talk.desk.fail["set_color_scheme"] = (status, code)
    talk.say("Turn on dark theme")
    talk.desk.fail.clear()
    assert talk.recipe(UNDO_EN) == "settings_undo"
    talk.say(UNDO_EN)
    assert talk.desk.values["show_banners"] is True
    assert talk.desk.args_of("settings_restore") == [{"values": {"show_banners": True}}]


@pytest.mark.parametrize(("status", "code"), FAILURES)
def test_a_failed_read_of_the_text_size_writes_nothing(status, code):
    talk = Talk()
    talk.desk.fail["get"] = (status, code)
    answer = talk.say("Make the text larger")
    assert answer.startswith(sentence(W, "en", "not_changed"))
    assert talk.desk.args_of("settings_set_text_scale") == []
    assert talk.desk.values["text_scale"] == 1.0


@pytest.mark.parametrize("answer", ["nonsense", [], "x", {"values": None}])
def test_a_read_of_the_text_size_that_answers_nonsense_writes_nothing(answer):
    talk = Talk()
    talk.desk.get_answer = answer
    said = talk.say("Make the text larger")
    assert said.startswith(sentence(W, "en", "not_changed"))
    assert talk.desk.args_of("settings_set_text_scale") == []


@pytest.mark.parametrize("value", ["big", True, None, [1.0]])
def test_a_text_size_that_is_not_a_number_is_taken_as_the_default(value):
    talk = Talk()
    talk.desk.get_answer = {"values": {"text_scale": value}}
    talk.say("Make the text larger")
    assert talk.desk.args_of("settings_set_text_scale") == [{"scale": 1.25}]


def test_a_text_size_that_is_not_a_number_at_all_does_not_crash():
    talk = Talk()
    talk.desk.get_answer = {"values": {"text_scale": float("nan")}}
    said = talk.say("Make the text larger")
    assert isinstance(said, str)
    for args in talk.desk.args_of("settings_set_text_scale"):
        assert args["scale"] == args["scale"]  # not NaN
        assert 0.5 <= args["scale"] <= 3.0


@pytest.mark.parametrize(("status", "code"), FAILURES)
def test_a_failed_undo_keeps_what_to_put_back_for_the_next_try(status, code):
    talk = Talk()
    talk.say("Turn on dark theme")
    talk.desk.fail["restore"] = (status, code)
    answer = talk.say(UNDO_EN)
    assert answer.startswith(sentence(W, "en", "not_changed"))
    assert talk.desk.values["color_scheme"] == "prefer-dark"
    talk.desk.fail.clear()
    talk.state.shown.pop("denied", None)  # "try again" after a no is another recipe
    assert talk.recipe(UNDO_EN) == "settings_undo"
    talk.say(UNDO_EN)
    assert talk.desk.values["color_scheme"] == "default"


def test_a_refused_change_is_not_tried_again_when_asked_to_try_again():
    talk = Talk()
    talk.desk.fail["set_night_light"] = ("denied", "denied_user")
    talk.say("Turn on night light")
    talk.desk.fail.clear()
    calls = len(talk.desk.calls)
    answer = talk.say("try again, turn it on")
    assert answer == sentence(W, "en", "denied_again")
    assert len(talk.desk.calls) == calls
    assert talk.desk.values["night_light"] is False


def test_asking_in_full_after_a_refusal_asks_the_program_again():
    talk = Talk()
    talk.desk.fail["set_do_not_disturb"] = ("denied", "denied_user")
    talk.say("Turn on Do Not Disturb")
    talk.desk.fail.clear()
    talk.say("Turn on Do Not Disturb")
    assert talk.desk.values["show_banners"] is False


def test_a_failed_change_does_not_leave_a_switch_for_a_follow_up():
    talk = Talk()
    talk.desk.fail["set_do_not_disturb"] = ("error", "failed")
    talk.say("Turn on Do Not Disturb")
    assert talk.recipe("now turn it off") is None


@pytest.mark.xfail(
    strict=True,
    reason="a settings error is explained with the mail/calendar sentence «The mail or calendar "
    "program reported an error.»",
)
@pytest.mark.parametrize(
    "text", ["Turn on dark theme", "Turn on Do Not Disturb", "Make the text larger"]
)
def test_a_settings_error_is_not_reported_as_a_mail_or_calendar_error(text):
    talk = Talk()
    for op in ("set_color_scheme", "set_do_not_disturb", "get"):
        talk.desk.fail[op] = ("error", "failed")
    answer = talk.say(text)
    assert answer.startswith(sentence(W, "en", "not_changed"))
    assert "mail or calendar" not in answer


# -- requests that are not requests -------------------------------------------------------

NEGATION_BUG = "a negated request is carried out as if it were asked"


@pytest.mark.parametrize(
    ("text", "already_on"),
    [
        pytest.param("don't turn on Do Not Disturb", False,
                     marks=pytest.mark.xfail(strict=True, reason=NEGATION_BUG)),
        pytest.param("don't turn off Do Not Disturb", True,
                     marks=pytest.mark.xfail(strict=True, reason=NEGATION_BUG)),
        pytest.param("do not turn on night light", False,
                     marks=pytest.mark.xfail(strict=True, reason=NEGATION_BUG)),
        pytest.param("no actives No molestar", False,
                     marks=pytest.mark.xfail(strict=True, reason=NEGATION_BUG)),
        pytest.param("Don't make the text larger", False,
                     marks=pytest.mark.xfail(strict=True, reason=NEGATION_BUG)),
        pytest.param("не збільшуй текст", False,
                     marks=pytest.mark.xfail(strict=True, reason=NEGATION_BUG)),
        ("don't turn on the dark theme", False),  # left to the model already
        ("не вмикай «не турбувати»", False),  # left to the model already
    ],
)  # fmt: skip
def test_a_negated_request_does_not_change_the_setting(text, already_on):
    talk = Talk(Desk(show_banners=not already_on))
    before = dict(talk.desk.values)
    talk.say(text)
    assert talk.desk.values == before


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(q, marks=pytest.mark.xfail(
            strict=True, reason="a question about the current state changes the setting"))
        for q in (
            "is Do Not Disturb on?",
            "is Do Not Disturb off?",
            "Is night light on?",
            "is the dark theme on?",
            "Is the text larger now?",
            "¿Está activado No molestar?",
            "Чи увімкнено «не турбувати»?",
        )
    ],
)  # fmt: skip
def test_a_question_about_the_state_does_not_change_the_setting(text):
    # Start from the opposite state, so that acting on the question would show.
    talk = Talk(Desk(show_banners="off?" not in text))
    before = dict(talk.desk.values)
    talk.say(text)
    assert talk.desk.values == before


def test_a_negated_theme_request_is_left_to_the_model():
    talk = Talk()
    talk.state.next_turn()
    assert talk.recipe("don't turn on the dark theme") is None


# -- hostile and ambiguous input ----------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "\n\t",
        "turn on and turn off Do Not Disturb",
        "Turn on Do Not Disturb and turn off night light",
        "make the text larger and smaller",
        "Turn on dark and light theme",
        "turn on the dark theme please, and put it back as it was",
        "Turn on Do Not Disturb at 10",
        "turn on night light at 22:30",
        "how do I turn on Do Not Disturb?",
        "why is night light on",
        "turn off Wi-Fi",
        "turn on Do No\u200bt Disturb",
    ],
)
def test_ambiguous_or_unrelated_input_changes_nothing(text):
    text = text.encode().decode("unicode_escape") if "\\" in text else text
    talk = Talk()
    before = dict(talk.desk.values)
    talk.state.next_turn()
    assert talk.recipe(text) is None, text
    assert talk.say(text) == ""
    assert talk.desk.values == before
    assert talk.desk.calls == []


def test_a_huge_message_is_left_to_the_model():
    talk = Talk()
    text = "Turn on Do Not Disturb " + "please " * 200
    talk.state.next_turn()
    assert talk.recipe(text) is None
    assert talk.desk.calls == []


@pytest.mark.parametrize(
    "text",
    [
        "\u202eturn on Do Not Disturb",
        "Turn on Do Not Disturb\u202c",
        "Turn on Do Not Disturb\x00",
        "TURN ON DO NOT DISTURB!!!",
        "  turn on do not disturb  ",
        "please turn on dnd",
    ],
)
def test_decoration_around_a_clear_request_does_not_crash_or_change_its_meaning(text):
    text = text.encode().decode("unicode_escape") if "\\" in text else text
    talk = Talk()
    talk.say(text)
    assert talk.desk.values["show_banners"] is False
    assert talk.desk.args_of("settings_set_do_not_disturb") == [{"enabled": True}]


@pytest.mark.parametrize("before", ["x", 5, []])
def test_hostile_undo_data_that_is_not_an_object_is_not_remembered(before):
    talk = Talk()
    talk.desk.before_answer = before
    talk.say("Turn on dark theme")
    assert talk.recipe(UNDO_EN) is None
    assert talk.desk.args_of("settings_restore") == []


def test_undo_data_with_an_unknown_key_is_passed_on_and_the_program_decides():
    talk = Talk()
    talk.state.remember("settings_undo", {"not_a_setting": 1})
    talk.state.next_turn()
    assert talk.recipe(UNDO_EN) == "settings_undo"
    talk.desk.fail["restore"] = ("error", "failed")
    answer = talk.say(UNDO_EN)
    assert answer.startswith(sentence(W, "en", "not_changed"))
    assert talk.desk.args_of("settings_restore") == [{"values": {"not_a_setting": 1}}]


def test_a_switch_is_not_started_when_its_function_is_not_offered():
    programs = {k: v for k, v in PROGS.items() if v != "settings_set_do_not_disturb"}
    talk = Talk(Desk(programs=programs))
    talk.state.next_turn()
    assert talk.recipe("Turn on Do Not Disturb") is None


def test_put_it_back_is_not_started_when_restore_is_not_offered():
    programs = {k: v for k, v in PROGS.items() if v != "settings_restore"}
    talk = Talk(Desk(programs=programs))
    talk.say("Turn on dark theme")
    assert talk.recipe(UNDO_EN) is None


def test_the_text_size_is_not_started_when_reading_is_not_offered():
    programs = {k: v for k, v in PROGS.items() if v != "settings_get"}
    talk = Talk(Desk(programs=programs))
    talk.state.next_turn()
    assert talk.recipe("Make the text larger") is None


def test_the_settings_tool_name_is_the_settings_program():
    assert SETTINGS_TOOL.endswith("settings")
    assert dataclasses.is_dataclass(State)
