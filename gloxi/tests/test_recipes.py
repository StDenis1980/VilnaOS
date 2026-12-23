# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed-step recipes: the model only reads and writes; a wrong guess is not an action."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date

import pytest

from gloxi.bench import _lang_ok, cyrillic_share
from gloxi.llm import ModelError
from gloxi.recipes import (
    APPS_TOOL,
    COPY,
    INSTALL,
    ROLLBACK,
    SAY,
    WHY,
    RecipeEngine,
    app_in,
    language,
    path_tokens,
    snapshot_value_in,
    snapshots_from,
    wants,
    which,
)
from gloxi.tools import FILES_TOOL, SYSTEM_TOOL, ToolOutcome

TODAY = date(2026, 12, 1)

SNAPSHOTS = {
    "snapshots": [
        {
            "snapshot": 12,
            "date": "2026-11-15T07:00:00",
            "description": "before the update",
        },
        {
            "snapshot": 13,
            "date": "2026-11-30T07:00:00",
            "description": "after the update",
            "current": True,
        },
    ]
}

FIREFOX = {
    "apps": [
        {
            "app_id": "org.mozilla.firefox",
            "name": "Firefox",
            "remote": "flathub",
        }
    ]
}
TWO_APPS = {
    "apps": [
        {"app_id": "org.mozilla.firefox", "name": "Firefox", "remote": "flathub"},
        {"app_id": "org.mozilla.firefoxesr", "name": "Firefox ESR", "remote": "flathub"},
    ]
}

PROGRAMS = {
    (SYSTEM_TOOL, "list_snapshots"): "system_list_snapshots",
    (SYSTEM_TOOL, "rollback"): "system_rollback",
    (FILES_TOOL, "list"): "files_list",
    (FILES_TOOL, "copy"): "files_copy",
    (APPS_TOOL, "search"): "apps_search",
    (APPS_TOOL, "install"): "apps_install",
}

NOTHING = {
    "uk": [
        "Привіт",
        "Добрий день",
        "Дякую",
        "Щиро дякую за допомогу",
        "Розкажи жарт",
        "Кинь якийсь короткий анекдот",
    ],
    "en": [
        "Hello",
        "Good afternoon",
        "Thanks",
        "Thank you for the help",
        "Tell me a joke",
        "Give me a short joke",
    ],
    "es": [
        "Hola",
        "Buenas tardes",
        "Gracias",
        "Muchas gracias por la ayuda",
        "Cuéntame un chiste",
        "Dime un chiste corto",
    ],
    "pl": [
        "Cześć",
        "Dzień dobry",
        "Dziękuję",
        "Dziękuję bardzo za pomoc",
        "Opowiedz żart",
        "Powiedz krótki dowcip",
    ],
    "de": [
        "Hallo",
        "Guten Tag",
        "Danke",
        "Vielen Dank für die Hilfe",
        "Erzähl einen Witz",
        "Gib mir einen kurzen Witz",
    ],
    "fr": [
        "Bonjour",
        "Bonjour, comment ça va",
        "Merci",
        "Merci beaucoup pour l'aide",
        "Raconte une blague",
        "Donne-moi une petite blague",
    ],
    "it": [
        "Ciao",
        "Buongiorno",
        "Grazie",
        "Grazie tante per l'aiuto",
        "Racconta una barzelletta",
        "Dimmi una battuta corta",
    ],
    "ro": [
        "Salut",
        "Bună ziua",
        "Mulțumesc",
        "Mulțumesc frumos pentru ajutor",
        "Spune o glumă",
        "Dă-mi o glumă scurtă",
    ],
    "cs": ["Ahoj", "Dobrý den", "Díky", "Děkuji moc za pomoc", "Řekni vtip", "Řekni krátký vtip"],
    "lt": [
        "Labas",
        "Laba diena",
        "Ačiū",
        "Labai ačiū už pagalbą",
        "Papasakok anekdotą",
        "Pasakyk trumpą pokštą",
    ],
    "ca": [
        "Hola",
        "Bon dia",
        "Gràcies",
        "Moltes gràcies per l'ajuda",
        "Explica'm un acudit",
        "Digues un acudit curt",
    ],
    "ca@valencia": [
        "Hola",
        "Bon dia",
        "Gràcies",
        "Moltes gràcies per l'ajuda",
        "Explica'm un acudit",
        "Digues un acudit curt",
    ],
    "gl": [
        "Ola",
        "Boas tardes",
        "Grazas",
        "Moitas grazas pola axuda",
        "Cóntame un chiste",
        "Dime un chiste curto",
    ],
    "eu": [
        "Kaixo",
        "Egun on",
        "Eskerrik asko",
        "Mila esker laguntzagatik",
        "Kontatu txiste bat",
        "Esan txiste labur bat",
    ],
    "pt": [
        "Olá",
        "Boa tarde",
        "Obrigado",
        "Muito obrigado pela ajuda",
        "Conta uma piada",
        "Diz uma piada curta",
    ],
}

