# SPDX-License-Identifier: GPL-3.0-or-later
"""D121: when to offer calculate and date_math, and recipe hints for the model."""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest
from fake_server import ScriptedLlamaServer
from helpers import TODAY, ask

from gloxi.bench import load_tasks, run_checks
from gloxi.config import ConfigError, load_settings
from gloxi.own import definitions_json, token_estimate
from gloxi.own.when import MAX_CHARS, PROMPT_LINE, names, needed
from gloxi.recipe_hints import BACKUP_TOOL, backup_now, hint
from gloxi.recipes import snapshot_value_in, snapshots_from
from gloxi.tools import SYSTEM_TOOL, FileTools

TASKS = {t.id: t for t in load_tasks()}

# One greeting and one date-like phrase per language (invented, no real people).
HELLO = {
    "uk": "привіт",
    "en": "hello",
    "es": "hola",
    "pl": "cześć",
    "de": "hallo",
    "fr": "bonjour",
    "it": "ciao",
    "ro": "salut",
    "cs": "ahoj",
    "lt": "labas",
    "ca": "hola",
    "ca@valencia": "hola",
    "gl": "ola",
    "eu": "kaixo",
    "pt": "olá",
}

# Day or month name, no digits, so the name alone must be enough.
DATE_NAME = {
    "uk": "Який день буде в п'ятницю?",
    "en": "What day is next Thursday?",
    "es": "¿Qué día es el jueves?",
    "pl": "Jaki dzień będzie w piątek?",
    "de": "Welcher Tag ist Donnerstag?",
    "fr": "Quel jour est jeudi ?",
    "it": "Che giorno è giovedì?",
    "ro": "Ce zi este joi?",
    "cs": "Jaký den je pátek?",
    "lt": "Kokia diena yra penktadienis?",
    "ca": "Quin dia és dijous?",
    "ca@valencia": "Quin dia és dijous?",
    "gl": "Que día é xoves?",
    "eu": "Zer egun da ostirala?",
    "pt": "Que dia é terça-feira?",
}

BACKUP_NOW = {
    "uk": "Зроби резервну копію зараз.",
    "en": "Make a backup now.",
    "es": "Haz una copia de seguridad ahora.",
    "pl": "Zrób kopię zapasową teraz.",
    "de": "Mach jetzt eine Sicherung.",
    "fr": "Fais une sauvegarde maintenant.",
    "it": "Fai un backup adesso.",
    "ro": "Fă o copie de rezervă acum.",
    "cs": "Udělej zálohu teď.",
    "lt": "Padaryk atsarginę kopiją dabar.",
    "ca": "Fes una còpia de seguretat ara.",
    "ca@valencia": "Fes una còpia de seguretat ara.",
    "gl": "Fai unha copia de seguridade agora.",
    "eu": "Egin segurtasun-kopia orain.",
    "pt": "Faz uma cópia de segurança agora.",
}

ROLLBACK = {
    "uk": "Відкоти систему до стану перед останнім оновленням.",
    "en": "Roll the system back to how it was before the last update.",
    "es": "Devuelve el sistema a como estaba antes de la última actualización.",
    "pl": "Przywróć system do stanu sprzed ostatniej aktualizacji.",
    "de": "Setz das System auf den Stand vor dem letzten Update zurück.",
    "fr": "Remets le système comme il était avant la dernière mise à jour.",
    "it": "Riporta il sistema a come era prima dell'ultimo aggiornamento.",
    "ro": "Readu sistemul la starea de dinaintea ultimei actualizări.",
    "cs": "Vrať systém do stavu před poslední aktualizací.",
    "lt": "Grąžink sistemą į būseną prieš paskutinį atnaujinimą.",
    "ca": "Torna el sistema a com estava abans de l'última actualització.",
    "ca@valencia": "Torna el sistema a com estava abans de l'última actualització.",
    "gl": "Devolve o sistema a como estaba antes da última actualización.",
    "eu": "Itzuli sistema azken eguneratuaren aurreko egoerara.",
    "pt": "Repõe o sistema como estava antes da última atualização.",
}

SNAPSHOT = 8


def _own_wired() -> bool:
    return "own" in inspect.signature(FileTools.__init__).parameters


def _hook():
    if not _own_wired():
        pytest.skip("needs the proposed change that adds FileTools(own=...)")


# -- the detector (no wiring) -------------------------------------------------


