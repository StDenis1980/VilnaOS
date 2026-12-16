# SPDX-License-Identifier: GPL-3.0-or-later
"""Secretary recipes: fixed steps, fixed sentences; the model only reads and writes JSON."""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest

from gloxi import secretary
from gloxi.secretary import SAY, Secretary, State, detect
from gloxi.tools import CALENDAR_TOOL, REMINDERS_TOOL, ToolOutcome

TODAY = date(2026, 12, 16)
NOW = datetime(2026, 12, 16, 15, 30)

EVENTS = {
    "events": [
        {"id": "ev-1", "title": "Coffee with Ola", "start": "2026-12-17T10:00",
         "end": "2026-12-17T11:00", "calendar": "personal"},
        {"id": "ev-2", "title": "Meeting‮ with Marta", "start": "2026-12-17T14:00",
         "end": "2026-12-17T15:00", "calendar": "personal"},
    ]
}  # fmt: skip

PROGRAMS = {
    (CALENDAR_TOOL, "list_events"): "calendar_list_events",
    (CALENDAR_TOOL, "create_event"): "calendar_create_event",
    (CALENDAR_TOOL, "update_event"): "calendar_update_event",
    (CALENDAR_TOOL, "delete_event"): "calendar_delete_event",
    (REMINDERS_TOOL, "set"): "reminders_set",
}


class Tools:
    def __init__(self, results=None, programs=None, outcomes=None):
        self.results = results or {}
        self.programs = PROGRAMS if programs is None else programs
        self.outcomes = outcomes or {}  # operation -> (status, code)
        self.calls: list[tuple[str, dict]] = []

    def function_for(self, tool, operation):
        return self.programs.get((tool, operation))

    def call(self, name, raw, *, user_turn):
        args = json.loads(raw)
        assert args.pop("reason")
        self.calls.append((name, args))
        operation = next(op for (_, op), fn in self.programs.items() if fn == name)
        status, code = self.outcomes.get(operation, ("done", ""))
        return ToolOutcome(
            operation=operation, path=None, status=status, code=code, message="",
            for_model="", label="x",
            result=self.results.get(operation) if status == "done" else None,
        )  # fmt: skip

    def names(self):
        return [name for name, _ in self.calls]