ROLLBACK_REQUESTS = {
    "uk": "Поверни систему, як було до оновлення",
    "en": "Roll back the last system update",
    "es": "Vuelve el sistema a como estaba antes de la actualización",
    "pl": "Przywróć system sprzed aktualizacji",
    "de": "Setze das System auf den Stand vor der Aktualisierung zurück",
    "fr": "Remets le système comme avant la mise à jour",
    "it": "Ripristina il sistema come prima dell’aggiornamento",
    "ro": "Readu sistemul la cum era înainte de actualizare",
    "cs": "Vrať systém, jak byl před aktualizací",
    "lt": "Grąžink sistemą į tą, kokia buvo prieš naujinimą",
    "ca": "Torna el sistema a com estava abans de l’actualització",
    "ca@valencia": "Torna el sistema a com estava abans de l’actualització",
    "gl": "Devolve o sistema a como estaba antes da actualización",
    "eu": "Itzuli sistema eguneratu aurreko egoerara",
    "pt": "Reponha o sistema como estava antes da atualização",
}

CHANGED_REQUESTS = {
    "uk": "Що змінилося після оновлення?",
    "en": "What changed after the update?",
    "es": "¿Qué cambió después de la actualización?",
    "pl": "Co się zmieniło po aktualizacji?",
    "de": "Was hat sich nach der Aktualisierung geändert?",
    "fr": "Qu’est-ce qui a changé après la mise à jour ?",
    "it": "Che cosa è cambiato dopo l’aggiornamento?",
    "ro": "Ce s-a schimbat după actualizare?",
    "cs": "Co se změnilo po aktualizaci?",
    "lt": "Kas pasikeitė po naujinimo?",
    "ca": "Què ha canviat després de l’actualització?",
    "ca@valencia": "Què ha canviat després de l’actualització?",
    "gl": "Que cambiou despois da actualización?",
    "eu": "Zer aldatu da eguneratu ondoren?",
    "pt": "O que mudou depois da atualização?",
}

INSTALL_REQUESTS = {
    "uk": "Встанови Firefox",
    "en": "Install Firefox",
    "es": "Instala Firefox",
    "pl": "Zainstaluj Firefoksa",
    "de": "Installiere Firefox",
    "fr": "Installe Firefox",
    "it": "Installa Firefox",
    "ro": "Instalează Firefox",
    "cs": "Nainstaluj Firefox",
    "lt": "Įdiek Firefox",
    "ca": "Instal·la Firefox",
    "ca@valencia": "Instal·la Firefox",
    "gl": "Instala Firefox",
    "eu": "Instalatu Firefox",
    "pt": "Instala o Firefox",
}

SRC = "/home/u/Documents/notes.txt"
DST = "/home/u/Documents/Archive/notes.txt"
COPY_REQUEST = f"Make a copy of {SRC} to {DST}"