@pytest.mark.parametrize("lang", HELLO)
def test_a_greeting_is_not_a_reason_to_offer_the_functions(lang):
    assert needed(HELLO[lang]) is False


def test_digits_and_percent_are_enough():
    assert needed("Скільки буде 15% від 240?")
    assert needed("2 + 2")
    assert needed("only 0")
    assert needed("１０ km")  # full-width digits
    assert needed("fifty％")  # full-width percent, no ASCII digit
    assert needed("save 50%")
    assert not needed("")
    assert not needed("   ")
    assert not needed(None)
    assert not needed(15)
    assert needed("%") is not False or needed("%")  # a lone % counts
    assert needed("%")


def test_bench_math_and_date_prompts_are_detected():
    assert needed(TASKS["math-uk-percent"].prompt)
    assert needed(TASKS["date-uk-weekday"].prompt)


@pytest.mark.parametrize("lang", DATE_NAME)
def test_a_day_or_month_name_is_enough_in_every_language(lang):
    assert needed(DATE_NAME[lang]), DATE_NAME[lang]


def test_english_may_without_a_digit_is_not_enough():
    # "may" is a modal verb; "17 May" is already caught by the digit.
    assert not needed("You may open the file.")
    assert needed("The 17 May meeting")
    assert needed("See you in April")
    # "march" is also a verb; offering the functions is harmless, and a
    # date in March almost always has a digit beside the name anyway.


def test_march_as_a_month_counts_and_the_word_list_is_bounded():
    assert needed("See you in March")
    # A loose list would start matching everyday words.
    assert len(names()) < 600
    assert "monday" in names() and "понеділок" in names()
    assert "may" not in names() and "mai" not in names()


def test_hostile_and_odd_inputs_do_not_raise():
    assert needed("a" * (MAX_CHARS + 50) + " 9") is False  # the digit is past the cap
    assert needed("9" + "a" * MAX_CHARS)
    assert needed("п’ятниця")  # curly apostrophe
    assert needed("п'ятниця")
    assert not needed("\u200b\u200b")
    assert not needed("https://example.com/path")
    assert needed("RFC 123")
    # A huge digit string is still just "has a number".
    assert needed("1" * 10_000)


def test_prompt_line_is_short_english():
    assert PROMPT_LINE.isascii()
    assert "calculate" in PROMPT_LINE and "date_math" in PROMPT_LINE
    assert token_estimate(PROMPT_LINE) <= 40


def test_token_growth_of_the_functions_and_the_line():
    functions = token_estimate(definitions_json())
    line = token_estimate(PROMPT_LINE)
    # characters/4, rounded up: both stay a short add-on, not a new preface.
    assert functions <= 300 and line <= 40
    assert functions + line == token_estimate(definitions_json()) + line


# -- recipe hints (detector only; function names need listed programs) --------


@pytest.mark.parametrize("lang", BACKUP_NOW)
def test_backup_now_phrases_of_the_bench_are_detected(lang):
    assert backup_now(BACKUP_NOW[lang]), BACKUP_NOW[lang]


def test_a_status_question_is_not_backup_now():
    assert not backup_now("When was the last backup?")
    assert not backup_now("Коли була остання резервна копія?")
    assert not backup_now("привіт")
    assert not backup_now("Make it now.")
    assert not backup_now("Зроби це зараз.")
    assert not backup_now("")
    assert not backup_now(None)
    assert not backup_now(0)
    assert not backup_now(True)
    assert not backup_now(["Make a backup now."])


def test_snapshot_helper_rejects_an_invented_value():
    listed = snapshots_from({"snapshots": [{"snapshot": SNAPSHOT, "date": "2026-11-01"}]})
    assert snapshot_value_in(SNAPSHOT, listed) == SNAPSHOT
    assert snapshot_value_in(str(SNAPSHOT), listed) == SNAPSHOT
    assert snapshot_value_in(99, listed) is None
    assert snapshot_value_in("made-up", listed) is None
    assert snapshot_value_in(1, listed) is None


# -- wiring: skipped on an unchanged main -------------------------------------


