# SPDX-License-Identifier: GPL-3.0-or-later
"""The day card in the scheduled digest, and the weekly offer to tidy Downloads."""

import contextlib
import re
from dataclasses import replace
from datetime import datetime, time
from pathlib import Path

import pytest
from test_morning_digest import GOOD_BACKUP, PROGRAMS, Tools
from test_schedule import Notes, service
from test_tools import Connector, args, tools

from gloxi import morning_digest, schedule, tidy_flow
from gloxi.service import deliver_schedule
from gloxi.tools import REMINDERS_TOOL, WEATHER_TOOL, ToolOutcome

# 21.12.2026 is a Monday.
MONDAY = datetime(2026, 12, 21, 12, 0)
CARD = PROGRAMS | {
    (REMINDERS_TOOL, "list"): "reminders_list",
    (WEATHER_TOOL, "weather_forecast"): "weather_forecast",
}
FORECAST = {
    "place_name": "Валенсія",
    "days": [{"temperature_min_c": 8.2, "temperature_max_c": 15.4, "rain_chance_percent": 20}],
}
REMINDERS = {
    "reminders": [
        {"text": "Pay the rent", "due": "2026-12-23T09:00+01:00"},
        {"text": "Renew the passport", "due": "2027-03-01T09:00+01:00"},
    ]
}


def day_card(tmp_path, *, may_fetch):
    store = schedule.Store(tmp_path / "schedule.json")
    store.save(time(8, 0), None)
    programs = Tools(
        {
            "status": GOOD_BACKUP,
            "hardware_health": {},
            "list_events": {"events": []},
            "list": REMINDERS,
            "weather_forecast": FORECAST,
        },
        programs=CARD,
    )
    view = Notes()
    svc = service(programs, view)
    svc.controller.conversation.may_fetch = lambda scope: may_fetch
    assert deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 5))
    return view.notes[0], [name for name, _ in programs.calls]


def test_the_digest_brings_the_weather_and_the_deadlines(tmp_path):
    note, calls = day_card(tmp_path, may_fetch=True)
    assert "8…15" in note and "Валенсія" in note and "20" in note
    assert "Pay the rent" in note and "passport" not in note
    assert "weather_forecast" in calls


def test_without_consent_nothing_goes_to_the_internet(tmp_path):
    note, calls = day_card(tmp_path, may_fetch=False)
    assert "weather_forecast" not in calls and "internet" in note
    assert "Pay the rent" in note


@pytest.mark.parametrize(
    "text",
    [
        "Щоп'ятниці о 17 пропонуй розібрати завантаження",
        "Every Friday at 17 suggest tidying up my downloads",
        "Cada viernes a las 17 propón ordenar las descargas",
        "W każdy piątek o 17 zaproponuj posprzątać pobrane",
        "Jeden Freitag um 17 schlage vor die Downloads aufzuräumen",
        "Chaque vendredi à 17 propose de ranger les téléchargements",
        "Ogni venerdì alle 17 proponi di riordinare i download",
        "Toda sexta às 17 sugere organizar as transferências",
        "Cada divendres a les 17 proposa endreçar les baixades",
    ],
)
def test_a_weekly_offer_is_read(text):
    assert schedule.parse(text) == schedule.Request("tidy", time(17, 0), day=4)


@pytest.mark.parametrize(
    "text",
    [
        "Розбери завантаження",
        "Tidy up Downloads",
        "Tidy my downloads from last week",
        "Розбери завантаження за цей тиждень",
        "Write Ann that I tidy my downloads every week",
        "Every Friday at 17 send the downloads to Ann",
    ],
)
def test_a_tidy_for_now_stays_with_the_tidy_flow(text):
    assert schedule.parse(text) is None


@pytest.mark.parametrize("lang", sorted(schedule.SAY))
def test_the_phrases_offered_work(lang):
    say = schedule.SAY[lang]
    off = re.findall(r'[«„"]\s?(.+?)\s?[»”“"]', say["tidy_set"])[-1]
    assert schedule.parse(off) == schedule.Request("tidy_off"), off
    for key in ("tidy_offer", "tidy_access"):
        said = re.findall(r'[«„"]\s?(.+?)\s?[»”“"]', say[key])[-1]
        folded = set(re.findall(r"\w+", schedule._fold(said)))
        assert schedule.parse(said) is None
        assert any(schedule._has(folded, s) for s in tidy_flow.TIDY_STEMS), said
        assert any(schedule._has(folded, s) for s in tidy_flow.DOWNLOAD_STEMS), said


class Folder:
    """The tools the weekly offer uses: one allowed folder and its plan."""

    def __init__(self, roots, moves):
        self.roots, self.moves, self.calls = roots, moves, []

    def unasked(self):
        return contextlib.nullcontext()

    def download_dir(self):
        return Path("/srv/sample/Downloads")

    def flow_ready(self, *names):
        return True

    def call_flow(self, name, arguments, paths, reason, user_turn):
        self.calls.append(name)
        plan = {"moves": self.moves}
        return ToolOutcome(
            operation=name,
            path=None,
            status="done",
            code="",
            message="",
            for_model="",
            label="x",
            result=plan,
        )


def offer(tmp_path, folder):
    store = schedule.Store(tmp_path / "schedule.json")
    schedule.handle(store, "Every Friday at 17 suggest tidying my downloads", "en", MONDAY)
    view = Notes()
    svc = service(folder, view)
    friday = datetime(2026, 12, 25, 17, 0)
    deliver_schedule(svc, store, friday)
    deliver_schedule(svc, store, friday.replace(minute=1))
    return view.notes