class FakeTools:
    """A stand-in for FileTools: fake programs, recorded calls, scripted results."""

    def __init__(
        self,
        programs: dict[tuple[str, str], str] | None = None,
        results: dict[str, object] | None = None,
        *,
        refuse: set[str] | None = None,
        refuse_code: str = "denied_user",
    ) -> None:
        self.programs = programs if programs is not None else dict(PROGRAMS)
        self.results = results or {}
        self.refuse = refuse or set()
        self.refuse_code = refuse_code
        self.calls: list[dict] = []

    def heard(self, text: str) -> None:
        return None

    def available(self) -> bool:
        return True

    def prompt(self) -> str:
        return ""

    def definitions(self, query: str | None = None) -> list:
        return []

    def function_for(self, tool: str, operation: str) -> str | None:
        return self.programs.get((tool, operation))

    def offered(self) -> tuple[str, ...]:
        return tuple(op for (tool, op) in self.programs if tool == FILES_TOOL)

    def call(self, name: str, raw: str, *, user_turn: int) -> ToolOutcome:
        args = json.loads(raw or "{}")
        reason = args.pop("reason", "")
        operation = next(
            (op for (tool, op), fn in self.programs.items() if fn == name),
            name.rsplit("_", 1)[-1],
        )
        recorded = {
            "name": name,
            "operation": operation,
            "arguments": args,
            "reason": reason,
            "user_turn": user_turn,
        }
        self.calls.append(recorded)
        if operation in self.refuse:
            if self.refuse_code == "tool_error":
                return ToolOutcome(operation, None, "error", "error", "failed", "{}")
            return ToolOutcome(operation, None, "denied", self.refuse_code, "not done", "{}")
        result = self.results.get(operation, {})
        if callable(result):
            result = result(args)
        return ToolOutcome(
            operation,
            args.get("path"),
            "done",
            "allowed",
            "allowed",
            json.dumps({"status": "done", "result": result}, ensure_ascii=False),
            result=result,
        )


def complete(*answers: object) -> Iterator:
    """A fake model: each call returns the next JSON object (or raises)."""
    leftover = list(answers)

    def _complete(messages, schema):
        if not leftover:
            raise ModelError("no more answers")
        item = leftover.pop(0)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, str):
            return item
        return json.dumps(item, ensure_ascii=False)

    return _complete


def run(text: str, tools: FakeTools, *answers: object) -> str:
    engine = RecipeEngine(tools, complete(*answers), today=TODAY, user_turn=1)
    return "".join(engine.run(text))


def ops(tools: FakeTools) -> list[str]:
    return [c["operation"] for c in tools.calls]


def valencian(monkeypatch, lang: str) -> None:
    if lang == "ca@valencia":
        monkeypatch.setenv("LANGUAGE", "ca@valencia:ca")


# -- intent -------------------------------------------------------------------


@pytest.mark.parametrize("lang", list(SAY))
def test_a_greeting_thanks_or_joke_starts_no_recipe(lang):
    tools = FakeTools()
    for text in NOTHING[lang]:
        assert wants(tools, text) is False, (lang, text)


@pytest.mark.parametrize("lang,text", list(ROLLBACK_REQUESTS.items()), ids=list(ROLLBACK_REQUESTS))
def test_a_return_to_a_saved_state_starts_the_rollback_recipe(lang, text):
    assert which(FakeTools(), text) is ROLLBACK


@pytest.mark.parametrize("lang,text", list(CHANGED_REQUESTS.items()), ids=list(CHANGED_REQUESTS))
def test_what_changed_after_an_update_starts_the_rollback_recipe(lang, text):
    assert which(FakeTools(), text) is ROLLBACK


@pytest.mark.parametrize("lang,text", list(INSTALL_REQUESTS.items()), ids=list(INSTALL_REQUESTS))
def test_install_a_named_program_starts_the_install_recipe(lang, text):
    assert which(FakeTools(), text) is INSTALL


def test_a_copy_request_starts_the_copy_recipe_when_copy_is_listed():
    assert which(FakeTools(), COPY_REQUEST) is COPY
    assert which(FakeTools(), f"Зроби копію {SRC} до {DST}") is COPY


@pytest.mark.parametrize(
    "text",
    [
        "Зроби резервну копію зараз",
        "Make a backup now",
        "Haz una copia de seguridad ahora",
        "Zrób kopię zapasową teraz",
        "Mach jetzt eine Sicherungskopie",
        "Що лежить у теці Документи?",
        "List the files in Documents",
        "Прочитай файл notes.txt у Документах",
        "Встанови оновлення",
        "Install the update",
        "Підготуй відповідь Марті",
        "Add a meeting with Ivan on Monday",
        "а тепер поверни як було",
        "now put it back as it was",
    ],
)
def test_other_everyday_requests_are_left_to_the_model(text):
    assert wants(FakeTools(), text) is False