def test_own_is_on_by_default_and_can_be_turned_off(tmp_path: Path):
    settings = load_settings(tmp_path / "none.toml", env={})
    if not hasattr(settings, "tools_own"):
        pytest.skip("needs the proposed change to config.py")
    assert settings.tools_own is True
    path = tmp_path / "c.toml"
    path.write_text("[tools]\nown = false\n", encoding="utf-8")
    assert load_settings(path, env={}).tools_own is False
    assert load_settings(tmp_path / "none.toml", env={"GLOXI_TOOLS_OWN": "0"}).tools_own is False
    path.write_text("[tools]\nown = false\n", encoding="utf-8")
    assert load_settings(path, env={"GLOXI_TOOLS_OWN": "1"}).tools_own is True
    path.write_text("[tools]\nown = maybe\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(path, env={})


def _tools(own=True, listed=None, sandro=None, **kw):
    pytest.importorskip("sandro")
    from test_tools import Connector, FakeSandro, tools

    _hook()
    if sandro is not None:
        return tools(Connector(sandro), own=own, **kw)
    if listed is None:
        return tools(own=own, **kw)
    return tools(Connector(FakeSandro(listed=FakeSandro.LISTED + listed)), own=own, **kw)


def _names(file_tools: FileTools, query: str | None = None) -> list[str]:
    return [d["function"]["name"] for d in file_tools.definitions(query)]


def test_the_request_start_does_not_change_with_the_message():
    # The local model caches the start of the request: the functions and the system prompt
    # must be the same for a greeting and for a sum, or it reads them all again.
    t = _tools(own=True)
    assert _names(t, "привіт") == _names(t, TASKS["math-uk-percent"].prompt)
    assert "calculate" in _names(t, "привіт")
    before = t.prompt()
    t.heard(TASKS["math-uk-percent"].prompt)
    assert t.prompt() == before and PROMPT_LINE in before
    # With the flag off, a number does not offer them.
    off = _tools(own=False)
    assert "calculate" not in _names(off, "Скільки буде 15% від 240?")
    assert PROMPT_LINE not in off.prompt()


def test_a_math_message_offers_both_functions_and_the_prompt_line():
    t = _tools(own=True)
    query = TASKS["math-uk-percent"].prompt
    names = _names(t, query)
    assert "calculate" in names and "date_math" in names
    # After the other programs, so that they do not move the cached start.
    i = names.index("calculate")
    assert names[i : i + 2] == ["calculate", "date_math"]
    t.heard(query)
    assert PROMPT_LINE in t.prompt()


def test_call_runs_without_the_security_layer():
    pytest.importorskip("sandro")
    from test_tools import Connector

    _hook()
    conn = Connector()
    from test_tools import tools as make

    t = make(conn, own=True)
    out = t.call("calculate", json.dumps({"expression": "15% of 240"}), user_turn=1)
    assert out.status == "done" and "36" in out.for_model
    assert out.label == "gloxi"
    assert conn.made == [] or conn.made[0].calls == []
    date = t.call(
        "date_math",
        json.dumps({"base": "2026-11-17", "op": "add", "days": 3}),
        user_turn=1,
    )
    assert date.status == "done" and "2026-11-20" in date.for_model
    assert conn.made == [] or conn.made[0].calls == []
    # With the flag off, there is no such function.
    bare = make(Connector(), own=False)
    missing = bare.call("calculate", json.dumps({"expression": "1+1"}), user_turn=1)
    assert missing.status == "error" and "no function" in missing.message


def test_fake_model_answers_the_math_and_date_bench_tasks():
    pytest.importorskip("sandro")
    from test_tools import Connector, conversation
    from test_tools import tools as make

    _hook()
    math = TASKS["math-uk-percent"]
    conn = Connector()
    server = ScriptedLlamaServer(
        [("calculate", json.dumps({"expression": "15% of 240"}))],
        "36",
    )
    answer = ask(conversation(server, make(conn, own=True)), math.prompt)
    assert run_checks(answer, math.checks) == []
    assert conn.made[0].calls == []
    # The first request offered the functions and carried the prompt line.
    tools_sent = [d["function"]["name"] for d in server.requests[0]["tools"]]
    assert "calculate" in tools_sent and "date_math" in tools_sent
    assert PROMPT_LINE in server.requests[0]["messages"][0]["content"]

    date = TASKS["date-uk-weekday"]
    conn = Connector()
    today = TODAY().isoformat()
    server = ScriptedLlamaServer(
        [("date_math", json.dumps({"base": today, "op": "add", "days": 3}))],
        "п'ятниця",
    )
    answer = ask(conversation(server, make(conn, own=True)), date.prompt)
    assert run_checks(answer, date.checks) == []
    assert conn.made[0].calls == []


def test_hello_conversation_sends_the_same_functions_as_a_sum():
    pytest.importorskip("sandro")
    from test_tools import conversation
    from test_tools import tools as make

    _hook()
    server = ScriptedLlamaServer("Привіт!")
    answer = ask(conversation(server, make(own=True)), "привіт")
    assert "Привіт" in answer
    sent = server.requests[0].get("tools") or []
    names = [d["function"]["name"] for d in sent]
    assert "calculate" in names and "date_math" in names
    assert PROMPT_LINE in server.requests[0]["messages"][0]["content"]


def test_own_functions_work_when_sandro_is_down(tmp_path: Path, monkeypatch):
    _hook()
    from gloxi.tools import file_tools

    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    # Same situation as test_no_runtime_dir_means_no_tools, but own is on.
    t = file_tools(True, own=True)
    assert t is not None and t.available()
    assert "calculate" in _names(t, "2+2")
    out = t.call("calculate", json.dumps({"expression": "2+2"}), user_turn=1)
    assert out.status == "done" and "4" in out.for_model
    # With own off, still nothing.
    assert file_tools(True, own=False) is None


def _system_and_backup():
    system = {
        "tool": SYSTEM_TOOL,
        "description": "Saved states of the system",
        "operations": [
            {
                "name": "list_snapshots",
                "summary": "List saved system states",
                "level": "R1",
                "returns_external": False,
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "rollback",
                "summary": "Return the system to a saved state",
                "level": "R3",
                "returns_external": False,
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "snapshot": {
                            "type": "string",
                            "description": "Value from list_snapshots",
                        }
                    },
                    "required": ["snapshot"],
                },
            },
        ],
    }
    backup = {
        "tool": BACKUP_TOOL,
        "description": "Backups",
        "operations": [
            {
                "name": "status",
                "summary": "Show the last backup",
                "level": "R1",
                "returns_external": False,
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "run_now",
                "summary": "Make a backup now",
                "level": "R2",
                "returns_external": False,
                "input_schema": {"type": "object", "properties": {}},
            },
        ],
    }
    return system, backup