def test_the_offer_only_reads_the_plan(tmp_path):
    folder = Folder([Path("/srv/sample/Downloads")], [{"from": "a", "to": "b"}] * 3)
    notes = offer(tmp_path, folder)
    assert len(notes) == 1 and "3" in notes[0]
    assert folder.calls == ["tidy_plan"]


def test_a_tidy_folder_is_not_worth_a_note(tmp_path):
    assert offer(tmp_path, Folder([Path("/srv/sample/Downloads")], [])) == []


def test_a_schedule_never_asks_for_the_folder(tmp_path):
    folder = Folder([], [{"from": "a", "to": "b"}])
    notes = offer(tmp_path, folder)
    assert len(notes) == 1 and folder.calls == []


def test_only_a_schedule_tells_sandro_not_to_ask():
    connector = Connector()
    files = tools(connector)
    call = ("files_list", args(path="/home/u/Documents", reason="x"))
    with files.unasked():
        files.call(*call, user_turn=0)
    files.call(*call, user_turn=0)
    quiet, chat = connector.made[0].calls
    assert quiet["ask"] is False and "ask" not in chat


class Unallowed(Tools):
    """Sandro would have to ask about these: it refuses instead of opening a window."""

    def __init__(self, *args, unallowed, **kwargs):
        super().__init__(*args, **kwargs)
        self.unallowed = set(unallowed)

    def call(self, name, raw, *, user_turn):
        outcome = super().call(name, raw, user_turn=user_turn)
        if outcome.operation in self.unallowed:
            return replace(outcome, status="denied", code="denied_no_permission", result=None)
        return outcome


@pytest.mark.parametrize("fail", [(), ("status", "list")])
def test_what_needs_a_yes_is_left_out_with_one_line(tmp_path, fail):
    store = schedule.Store(tmp_path / "schedule.json")
    store.save(time(8, 0), None)
    programs = Unallowed(
        {"status": GOOD_BACKUP, "hardware_health": {}, "list_folders": {}, "list": REMINDERS},
        programs=CARD,
        fail=fail,
        unallowed=("list_events", "weather_forecast"),
    )
    view = Notes()
    svc = service(programs, view)
    svc.controller.conversation.may_fetch = lambda scope: True
    assert deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 5))
    note = view.notes[0]
    say = morning_digest.SAY["en"] if "Today:" in note else morning_digest.SAY["uk"]
    assert note.count(say["partial"]) == (1 if fail else 0)
    lines = [line for line in note.split("\n") if "Sandro" in line]
    assert len(lines) == 1 and lines[0].count(",") >= 1


def test_the_offer_says_how_to_allow_the_plan(tmp_path):
    class Refused(Folder):
        def call_flow(self, name, *args):
            done = super().call_flow(name, *args)
            return replace(done, status="denied", code="denied_no_permission", result=None)

    notes = offer(tmp_path, Refused([Path("/srv/sample/Downloads")], []))
    assert len(notes) == 1 and "Sandro" in notes[0]


@pytest.mark.parametrize(
    "text",
    [
        "Напиши листа Ані: щоранку о 8:00 показуй дайджест",
        "Мама просила: щоранку о 8:00 показуй дайджест",
        "My boss said: every morning at 8 show me the digest",
        "Ann wrote “stop the daily digest” to me",
        "Escribe a Ana: cada mañana a las 8 dame el resumen del día",
    ],
)
def test_quoted_words_do_not_turn_the_digest_on_or_off(text):
    assert schedule.parse(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Щоранку о 8:00 показуй дайджест",
        "Every morning at 8 show me the digest",
        "Cada mañana a las 8 dame el resumen del día",
        "Codziennie rano o 8 pokazuj podsumowanie dnia",
        "Jeden Morgen um 8 zeig mir die Tagesübersicht",
        "Chaque matin à 8 donne le bilan du jour",
        "Ogni mattina alle 8 dammi il riepilogo del giorno",
        "Toda manhã às 8 mostra o resumo do dia",
        "Cada matí a les 8 mostra el resum del dia",
    ],
)
def test_a_plain_digest_order_is_read(text):
    assert schedule.parse(text) == schedule.Request("set", time(8, 0))


def test_a_window_that_closes_meanwhile_gets_it_next_time(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    store.save(time(8, 0), None)
    programs = Tools({"status": GOOD_BACKUP, "hardware_health": {}})

    class Closing(Notes):
        def finish_answer(self, quiet=False):
            self.clients = False

    view = Closing()
    svc = service(programs, view)
    assert not deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 5))
    assert store.load()["last"] is None
    view.clients = True
    view.finish_answer = lambda quiet: None
    assert deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 6))
    assert store.load()["last"] == datetime(2026, 12, 21).date()


def test_the_whole_digest_is_in_one_language(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    store.save(time(8, 0), None)
    view = Notes()
    svc = service(Tools({"status": GOOD_BACKUP, "hardware_health": {}}), view)
    # The open window is English, whatever the service started with.
    svc.environ = {"LANGUAGE": "en_US.UTF-8"}
    svc.controller.conversation.ui_lang = "uk"
    assert deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 5))
    assert not re.search("[а-яіїє]", view.notes[0], re.IGNORECASE)