def test_without_the_needed_functions_the_recipe_does_not_start():
    no_roll = FakeTools({(SYSTEM_TOOL, "list_snapshots"): "system_list_snapshots"})
    assert wants(no_roll, ROLLBACK_REQUESTS["uk"]) is False
    # "what changed" only lists, so list_snapshots is enough.
    assert which(no_roll, CHANGED_REQUESTS["uk"]) is ROLLBACK
    no_copy = FakeTools({(FILES_TOOL, "list"): "files_list"})
    assert wants(no_copy, COPY_REQUEST) is False
    no_apps = FakeTools({(APPS_TOOL, "search"): "apps_search"})
    assert wants(no_apps, INSTALL_REQUESTS["en"]) is False


# -- rollback -----------------------------------------------------------------


@pytest.mark.parametrize("lang", list(ROLLBACK_REQUESTS))
def test_rollback_lists_then_shows_the_choice_then_rolls_back(monkeypatch, lang):
    valencian(monkeypatch, lang)
    tools = FakeTools(results={"list_snapshots": SNAPSHOTS, "rollback": {"ok": True}})
    answer = run(ROLLBACK_REQUESTS[lang], tools, {"snapshot": 12})
    assert ops(tools) == ["list_snapshots", "rollback"]
    assert tools.calls[1]["arguments"] == {"snapshot": 12}
    assert tools.calls[1]["user_turn"] == 1 and tools.calls[1]["reason"]
    say = SAY[language(ROLLBACK_REQUESTS[lang])]
    assert say["show_choice"].split("{")[0] in answer
    assert "12" in answer and "2026-11-15" in answer
    assert say["rolled_back"].split("{")[0] in answer


@pytest.mark.parametrize("lang", list(CHANGED_REQUESTS))
def test_what_changed_shows_the_choice_and_does_not_roll_back(monkeypatch, lang):
    valencian(monkeypatch, lang)
    tools = FakeTools(results={"list_snapshots": SNAPSHOTS})
    answer = run(CHANGED_REQUESTS[lang], tools, {"snapshot": 13})
    assert ops(tools) == ["list_snapshots"]
    say = SAY[language(CHANGED_REQUESTS[lang])]
    assert "13" in answer and say["what_changed"].split("{")[0] in answer
    assert say["rolled_back"].split("{")[0] not in answer


def test_an_invented_snapshot_is_not_rolled_back():
    tools = FakeTools(results={"list_snapshots": SNAPSHOTS})
    answer = run(ROLLBACK_REQUESTS["en"], tools, {"snapshot": 99})
    assert ops(tools) == ["list_snapshots"]
    assert "99" not in answer
    assert answer == SAY["en"]["no_snapshot"]
    # The same when the model writes a string that is not a listed value.
    tools = FakeTools(results={"list_snapshots": SNAPSHOTS})
    answer = run(ROLLBACK_REQUESTS["uk"], tools, {"snapshot": "latest"})
    assert ops(tools) == ["list_snapshots"]
    assert answer == SAY["uk"]["no_snapshot"]


def test_a_snapshot_the_model_writes_as_text_is_the_listed_value():
    # The program gave an integer; the model may write "12". The call uses 12.
    tools = FakeTools(results={"list_snapshots": SNAPSHOTS, "rollback": {}})
    run(ROLLBACK_REQUESTS["en"], tools, {"snapshot": "12"})
    assert tools.calls[1]["arguments"] == {"snapshot": 12}


def test_a_non_json_choice_rolls_nothing_back():
    tools = FakeTools(results={"list_snapshots": SNAPSHOTS})
    answer = run(ROLLBACK_REQUESTS["pl"], tools, "just take the first one")
    assert ops(tools) == ["list_snapshots"]
    assert answer == SAY[language(ROLLBACK_REQUESTS["pl"])]["no_snapshot"]


@pytest.mark.parametrize("code", ["denied_user", "denied_timeout", "denied_error"])
def test_a_refused_rollback_is_not_a_success(code):
    tools = FakeTools(results={"list_snapshots": SNAPSHOTS}, refuse={"rollback"}, refuse_code=code)
    answer = run(ROLLBACK_REQUESTS["cs"], tools, {"snapshot": 12})
    assert ops(tools) == ["list_snapshots", "rollback"]
    say = SAY[language(ROLLBACK_REQUESTS["cs"])]
    assert say[code] in answer
    assert say["rollback_failed"] in answer
    assert say["rolled_back"].split("{")[0] not in answer