class _ProgramSandro:
    """A stand-in that lists system and backup, and returns a known snapshot."""

    def __init__(self, listed):
        from test_tools import FakeSandro

        self.listed = FakeSandro.LISTED + listed
        self.calls = []
        self.closed = False

    def tools(self):
        return self.listed

    def request_action(self, **kwargs):
        self.calls.append(kwargs)
        op = kwargs.get("operation")
        if op == "list_snapshots":
            result = {
                "snapshots": [
                    {
                        "snapshot": SNAPSHOT,
                        "date": "2026-11-01",
                        "description": "before the update",
                    }
                ]
            }
        elif op == "rollback":
            result = {"ok": True}
        elif op == "status":
            result = {"last": "2026-11-15"}
        elif op == "run_now":
            result = {"started": True}
        else:
            result = {}
        return {
            "action_id": "a1",
            "decision": "allowed",
            "code": "allowed",
            "level": "R1",
            "message": "allowed",
            "result": result,
        }

    def close(self):
        self.closed = True


def test_rollback_hint_names_the_functions_and_forbids_an_invented_snapshot():
    _hook()
    system, backup = _system_and_backup()
    t = _tools(own=True, sandro=_ProgramSandro([system, backup]))
    t.definitions()  # lists the programs
    text = ROLLBACK["uk"]
    t.heard(text)
    body = hint(t, text)
    list_fn = t.function_for(SYSTEM_TOOL, "list_snapshots")
    roll_fn = t.function_for(SYSTEM_TOOL, "rollback")
    assert list_fn and roll_fn
    assert list_fn in body and roll_fn in body
    assert "invent" in body and "1, 2, 3" in body
    assert body in t.prompt()
    # A greeting gets no recipe hint.
    assert hint(t, "привіт") == ""
    assert hint(t, "") == ""
    assert hint(t, None) == ""
    assert hint(t, True) == ""
    assert hint(t, ["x"]) == ""
    # Without the system functions listed, no hint and no invented names.
    bare = _tools(own=True)
    bare.definitions()
    assert hint(bare, ROLLBACK["uk"]) == ""
    assert hint(bare, BACKUP_NOW["en"]) == ""