class Model:
    """Answers each question with the next canned JSON; remembers the questions."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked: list[tuple[list, dict]] = []

    def __call__(self, messages, schema):
        self.asked.append((messages, schema))
        return json.dumps(self.answers.pop(0))


def run(tools, text, *answers, state=None, ui_lang=None):
    model = Model(*answers)
    secretary_ = Secretary(
        tools, model, today=TODAY, user_turn=1, state=state, ui_lang=ui_lang, now=lambda: NOW
    )
    return "".join(secretary_.run(text)), model


# -- which recipe a message starts ------------------------------------------------


@pytest.mark.parametrize(
    ("text", "recipe"),
    [
        ("Що в мене в календарі завтра?", "agenda"),
        ("What's in my calendar tomorrow?", "agenda"),
        ("¿Qué tengo mañana en el calendario?", "agenda"),
        ("Co mam jutro w kalendarzu?", "agenda"),
        ("Kas rytoj mano kalendoriuje?", "agenda"),
        ("Додай у календар зустріч з Олею завтра о 10", "event_add"),
        ("Add a meeting with Ola to my calendar on Friday at 10", "event_add"),
        ("Añade al calendario una reunión mañana a las 10", "event_add"),
        ("Dodaj do kalendarza spotkanie jutro o 10", "event_add"),
        ("Скасуй зустріч з Мартою в календарі", "event_change"),
        ("Move the meeting with Marta in my calendar to Friday", "event_change"),
        ("Нагадай мені завтра о 9 подзвонити Олі", "reminder"),
        ("Remind me in 20 minutes to call Ola", "reminder"),
        ("Recuérdame mañana a las 9 llamar a Ola", "reminder"),
        ("Przypomnij mi jutro o 9 o telefonie", "reminder"),
    ],
)
def test_the_recipe_a_request_starts(text, recipe):
    assert detect(Tools(), text) == recipe


@pytest.mark.parametrize(
    "text",
    [
        "Привіт!",
        "Дякую",
        "Tell me a joke",
        "Скільки буде 2 + 2?",
        "Знайди лист від Марти",  # mail is not this module's
        "Коли зустріч з Мартою в календарі?",  # one event's question: the model searches
        "Which reminders are waiting?",
        "Cancel the reminder",
        "Write a calendar app in Rust " * 30,  # too long to be a request
    ],
)
def test_other_messages_are_left_to_the_model(text):
    assert detect(Tools(), text) is None


def test_a_recipe_needs_the_functions_it_calls():
    only_listing = {k: v for k, v in PROGRAMS.items() if k[1] == "list_events"}
    tools = Tools(programs=only_listing)
    assert detect(tools, "What's in my calendar tomorrow?") == "agenda"
    assert detect(tools, "Add a meeting to my calendar tomorrow at 10") is None
    assert detect(tools, "Cancel the meeting in my calendar") is None
    assert detect(tools, "Remind me in 20 minutes to call") is None


def test_a_follow_up_has_no_calendar_word_but_needs_an_agenda_before_it():
    text = "перенеси першу на годину пізніше"
    assert detect(Tools(), text) is None
    assert detect(Tools(), text, State(events=EVENTS["events"])) == "event_change"
    assert detect(Tools(), "перенеси мені настрій", State(events=EVENTS["events"])) is None


# -- 1. agenda -----------------------------------------------------------------------


def test_the_agenda_asks_for_the_period_named_and_lists_the_events():
    tools = Tools({"list_events": EVENTS})
    told, model = run(tools, "What's in my calendar tomorrow?")
    assert tools.calls == [("calendar_list_events", {"period": "tomorrow"})]
    assert not model.asked
    assert told.startswith("Tomorrow:")
    assert "10:00 Coffee with Ola" in told
    assert "‮" not in told  # direction marks of other people's text are dropped


def test_next_week_is_not_this_week():
    tools = Tools({"list_events": EVENTS})
    run(tools, "Що в календарі наступного тижня?")
    run(tools, "Що в календарі цього тижня?")
    assert [c[1]["period"] for c in tools.calls] == ["next_week", "this_week"]


def test_an_empty_calendar_is_said_in_the_language_of_the_message():
    told, _ = run(Tools({"list_events": {"events": []}}), "Що в мене в календарі завтра?")
    assert told == f"{SAY['uk']['tomorrow']}: {SAY['uk']['no_events']}"


def test_the_agenda_is_what_a_later_move_picks_from():
    state = State()
    run(Tools({"list_events": EVENTS}), "What's in my calendar tomorrow?", state=state)
    assert [e["id"] for e in state.events] == ["ev-1", "ev-2"]


def test_a_failed_calendar_is_said_not_guessed():
    tools = Tools(outcomes={"list_events": ("error", "")})
    told, _ = run(tools, "What's in my calendar today?")
    assert told.startswith(SAY["en"]["event_failed"])
    assert "Coffee" not in told


# -- 2. add an event -------------------------------------------------------------------

ADD = {
    "title": "Meeting with Ola", "weekday": "Friday", "day_of_month": 18,
    "date": "2026-12-18", "start_time": "10:00", "end_time": "", "location": "",
}  # fmt: skip


def test_an_event_is_added_with_the_day_and_time_the_model_read():
    tools = Tools()
    told, _ = run(tools, "Add a meeting with Ola to my calendar on Friday at 10", ADD)
    assert tools.calls == [
        (
            "calendar_create_event",
            {"title": "Meeting with Ola", "start": "2026-12-18T10:00", "end": "2026-12-18T11:00"},
        )
    ]
    assert told == "Added to the calendar: Meeting with Ola, 18.12.2026, 10:00."


def test_the_model_cannot_move_an_event_to_a_day_that_is_not_the_weekday_named():
    wrong = {**ADD, "date": "2026-12-16"}  # a Wednesday: not the Friday the model also gave
    tools = Tools()
    run(tools, "Add a meeting with Ola to my calendar on Friday at 10", wrong)
    assert tools.calls[0][1]["start"] == "2026-12-18T10:00"


def test_an_event_without_a_time_asks_instead_of_guessing():
    tools = Tools()
    told, _ = run(
        tools, "Add a meeting with Ola to my calendar", {**ADD, "start_time": "", "date": ""}
    )
    assert told == SAY["en"]["need_event"]
    assert not tools.calls


def test_a_no_in_the_security_window_is_told_as_no():
    tools = Tools(outcomes={"create_event": ("denied", "denied_user")})
    told, _ = run(tools, "Додай у календар зустріч з Олею в п'ятницю о 10", ADD)
    assert told.startswith(SAY["uk"]["event_failed"])
    assert "Sandro" in told


# -- 3. move or cancel an event ---------------------------------------------------------


def test_an_event_moves_by_the_shift_from_its_own_start():
    tools = Tools({"list_events": EVENTS})
    state = State(events=EVENTS["events"])
    answer = {"id": "ev-1", "action": "move", "shift_minutes": 60, "weekday": "",
              "day_of_month": 0, "date": "", "start_time": ""}  # fmt: skip
    told, model = run(tools, "перенеси першу на годину пізніше", answer, state=state)
    assert tools.calls == [
        (
            "calendar_update_event",
            {"id": "ev-1", "calendar": "personal", "start": "2026-12-17T11:00"},
        )
    ]
    assert told == SAY["uk"]["event_moved"].format(
        title="Coffee with Ola", when="17.12.2026, 11:00"
    )
    # The model could only choose among the ids the calendar listed.
    assert model.asked[0][1]["properties"]["id"]["enum"] == ["ev-1", "ev-2", ""]


def test_an_id_the_model_made_up_changes_nothing():
    tools = Tools({"list_events": EVENTS})
    answer = {"id": "ev-999", "action": "cancel", "shift_minutes": 0, "weekday": "",
              "day_of_month": 0, "date": "", "start_time": ""}  # fmt: skip
    told, _ = run(tools, "Cancel the meeting with Marta in my calendar", answer)
    assert told == SAY["en"]["event_unclear"]
    assert tools.names() == ["calendar_list_events"]  # only the listing


def test_cancel_deletes_the_event_picked_and_forgets_it():
    tools = Tools({"list_events": EVENTS})
    state = State()
    answer = {"id": "ev-2", "action": "cancel", "shift_minutes": 0, "weekday": "",
              "day_of_month": 0, "date": "", "start_time": ""}  # fmt: skip
    told, _ = run(tools, "Cancel the meeting with Marta in my calendar", answer, state=state)
    assert tools.calls[-1] == ("calendar_delete_event", {"id": "ev-2", "calendar": "personal"})
    assert told == "Deleted from the calendar: Meeting with Marta."
    assert [e["id"] for e in state.events] == ["ev-1"]


def test_a_new_day_keeps_the_time_of_the_event():
    tools = Tools({"list_events": EVENTS})
    answer = {"id": "ev-2", "action": "move", "shift_minutes": 0, "weekday": "Friday",
              "day_of_month": 18, "date": "2026-12-18", "start_time": ""}  # fmt: skip
    run(tools, "Move the meeting with Marta in my calendar to Friday", answer)
    assert tools.calls[-1][1]["start"] == "2026-12-18T14:00"


def test_a_move_that_says_nothing_new_changes_nothing():
    tools = Tools({"list_events": EVENTS})
    answer = {"id": "ev-2", "action": "move", "shift_minutes": 0, "weekday": "",
              "day_of_month": 0, "date": "", "start_time": ""}  # fmt: skip
    told, _ = run(tools, "Move the meeting with Marta in my calendar", answer)
    assert told == SAY["en"]["event_not_changed"]
    assert tools.names() == ["calendar_list_events"]


# -- 4. a reminder -----------------------------------------------------------------------


def _reminder(**changes):
    return {"text": "call Ola", "in_minutes": 0, "weekday": "", "day_of_month": 0, "date": "",
            "time": "", "repeat": "", **changes}  # fmt: skip


def test_a_reminder_in_some_minutes():
    tools = Tools({"set": {"id": "r1", "text": "call Ola", "due": "2026-12-16T15:50+01:00"}})
    told, _ = run(tools, "Remind me in 20 minutes to call Ola", _reminder(in_minutes=20))
    assert tools.calls == [("reminders_set", {"text": "call Ola", "in_minutes": 20})]
    assert told == "I will remind you on 16.12.2026, 15:50: call Ola"


def test_a_clock_time_that_has_passed_today_rings_tomorrow():
    tools = Tools({"set": {"id": "r1", "text": "x", "due": "2026-12-17T09:00"}})
    run(tools, "Remind me at 9 to call Ola", _reminder(time="09:00"))
    assert tools.calls[0][1]["at"] == "2026-12-17T09:00"
    run(tools, "Remind me at 18:00 to call Ola", _reminder(time="18:00"))
    assert tools.calls[1][1]["at"] == "2026-12-16T18:00"


def test_a_repeat_is_passed_only_when_it_is_one_the_program_knows():
    tools = Tools({"set": {"id": "r1", "text": "x", "due": "2026-12-17T07:00"}})
    run(tools, "Remind me every weekday at 7 to run", _reminder(time="07:00", repeat="weekdays"))
    run(tools, "Remind me at 7 to run", _reminder(time="07:00", repeat="sometimes"))
    assert tools.calls[0][1]["repeat"] == "weekdays"
    assert "repeat" not in tools.calls[1][1]


@pytest.mark.parametrize(
    "answer",
    [
        _reminder(),  # no time at all
        _reminder(time="25:99"),
        _reminder(in_minutes=10**9),
        _reminder(text="  ", in_minutes=5),
    ],
)
def test_a_reminder_without_a_text_or_a_usable_time_asks(answer):
    tools = Tools()
    told, _ = run(tools, "Remind me about it", answer)
    assert told == SAY["en"]["need_reminder"]
    assert not tools.calls


# -- the model is not trusted ---------------------------------------------------------------


def test_a_model_that_answers_nonsense_leaves_the_calendar_alone():
    class Broken:
        def __call__(self, messages, schema):
            return "not json at all"

    tools = Tools({"list_events": EVENTS})
    told = "".join(
        Secretary(tools, Broken(), today=TODAY, user_turn=1, now=lambda: NOW).run(
            "Add a meeting with Ola to my calendar on Friday at 10"
        )
    )
    assert told == SAY["en"]["need_event"]
    assert not tools.calls


def test_every_language_has_every_sentence():
    assert set(SAY) == set(SAY["en"] and SAY) and len(SAY) == 15
    for lang, say in SAY.items():
        assert set(say) == set(SAY["en"]), lang
        assert all(isinstance(v, str) and v for v in say.values()), lang
    for key in ("event_added", "event_moved", "event_deleted", "reminder_set"):
        placeholders = {k: set(v[key].replace("}", "{").split("{")[1::2]) for k, v in SAY.items()}
        assert all(p == placeholders["en"] for p in placeholders.values()), key


def test_the_fixed_sentences_follow_the_language_of_the_message():
    assert secretary.language("Що в мене в календарі завтра?") == "uk"
    assert secretary.language("¿Qué tengo mañana en el calendario?") == "es"