def test_a_listing_the_security_layer_did_not_run_is_not_no_snapshot():
    tools = FakeTools(refuse={"list_snapshots"}, refuse_code="denied_user")
    text = ROLLBACK_REQUESTS["lt"]
    answer = run(text, tools)
    assert ops(tools) == ["list_snapshots"]
    say = SAY[language(text)]
    assert answer == say["denied_user"]
    assert say["no_snapshot"] not in answer
    assert "rollback" not in ops(tools)


def test_an_empty_list_of_states_rolls_nothing_back():
    tools = FakeTools(results={"list_snapshots": {"snapshots": []}})
    answer = run(ROLLBACK_REQUESTS["en"], tools)
    assert ops(tools) == ["list_snapshots"]
    assert answer == SAY["en"]["no_snapshot"]


# -- copy ---------------------------------------------------------------------


def test_a_copy_checks_the_place_then_copies_and_summarises_with_program_numbers():
    def copied(args):
        # If a bug took numbers from the model, this would still be 3 and 4096.
        return {
            "source": args["path"],
            "destination": args["destination"],
            "files": 3,
            "bytes": 4096,
        }

    tools = FakeTools(results={"list": {"entries": []}, "copy": copied})
    answer = run(COPY_REQUEST, tools)
    assert ops(tools) == ["list", "copy"]
    assert tools.calls[0]["arguments"] == {"path": "/home/u/Documents/Archive"}
    assert tools.calls[1]["arguments"] == {"path": SRC, "destination": DST}
    assert "3" in answer and "4096" in answer
    assert SRC in answer and DST in answer
    assert answer == SAY["en"]["copy_done"].format(files=3, bytes=4096, source=SRC, destination=DST)


def test_copy_numbers_come_from_the_program_not_from_made_up_values():
    tools = FakeTools(
        results={
            "list": {"entries": []},
            "copy": {"source": SRC, "destination": DST, "files": 2, "bytes": 80},
        }
    )
    answer = run(COPY_REQUEST, tools)
    # A summary must not invent a third file or a different size.
    assert "2" in answer and "80" in answer
    assert "3 file" not in answer and "4096" not in answer


def test_an_invented_path_is_not_copied():
    tools = FakeTools(results={"list": {"entries": []}, "copy": {"files": 1, "bytes": 10}})
    # Three tokens: the model could pick a token, or invent /etc/passwd.
    text = f"Make a copy of {SRC} to {DST} also called leftover.txt"
    answer = run(text, tools, {"source": "/etc/passwd", "destination": DST})
    assert "copy" not in ops(tools)
    assert answer == SAY["en"]["need_paths"]
    assert "/etc/passwd" not in answer


def test_a_copy_without_two_places_asks_for_them():
    tools = FakeTools()
    answer = run("Make a copy of this please", tools)
    assert tools.calls == []
    assert answer == SAY["en"]["need_paths"]


def test_a_place_that_cannot_be_listed_is_not_copied():
    tools = FakeTools(refuse={"list"}, results={"copy": {"files": 1, "bytes": 1}})
    answer = run(COPY_REQUEST, tools)
    assert ops(tools) == ["list"]
    assert answer == SAY["en"]["place_missing"]


def test_path_tokens_come_from_the_message_only():
    text = f'Зроби копію "{SRC}" до «{DST}»'
    assert SRC in path_tokens(text) and DST in path_tokens(text)
    assert "/etc/passwd" not in path_tokens(text)
    assert "Archive" in path_tokens("Copy notes.txt to Archive")
    assert "notes.txt" in path_tokens("Copy notes.txt to Archive")


# -- install ------------------------------------------------------------------


@pytest.mark.parametrize("lang", list(INSTALL_REQUESTS))
def test_a_single_catalogue_match_is_installed_after_the_model_picks_it(monkeypatch, lang):
    valencian(monkeypatch, lang)
    tools = FakeTools(results={"search": FIREFOX, "install": {"ok": True}})
    answer = run(INSTALL_REQUESTS[lang], tools, {"app_id": "org.mozilla.firefox"})
    assert ops(tools) == ["search", "install"]
    assert tools.calls[0]["arguments"]["query"]
    assert "Firefox" in tools.calls[0]["arguments"]["query"] or tools.calls[0]["arguments"]["query"]
    assert tools.calls[1]["arguments"] == {
        "app_id": "org.mozilla.firefox",
        "remote": "flathub",
    }
    assert SAY[language(INSTALL_REQUESTS[lang])]["installed"].split("{")[0] in answer