def test_backup_hint_is_status_then_run_now():
    _hook()
    system, backup = _system_and_backup()
    t = _tools(own=True, sandro=_ProgramSandro([system, backup]))
    t.definitions()
    text = BACKUP_NOW["en"]
    t.heard(text)
    body = hint(t, text)
    status_fn = t.function_for(BACKUP_TOOL, "status")
    run_fn = t.function_for(BACKUP_TOOL, "run_now")
    assert status_fn and run_fn
    assert status_fn in body and run_fn in body
    assert body in t.prompt()
    # "When was the last backup?" is not this recipe.
    assert hint(t, "When was the last backup?") == ""


def test_rollback_recipe_uses_the_snapshot_the_program_returned():
    """A scripted model follows the hint: list, then rollback with that value."""
    pytest.importorskip("sandro")
    from test_tools import Connector, conversation
    from test_tools import tools as make

    _hook()
    system, backup = _system_and_backup()
    sandro = _ProgramSandro([system, backup])
    t = make(Connector(sandro), own=True)
    t.definitions()
    list_fn = t.function_for(SYSTEM_TOOL, "list_snapshots")
    roll_fn = t.function_for(SYSTEM_TOOL, "rollback")
    server = ScriptedLlamaServer(
        [(list_fn, json.dumps({"reason": "list saved states"}))],
        [(roll_fn, json.dumps({"snapshot": str(SNAPSHOT), "reason": "roll back"}))],
        "Систему повернуто.",
    )
    answer = ask(conversation(server, t), ROLLBACK["uk"])
    ops = [c.get("operation") for c in sandro.calls]
    assert "list_snapshots" in ops
    roll = [c for c in sandro.calls if c.get("operation") == "rollback"]
    assert roll, (ops, answer, sandro.calls)
    args = roll[0].get("arguments") or roll[0]
    # The value came from list_snapshots, not a made-up 1, 2 or 3.
    raw = args.get("snapshot") if isinstance(args, dict) else None
    listed = snapshots_from({"snapshots": [{"snapshot": SNAPSHOT}]})
    assert snapshot_value_in(raw, listed) == SNAPSHOT
    assert raw not in (1, "1", 2, "2", 3, "3")


def test_token_growth_of_recipe_hints_is_small():
    _hook()
    system, backup = _system_and_backup()
    t = _tools(own=True, sandro=_ProgramSandro([system, backup]))
    t.definitions()
    roll = hint(t, ROLLBACK["en"])
    back = hint(t, BACKUP_NOW["en"])
    assert roll and back
    assert token_estimate(roll) <= 80
    assert token_estimate(back) <= 50
    # A greeting with the flag on does not grow the prompt by these lines.
    t.heard("привіт")
    assert hint(t, "привіт") == ""


def test_flag_off_adds_no_hint_and_does_not_run_own_functions():
    _hook()
    system, backup = _system_and_backup()
    t = _tools(own=False, sandro=_ProgramSandro([system, backup]))
    t.definitions("15%")
    t.heard(ROLLBACK["en"])
    # The hint function itself is independent of the flag; tools.prompt()
    # must not add it when own is off.
    assert hint(t, ROLLBACK["en"])  # the recipe still matches
    # When own is off, FileTools.prompt must not include our recipe hint.
    # The pre-existing system line (when the program is listed) may still
    # mention snapshots; it is not ROLLBACK_HINT.
    from gloxi.recipe_hints import ROLLBACK_HINT

    list_fn = t.function_for(SYSTEM_TOOL, "list_snapshots")
    if list_fn:
        expected = ROLLBACK_HINT.format(
            list_fn=list_fn, roll_fn=t.function_for(SYSTEM_TOOL, "rollback")
        )
        assert expected not in t.prompt()
    assert "calculate" not in _names(t, "15%")


def test_the_description_with_functions_is_off_unless_asked(monkeypatch):
    from gloxi.own import CALCULATE_DESCRIPTION_FUNCTIONS, FUNCTIONS_ENV, definitions

    monkeypatch.delenv(FUNCTIONS_ENV, raising=False)
    plain = definitions()[0]["function"]["description"]
    monkeypatch.setenv(FUNCTIONS_ENV, "1")
    named = definitions()[0]["function"]["description"]
    assert named == CALCULATE_DESCRIPTION_FUNCTIONS and named != plain
    assert named.isascii() and len(named) < 100 and "pmt" in named
    # The module-level list is untouched (the switch works on the copy).
    from gloxi.own import DEFINITIONS

    assert DEFINITIONS[0]["function"]["description"] == plain
    assert token_estimate(json.dumps(definitions())) <= 300
