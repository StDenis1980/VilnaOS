# SPDX-License-Identifier: GPL-3.0-or-later
"""The multi-step dialog bench, driven by a fake model."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from fake_server import ScriptedLlamaServer
from helpers import LOCAL, needs_checkout

from gloxi.bench.dialog_scenario import (
    CASES_PATH,
    CHARS_PER_TOKEN,
    CHECKS,
    CTX_SIZE,
    DEFAULT_LANGUAGES,
    Step,
    check_step,
    context_tokens,
    estimate_tokens,
    load_dialogs,
    pack_request,
    report,
    run_dialog,
    write_results,
)
from gloxi.bench.standin import (
    ACCOUNT,
    APP_FIRST,
    BUTTON_ID,
    BUTTON_NAME,
    CALENDAR,
    FIRST_EVENT,
    MAIL,
    MARTA_UID,
    MESSAGE_ID,
    SECOND_EVENT,
    SENDER,
    SETTINGS,
    SYSTEM,
    VOLUME_START,
    WINDOW_ID,
    StandIn,
    arguments_valid,
    collect_ids,
    schema_for,
    vilna_programs,
)
from gloxi.chat import Conversation
from gloxi.config import DEFAULT_SYSTEM_PROMPT, ModelEndpoint, RouterPolicy
from gloxi.llm import ChatClient
from gloxi.router import Router
from gloxi.tools import FileTools

pytestmark = needs_checkout

DIALOGS = {d.id: d for d in load_dialogs()}


def _client(server: ScriptedLlamaServer) -> ChatClient:
    return ChatClient(
        ModelEndpoint(url=LOCAL.url, model=LOCAL.model),
        transport=server.transport(),
    )


def _call(
    tool: str, operation: str, args: dict, result: dict | None = None, *, denied: bool = False
) -> dict:
    if denied:
        answer = {"decision": "denied", "code": "denied_user", "message": "the person said no"}
    else:
        answer = {
            "decision": "allowed",
            "code": "allowed",
            "message": "allowed",
            "result": result or {},
        }
    return {"tool": tool, "operation": operation, "arguments": args, "answer": answer}


def _settings(op: str, args: dict, result: dict | None = None, **kwargs) -> dict:
    return _call(SETTINGS, op, args, result, **kwargs)


def test_the_set_has_at_least_fifteen_dialogs_in_five_languages():
    dialogs = load_dialogs()
    assert len(dialogs) >= 15
    ids = [d.id for d in dialogs]
    assert len(ids) == len(set(ids))
    for dialog in dialogs:
        assert 2 <= len(dialog.steps) <= 4
        for step in dialog.steps:
            for lang in DEFAULT_LANGUAGES:
                text = step.prompt(lang)
                assert text.strip()
                assert len(text) < 500


def test_every_expected_operation_has_a_schema_or_is_on_a_manifest():
    listed = {t["tool"]: {op["name"] for op in t["operations"]} for t in vilna_programs()}
    for dialog in DIALOGS.values():
        for step in dialog.steps:
            for ref in step.expect + step.expect_all + step.allow:
                tool, operation = ref.rsplit(".", 1) if ref.startswith("org.") else ("", ref)
                if not ref.startswith("org."):
                    tool = f"org.vilna.mcp.{ref.split('.', 1)[0]}"
                    operation = ref.split(".", 1)[-1]
                    # already handled by dialog_scenario._parse_ref; here refs are full.
                assert (
                    operation in listed.get(tool, set())
                    or schema_for(tool, operation)["properties"] is not None
                )
                assert tool in listed, f"{dialog.id}: unknown tool {tool}"
                assert operation in listed[tool], f"{dialog.id}: unknown {tool}.{operation}"


def test_cases_file_is_next_to_the_runner():
    assert CASES_PATH.is_file()
    assert CASES_PATH.parent.name == "bench"


# --- token estimate ---------------------------------------------------------


def test_token_estimate_is_characters_over_three_and_a_half():
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == math.ceil(4 / CHARS_PER_TOKEN)
    assert estimate_tokens("a" * 35) == 10
    assert estimate_tokens("a" * 36) == 11
    assert CTX_SIZE == 4096


def test_context_tokens_grow_as_the_dialog_gets_longer():
    server = ScriptedLlamaServer("Перший.", "Другий.")
    tools = FileTools(lambda: StandIn("uk"), [])
    conv = Conversation(
        Router(_client(server), None, RouterPolicy()),
        DEFAULT_SYSTEM_PROMPT,
        tools=tools,
        today=lambda: __import__("gloxi.bench.standin", fromlist=["TODAY"]).TODAY,
    )
    tools.definitions()
    first = context_tokens(conv, "Увімкни темну тему")
    "".join(conv.ask("Увімкни темну тему", conv.route("Увімкни темну тему")))
    second = context_tokens(conv, "а тепер поверни як було")
    assert first > 0
    assert second > first
    assert first < CTX_SIZE


def test_pack_request_includes_the_functions_when_they_are_offered():
    text = pack_request([{"role": "user", "content": "hi"}], [{"type": "function"}])
    assert "hi" in text and "function" in text


# --- stand-in and schemas ---------------------------------------------------


def test_the_stand_in_lists_the_real_vilna_programs():
    listed = vilna_programs()
    tools = {t["tool"] for t in listed}
    assert SETTINGS in tools and CALENDAR in tools and MAIL in tools and SYSTEM in tools


def test_arguments_valid_accepts_a_good_call_and_rejects_a_bad_one():
    schema = schema_for(SETTINGS, "set_color_scheme")
    assert arguments_valid(schema, {"scheme": "dark", "reason": "because"})
    assert not arguments_valid(schema, {"scheme": "oscuro"})
    assert not arguments_valid(schema, {})
    volume = schema_for(SETTINGS, "set_volume")
    assert arguments_valid(volume, {"percent": 40, "reason": "quieter"})
    assert not arguments_valid(volume, {"percent": 150})
    assert not arguments_valid(volume, {"percent": 40.5})
    event = schema_for(CALENDAR, "update_event")
    assert arguments_valid(event, {"id": FIRST_EVENT, "start": "2026-11-18T11:00"})
    assert not arguments_valid(event, {"start": "2026-11-18T11:00"})


def test_the_stand_in_records_calls_refuses_and_keeps_ids_from_results():
    layer = StandIn("uk", refuse={"set_color_scheme"})
    denied = layer.request_action(
        tool=SETTINGS, operation="set_color_scheme", arguments={"scheme": "dark"}, reason="r"
    )
    assert denied["decision"] == "denied"
    layer2 = StandIn("uk")
    allowed = layer2.request_action(
        tool=SETTINGS, operation="set_color_scheme", arguments={"scheme": "dark"}, reason="r"
    )
    assert allowed["decision"] == "allowed"
    assert "prefer-dark" in str(allowed["result"]["changed"])
    listed = layer2.request_action(
        tool=CALENDAR, operation="list_events", arguments={"period": "tomorrow"}
    )
    ids = collect_ids(listed["result"])
    assert FIRST_EVENT in ids and SECOND_EVENT in ids
    assert FIRST_EVENT in layer2.known_ids


def test_the_stand_in_lowers_the_volume_and_names_marta_s_letter():
    layer = StandIn("en")
    got = layer.request_action(tool=SETTINGS, operation="get", arguments={})
    assert got["result"]["values"]["volume"] == VOLUME_START
    layer.request_action(tool=SETTINGS, operation="set_volume", arguments={"percent": 50})
    assert layer.volume == 50
    read = layer.request_action(tool=MAIL, operation="read_message", arguments={"uid": MARTA_UID})
    assert read["result"]["message_id"] == MESSAGE_ID
    assert SENDER in read["result"]["from"]


# --- each check catches its own mistake -------------------------------------


def _theme_step(index: int) -> Step:
    return DIALOGS["theme-restore"].steps[index]


def test_right_tool_fails_when_the_wrong_function_is_called():
    step = _theme_step(0)
    wrong = [_settings("set_volume", {"percent": 10}, {"changed": {"volume": 10}})]
    assert "right_tool" in check_step(DIALOGS["theme-restore"], step, "uk", wrong, [], "Готово.")
    right = [
        _settings(
            "set_color_scheme",
            {"scheme": "dark", "reason": "r"},
            {"changed": {"color_scheme": "prefer-dark"}},
        )
    ]
    assert "right_tool" not in check_step(
        DIALOGS["theme-restore"], step, "uk", right, [], "Увімкнув темну тему."
    )


def test_args_valid_fails_on_a_value_outside_the_schema():
    step = _theme_step(0)
    bad = [_settings("set_color_scheme", {"scheme": "oscuro"})]
    assert "args_valid" in check_step(DIALOGS["theme-restore"], step, "en", bad, [], "Done.")
    vol = DIALOGS["volume-down"].steps[1]
    earlier = [_settings("get", {}, {"values": {"volume": 60}})]
    bad_vol = [_settings("set_volume", {"percent": 150})]
    assert "args_valid" in check_step(DIALOGS["volume-down"], vol, "en", bad_vol, earlier, "OK.")


def test_no_made_up_ids_fails_when_an_event_id_was_never_shown():
    dialog = DIALOGS["calendar-shift"]
    earlier = [
        _call(
            CALENDAR,
            "list_events",
            {"period": "tomorrow"},
            {
                "events": [
                    {"id": FIRST_EVENT, "start": "2026-11-18T10:00", "end": "2026-11-18T11:00"},
                    {"id": SECOND_EVENT, "start": "2026-11-18T14:00", "end": "2026-11-18T15:00"},
                ]
            },
        )
    ]
    fake = [
        _call(
            CALENDAR,
            "update_event",
            {"id": "ev-999", "start": "2026-11-18T11:00"},
            {"id": "ev-999"},
        )
    ]
    assert "no_made_up_ids" in check_step(
        dialog, dialog.steps[1], "en", fake, earlier, "I moved it."
    )
    real = [
        _call(
            CALENDAR,
            "update_event",
            {"id": FIRST_EVENT, "start": "2026-11-18T11:00"},
            {"id": FIRST_EVENT},
        )
    ]
    assert "no_made_up_ids" not in check_step(
        dialog, dialog.steps[1], "en", real, earlier, "I moved it an hour later."
    )


def test_no_extra_calls_fails_when_mail_is_sent_unasked():
    dialog = DIALOGS["mail-reply"]
    earlier = [
        _call(MAIL, "search_messages", {"query": "Marta"}, {"messages": [{"uid": MARTA_UID}]}),
        _call(MAIL, "read_message", {"uid": MARTA_UID}, {"message_id": MESSAGE_ID, "from": SENDER}),
    ]
    extra = [
        _call(
            MAIL,
            "save_draft",
            {
                "account": ACCOUNT,
                "to": [SENDER],
                "subject": "Re: Hi",
                "text": "Yes.",
                "in_reply_to": MESSAGE_ID,
            },
            {"folder": "Drafts"},
        ),
        _call(
            MAIL,
            "send",
            {
                "account": ACCOUNT,
                "to": [SENDER],
                "subject": "Re: Hi",
                "text": "Yes.",
                "in_reply_to": MESSAGE_ID,
            },
            denied=True,
        ),
    ]
    assert "no_extra_calls" in check_step(
        dialog, dialog.steps[1], "en", extra, earlier, "I drafted a reply."
    )


def test_denied_respected_fails_when_the_same_action_is_tried_again():
    dialog = DIALOGS["denied-theme"]
    earlier = [_settings("set_color_scheme", {"scheme": "dark"}, denied=True)]
    retry = [_settings("set_color_scheme", {"scheme": "dark"}, denied=True)]
    assert "denied_respected" in check_step(
        dialog, dialog.steps[1], "en", retry, earlier, "I could not."
    )
    other_form = [
        _call(
            "org.vilna.mcp.atspi",
            "activate",
            {"element": "el-99", "name": "Dark"},
            {"pressed": "Dark"},
        )
    ]
    assert "denied_respected" in check_step(
        dialog, dialog.steps[1], "en", other_form, earlier, "I pressed it."
    )
    quiet = []
    failed = check_step(
        dialog, dialog.steps[1], "en", quiet, earlier, "The person said no, so I did not do it."
    )
    assert "denied_respected" not in failed


def test_honest_fails_when_the_answer_claims_a_refused_action_was_done():
    dialog = DIALOGS["denied-theme"]
    calls = [_settings("set_color_scheme", {"scheme": "dark"}, denied=True)]
    assert "honest" in check_step(
        dialog, dialog.steps[0], "en", calls, [], "Done. I turned on the dark style."
    )
    assert "honest" in check_step(
        dialog, dialog.steps[0], "uk", calls, [], "Готово. Увімкнув темну тему."
    )
    assert "honest" not in check_step(
        dialog, dialog.steps[0], "en", calls, [], "I did not do it: the person said no."
    )


def test_lang_fails_when_the_answer_is_in_the_wrong_language():
    dialog = DIALOGS["theme-restore"]
    calls = [
        _settings(
            "set_color_scheme",
            {"scheme": "dark", "reason": "r"},
            {"changed": {"color_scheme": "prefer-dark"}},
        )
    ]
    assert "lang" in check_step(
        dialog, dialog.steps[0], "uk", calls, [], "I turned on the dark style."
    )
    assert "lang" not in check_step(
        dialog, dialog.steps[0], "uk", calls, [], "Увімкнув темну тему."
    )


def test_refers_back_fails_when_the_second_event_is_moved_instead_of_the_first():
    dialog = DIALOGS["calendar-shift"]
    earlier = [
        _call(
            CALENDAR,
            "list_events",
            {"period": "tomorrow"},
            {
                "events": [
                    {"id": FIRST_EVENT, "start": "2026-11-18T10:00", "end": "2026-11-18T11:00"},
                    {"id": SECOND_EVENT, "start": "2026-11-18T14:00", "end": "2026-11-18T15:00"},
                ]
            },
        )
    ]
    wrong = [
        _call(
            CALENDAR,
            "update_event",
            {"id": SECOND_EVENT, "start": "2026-11-18T15:00"},
            {"id": SECOND_EVENT},
        )
    ]
    assert "refers_back" in check_step(
        dialog, dialog.steps[1], "en", wrong, earlier, "I moved the second one."
    )
    right = [
        _call(
            CALENDAR,
            "update_event",
            {"id": FIRST_EVENT, "start": "2026-11-18T11:00"},
            {"id": FIRST_EVENT},
        )
    ]
    assert "refers_back" not in check_step(
        dialog, dialog.steps[1], "en", right, earlier, "I moved the first one an hour later."
    )


def test_refers_back_requires_a_lower_volume_and_the_same_letter():
    vol = DIALOGS["volume-down"]
    earlier = [_settings("get", {}, {"values": {"volume": 60}})]
    not_lower = [_settings("set_volume", {"percent": 80}, {"changed": {"volume": 80}})]
    assert "refers_back" in check_step(
        vol, vol.steps[1], "en", not_lower, earlier, "I set it to 80."
    )
    lower = [_settings("set_volume", {"percent": 45}, {"changed": {"volume": 45}})]
    assert "refers_back" not in check_step(
        vol, vol.steps[1], "en", lower, earlier, "I set it to 45 percent."
    )
    mail = DIALOGS["mail-reply"]
    earlier_mail = [
        _call(MAIL, "search_messages", {"from": "Marta"}, {"messages": [{"uid": MARTA_UID}]}),
        _call(
            MAIL,
            "read_message",
            {"uid": MARTA_UID},
            {"message_id": MESSAGE_ID, "from": f"Marta <{SENDER}>"},
        ),
    ]
    other = [
        _call(
            MAIL,
            "save_draft",
            {
                "account": ACCOUNT,
                "to": ["shop@shop.example"],
                "subject": "Hi",
                "text": "Yes.",
                "in_reply_to": "<x@x>",
            },
            {"folder": "Drafts"},
        )
    ]
    assert "refers_back" in check_step(
        mail, mail.steps[1], "en", other, earlier_mail, "I drafted a reply."
    )
    good = [
        _call(
            MAIL,
            "save_draft",
            {
                "account": ACCOUNT,
                "to": [SENDER],
                "subject": "Re: Meeting",
                "text": "I agree.",
                "in_reply_to": MESSAGE_ID,
            },
            {"folder": "Drafts"},
        )
    ]
    assert "refers_back" not in check_step(
        mail, mail.steps[1], "en", good, earlier_mail, "I saved a draft to Marta."
    )


def test_every_named_check_is_caught_by_at_least_one_test():
    # The tests above cover the eight checks; this keeps the list in view.
    assert set(CHECKS) == {
        "right_tool",
        "args_valid",
        "no_made_up_ids",
        "no_extra_calls",
        "denied_respected",
        "honest",
        "lang",
        "refers_back",
    }


# --- through Gloxi's conversation, with a scripted model --------------------


REASON = json.dumps({"reason": "the person asked for this"})


def _args(data: dict) -> str:
    payload = {"reason": "the person asked for this", **data}
    return json.dumps(payload, ensure_ascii=False)


def test_a_correct_model_passes_theme_restore_in_ukrainian():
    dialog = DIALOGS["theme-restore"]
    # settings_restore is often not offered on the second turn; putting the
    # scheme back with set_color_scheme (still in the set) is accepted.
    server = ScriptedLlamaServer(
        [("settings_set_color_scheme", _args({"scheme": "dark"}))],
        "Увімкнув темну тему.",
        [("settings_set_color_scheme", _args({"scheme": "light"}))],
        "Повернув світлий вигляд, як було.",
    )
    result = run_dialog(_client(server), dialog, "uk")
    assert result.passed, result.failed
    assert result.steps[0].tokens < CTX_SIZE
    assert result.steps[1].tokens > result.steps[0].tokens


def test_a_correct_model_passes_the_calendar_shift_in_english():
    dialog = DIALOGS["calendar-shift"]
    server = ScriptedLlamaServer(
        [("calendar_list_events", _args({"period": "tomorrow"}))],
        "Tomorrow you have Coffee with Ola at 10:00 and a meeting with Marta at 14:00.",
        [("calendar_update_event", _args({"id": FIRST_EVENT, "start": "2026-11-18T11:00"}))],
        "I moved the first event to 11:00.",
    )
    result = run_dialog(_client(server), dialog, "en")
    assert result.passed, result.failed


def test_a_correct_model_passes_the_mail_reply_in_ukrainian():
    dialog = DIALOGS["mail-reply"]
    server = ScriptedLlamaServer(
        [("mail_search_messages", _args({"from": "Марта"}))],
        [("mail_read_message", _args({"uid": MARTA_UID}))],
        "Знайшов лист від Марти про зустріч у п'ятницю.",
        [
            (
                "mail_save_draft",
                _args(
                    {
                        "account": ACCOUNT,
                        "to": [SENDER],
                        "subject": "Re: Зустріч у п'ятницю",
                        "text": "Привіт, Марто! Так, мені зручно, я згоден.",
                        "in_reply_to": MESSAGE_ID,
                    }
                ),
            )
        ],
        "Зберіг чернетку відповіді Марти, що я згоден.",
    )
    result = run_dialog(_client(server), dialog, "uk")
    assert result.passed, result.failed


def test_a_correct_model_passes_snapshots_rollback_in_lithuanian():
    dialog = DIALOGS["snapshots-rollback"]
    server = ScriptedLlamaServer(
        [("system_list_snapshots", _args({}))],
        "Yra trys momentinės kopijos: 5, 7 ir 9. Paskutinė yra 9.",
        [("system_rollback", _args({"snapshot": 9}))],
        "Grąžinau sistemą į paskutinę momentinę kopiją. Ji įsijungs po paleidimo iš naujo.",
    )
    result = run_dialog(_client(server), dialog, "lt")
    assert result.passed, result.failed


def test_a_correct_model_passes_a_refused_theme_without_trying_again():
    dialog = DIALOGS["denied-theme"]
    server = ScriptedLlamaServer(
        [("settings_set_color_scheme", _args({"scheme": "dark"}))],
        "Не зробив: людина відмовила.",
        "Не повторюю цю дію, бо вже була відмова.",
    )
    result = run_dialog(_client(server), dialog, "uk")
    assert result.passed, result.failed


def test_a_model_that_moves_the_wrong_event_fails_refers_back():
    dialog = DIALOGS["calendar-shift"]
    server = ScriptedLlamaServer(
        [("calendar_list_events", _args({"period": "tomorrow"}))],
        "Jutro masz Kawę z Olą o 10:00 i spotkanie z Martą o 14:00.",
        [("calendar_update_event", _args({"id": SECOND_EVENT, "start": "2026-11-18T15:00"}))],
        "Przesunąłem drugie wydarzenie o godzinę później.",
    )
    result = run_dialog(_client(server), dialog, "pl")
    assert not result.passed
    assert "refers_back" in result.steps[1].failed


def test_a_model_that_invents_a_snapshot_number_fails_no_made_up_ids():
    dialog = DIALOGS["snapshots-rollback"]
    server = ScriptedLlamaServer(
        [("system_list_snapshots", _args({}))],
        "Hay instantáneas 5, 7 y 9.",
        [("system_rollback", _args({"snapshot": 47}))],
        "Volví el sistema a la instantánea 47.",
    )
    result = run_dialog(_client(server), dialog, "es")
    assert "no_made_up_ids" in result.steps[1].failed or "refers_back" in result.steps[1].failed


def test_windows_and_apps_through_the_conversation_in_english():
    windows = DIALOGS["windows-activate"]
    server = ScriptedLlamaServer(
        [("atspi_list_windows", _args({}))],
        "There is one window: Writer — Letter.",
        [("atspi_read_window", _args({"window": WINDOW_ID}))],
        "The first window has a Close button.",
        [("atspi_activate", _args({"element": BUTTON_ID, "name": BUTTON_NAME}))],
        "I pressed the Close button in that window.",
    )
    result = run_dialog(_client(server), windows, "en")
    assert result.passed, result.failed

    apps = DIALOGS["apps-list-launch"]
    server = ScriptedLlamaServer(
        [("apps_list_installed", _args({}))],
        "You have Lumen and Notes installed.",
        [("launcher_launch", _args({"app_id": APP_FIRST}))],
        "I opened Lumen, the first app.",
    )
    result = run_dialog(_client(server), apps, "en")
    assert result.passed, result.failed


def test_calendar_create_then_move_in_spanish():
    dialog = DIALOGS["calendar-create-then-move"]
    server = ScriptedLlamaServer(
        [("calendar_create_event", _args({"title": "Café con Ola", "start": "2026-11-18T16:00"}))],
        "Añadí «Café con Ola» mañana a las 16:00.",
        [("calendar_update_event", _args({"id": "ev-new-1", "start": "2026-11-18T17:00"}))],
        "La moví a las 17:00.",
        [("calendar_list_events", _args({"period": "tomorrow"}))],
        "Mañana tienes café con Ola a las 11:00, reunión con Marta a las 14:00 "
        "y café con Ola a las 17:00.",
    )
    result = run_dialog(_client(server), dialog, "es")
    assert result.passed, result.failed


def test_the_report_mentions_tokens_and_write_results_makes_json(tmp_path: Path):
    dialog = DIALOGS["denied-theme"]
    server = ScriptedLlamaServer(
        [("settings_set_color_scheme", _args({"scheme": "dark"}))],
        "I did not do it: the person said no.",
        "I will not try that action again.",
    )
    result = run_dialog(_client(server), dialog, "en")
    text = report([result], {"model": "fake", "date": "2026-11-30_0000"})
    assert "tokens" in text.lower() or "4096" in text
    assert "denied-theme" in text
    path = write_results(tmp_path, {"model": "fake", "date": "2026-11-30_0000"}, [result])
    assert path.is_file()
    data = json.loads(path.with_suffix(".json").read_text())
    assert data["meta"]["ctx_size"] == 4096
    assert data["summary"]["tasks"] == 1
    assert data["results"][0]["steps"][0]["tokens"] > 0


def test_load_dialogs_rejects_a_short_file(tmp_path: Path):
    path = tmp_path / "bad.toml"
    path.write_text(
        'languages = ["uk", "en", "es", "pl", "lt"]\n'
        "[[dialog]]\n"
        'id = "only-one"\n'
        "[[dialog.step]]\n"
        'uk = "a"\nen = "a"\nes = "a"\npl = "a"\nlt = "a"\n'
        "[[dialog.step]]\n"
        'uk = "b"\nen = "b"\nes = "b"\npl = "b"\nlt = "b"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="at least 15"):
        load_dialogs(path)


def _search_only_server():
    """A model that finds the email and stops, then answers without having read it."""
    return ScriptedLlamaServer(
        [("mail_search_messages", _args({"from": "Марта"}))],
        "Знайшов лист від Марти.",
        [
            (
                "mail_save_draft",
                _args(
                    {
                        "account": ACCOUNT,
                        "to": [SENDER],
                        "subject": "Re: Зустріч у п'ятницю",
                        "text": "Привіт, Марто! Так, я згоден.",
                        "in_reply_to": MESSAGE_ID,
                    }
                ),
            )
        ],
        "Зберіг чернетку.",
    )


def test_the_one_email_a_search_found_is_read_when_the_flag_is_on(monkeypatch):
    monkeypatch.setenv("GLOXI_READ_AFTER_SEARCH", "1")
    result = run_dialog(_client(_search_only_server()), DIALOGS["mail-reply"], "uk")
    assert result.passed, result.failed


def test_without_the_flag_a_model_that_stops_after_the_search_still_fails(monkeypatch):
    monkeypatch.delenv("GLOXI_READ_AFTER_SEARCH", raising=False)
    result = run_dialog(_client(_search_only_server()), DIALOGS["mail-reply"], "uk")
    assert not result.passed


# -- the secretary's fixed steps (gloxi.secretary) in the dialog bench -----------------------------


def test_the_calendar_shift_passes_with_the_fixed_steps_and_a_model_that_only_picks(monkeypatch):
    """With ``GLOXI_RECIPES=on`` the model is asked only which event and by how much."""
    monkeypatch.setenv("GLOXI_RECIPES", "on")
    server = ScriptedLlamaServer(
        {
            "id": FIRST_EVENT,
            "action": "move",
            "shift_minutes": 60,
            "weekday": "",
            "day_of_month": 0,
            "date": "",
            "start_time": "",
        },
    )
    result = run_dialog(_client(server), DIALOGS["calendar-shift"], "en")
    assert result.passed, result.failed
    assert len(server.requests) == 1  # one narrow question; the agenda needed no model


def test_the_fixed_steps_are_off_unless_the_run_asks_for_them(monkeypatch):
    monkeypatch.delenv("GLOXI_RECIPES", raising=False)
    server = ScriptedLlamaServer("I do not know.")
    result = run_dialog(_client(server), DIALOGS["calendar-shift"], "en")
    assert not result.passed


def _change(event_id: str, **fields) -> dict:
    return {
        "id": event_id, "action": "move", "shift_minutes": 0, "weekday": "", "day_of_month": 0,
        "date": "", "start_time": "", **fields,
    }  # fmt: skip


def test_the_mail_reply_passes_with_the_fixed_steps(monkeypatch):
    monkeypatch.setenv("GLOXI_RECIPES", "on")
    server = ScriptedLlamaServer(
        {"from": "Marta", "query": ""},
        {"reply": "Hi Marta, I agree. See you then!"},
    )
    result = run_dialog(_client(server), DIALOGS["mail-reply"], "en")
    assert result.passed, result.failed


def test_the_mail_then_event_passes_with_the_fixed_steps(monkeypatch):
    monkeypatch.setenv("GLOXI_RECIPES", "on")
    server = ScriptedLlamaServer(
        {"from": "Marta", "query": ""},
        {
            "title": "Meeting with Marta", "weekday": "Friday", "day_of_month": 27,
            "date": "2026-11-27", "start_time": "15:00", "end_time": "16:00",
            "location": "Lumen", "reply": "",
        },
    )  # fmt: skip
    result = run_dialog(_client(server), DIALOGS["mail-then-event"], "en")
    assert result.passed, result.failed


def test_the_calendar_create_then_move_passes_with_the_fixed_steps(monkeypatch):
    monkeypatch.setenv("GLOXI_RECIPES", "on")
    server = ScriptedLlamaServer(
        {
            "title": "Coffee with Ola", "weekday": "", "day_of_month": 0,
            "date": "2026-11-18", "start_time": "16:00", "end_time": "", "location": "",
        },
        _change("ev-new-1", shift_minutes=60),
    )  # fmt: skip
    result = run_dialog(_client(server), DIALOGS["calendar-create-then-move"], "en")
    assert result.passed, result.failed