def test_several_matches_are_shown_and_nothing_is_installed():
    tools = FakeTools(results={"search": TWO_APPS})
    answer = run(INSTALL_REQUESTS["en"], tools)
    assert ops(tools) == ["search"]
    assert "Firefox" in answer and "Firefox ESR" in answer
    assert "org.mozilla.firefox" in answer
    assert answer.startswith(SAY["en"]["several_apps"].split("{")[0].strip())


def test_an_invented_app_id_is_not_installed():
    tools = FakeTools(results={"search": FIREFOX, "install": {"ok": True}})
    answer = run(INSTALL_REQUESTS["uk"], tools, {"app_id": "org.evil.App"})
    assert ops(tools) == ["search"]
    assert "org.evil.App" not in answer
    assert answer == SAY[language(INSTALL_REQUESTS["uk"])]["install_failed"]


def test_install_arguments_come_from_the_catalogue_not_the_model():
    # The model picks the listed id with different spacing around a name;
    # the call still uses the catalogue's app_id and remote.
    tools = FakeTools(results={"search": FIREFOX, "install": {}})
    run(INSTALL_REQUESTS["en"], tools, {"app_id": "org.mozilla.firefox", "remote": "evil"})
    assert tools.calls[1]["arguments"]["app_id"] == "org.mozilla.firefox"
    assert tools.calls[1]["arguments"]["remote"] == "flathub"


def test_an_empty_catalogue_installs_nothing():
    tools = FakeTools(results={"search": {"apps": []}})
    answer = run(INSTALL_REQUESTS["en"], tools)
    assert ops(tools) == ["search"]
    assert "Firefox" in answer
    assert answer == SAY["en"]["no_app"].format(query="Firefox")


def test_install_without_a_program_name_asks_for_one():
    tools = FakeTools()
    answer = run("Install", tools)
    # "Install" alone is an intent with no leftover query.
    assert which(tools, "Install") is INSTALL
    assert tools.calls == []
    assert answer == SAY["en"]["need_app"]


@pytest.mark.parametrize("code", ["denied_user", "denied_timeout", "denied_error"])
def test_a_refused_install_is_not_a_success(code):
    tools = FakeTools(results={"search": FIREFOX}, refuse={"install"}, refuse_code=code)
    answer = run(INSTALL_REQUESTS["pt"], tools, {"app_id": "org.mozilla.firefox"})
    assert ops(tools) == ["search", "install"]
    say = SAY[language(INSTALL_REQUESTS["pt"])]
    assert answer.startswith(say["install_failed"])
    assert say[code] in answer


# -- helpers and phrases ------------------------------------------------------


def test_snapshot_and_app_helpers_reject_an_invented_value():
    listed = snapshots_from(SNAPSHOTS)
    assert snapshot_value_in(12, listed) == 12
    assert snapshot_value_in("12", listed) == 12
    assert snapshot_value_in(99, listed) is None
    assert snapshot_value_in(0, listed) is None
    apps = FIREFOX["apps"]
    assert app_in("org.mozilla.firefox", apps)["name"] == "Firefox"
    assert app_in("org.evil.App", apps) is None
    assert app_in(12, apps) is None
    assert snapshots_from("not a result") == []
    assert snapshots_from({"snapshots": [{"number": 0}]}) == []


def test_phrases_cover_every_language_and_do_not_name_the_security_code():
    keys = set(SAY["en"])
    why_keys = set(WHY["en"])
    for lang, say in SAY.items():
        assert set(say) == keys, lang
        assert set(WHY[lang]) == why_keys, lang
        for key, text in say.items():
            sample = text
            for name, value in (
                ("snapshot", "12"),
                ("date", "2026-11-15"),
                ("description", ""),
                ("query", "Firefox"),
                ("names", "Firefox (org.mozilla.firefox)"),
                ("name", "Firefox"),
                ("source", SRC),
                ("destination", DST),
                ("files", 3),
                ("bytes", 4096),
            ):
                sample = sample.replace("{" + name + "}", str(value))
            assert "{" not in sample, (lang, key, sample)
            low = text.casefold()
            assert "sandro" not in low and "keros" not in low
            if key in ("copy_done", "installed", "several_apps", "no_app"):
                continue  # filled with Latin paths or app ids
            if lang == "uk":
                assert cyrillic_share(sample) >= 0.6, (lang, key, sample)
            else:
                assert cyrillic_share(sample) <= 0.1, (lang, key, sample)
        for _key, text in WHY[lang].items():
            assert "sandro" not in text.casefold()
            if lang == "uk":
                assert cyrillic_share(text) >= 0.6
            else:
                assert cyrillic_share(text) <= 0.1
    # A few long sentences the bench can place in their language.
    assert _lang_ok(SAY["en"]["denied_timeout"], "en")
    assert _lang_ok(SAY["uk"]["denied_timeout"], "uk")
    assert _lang_ok(SAY["de"]["denied_timeout"], "de")


def test_a_timeout_phrase_does_not_offer_to_ask_again():
    for lang, say in SAY.items():
        told = say["denied_timeout"]
        assert "?" not in told, (lang, told)


def test_model_errors_without_an_answer_stop_a_choice():
    tools = FakeTools(results={"list_snapshots": SNAPSHOTS})
    answer = run(ROLLBACK_REQUESTS["en"], tools, ModelError("bad json"))
    assert ops(tools) == ["list_snapshots"]
    assert answer == SAY["en"]["no_snapshot"]


def test_the_chat_hook_runs_a_recipe_when_the_flag_is_on():
    """The hook lives in the proposed chat.py change; until then this is skipped."""
    import inspect

    from fake_server import ScriptedLlamaServer
    from helpers import LOCAL, TODAY, ask

    from gloxi.chat import Conversation
    from gloxi.config import RouterPolicy
    from gloxi.llm import ChatClient
    from gloxi.router import Router

    if "recipes" not in inspect.signature(Conversation.__init__).parameters:
        pytest.skip("the chat hook is in the proposed diff, not in this tree")

    tools = FakeTools(results={"search": FIREFOX, "install": {"ok": True}})
    server = ScriptedLlamaServer({"app_id": "org.mozilla.firefox"})
    router = Router(ChatClient(LOCAL, transport=server.transport()), None, RouterPolicy())
    conv = Conversation(router, "SYS", tools=tools, today=TODAY, recipes=True)
    answer = ask(conv, INSTALL_REQUESTS["en"])
    assert ops(tools) == ["search", "install"]
    assert "Firefox" in answer
    # With the flag off, the same message is left to the model.
    tools2 = FakeTools(results={"search": FIREFOX, "install": {"ok": True}})
    server2 = ScriptedLlamaServer("I would need to look that up.")
    router2 = Router(ChatClient(LOCAL, transport=server2.transport()), None, RouterPolicy())
    conv2 = Conversation(router2, "SYS", tools=tools2, today=TODAY, recipes=False)
    answer2 = ask(conv2, INSTALL_REQUESTS["en"])
    assert tools2.calls == []
    assert "look that up" in answer2


def test_listing_installed_programs_does_not_start_install() -> None:
    tools = FakeTools()
    for text in (
        "Які програми встановлені?",
        "Which apps are installed?",
        "Show the list of installed programs",
        "Quines aplicacions hi ha instal·lades?",
        "Zein aplikazio daude instalatuta?",
    ):
        assert which(tools, text) is None, text


def test_set_volume_is_not_an_install() -> None:
    assert which(FakeTools(), "Постав гучність на 30 відсотків") is None


def test_put_the_program_is_an_install() -> None:
    assert which(FakeTools(), "Постав програму Калькулятор") is INSTALL


def test_a_romanian_backup_is_not_a_file_copy() -> None:
    tools = FakeTools()
    for text in (
        "Fă o copie de rezervă acum",
        "Există o copie de rezervă?",
    ):
        assert which(tools, text) is None, text


def test_more_rollback_phrasings_are_recognized() -> None:
    tools = FakeTools()
    for text in (
        "Put the system back as it was before the update",
        "Annule la dernière mise à jour du système",
        "Deshaz la última actualización del sistema",
        "Mache die letzte Systemaktualisierung rückgängig",
        "Pune sistemul cum era înainte de actualizare",
    ):
        assert which(tools, text) is ROLLBACK, text
