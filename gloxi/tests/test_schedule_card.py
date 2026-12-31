# SPDX-License-Identifier: GPL-3.0-or-later
"""The day card in the scheduled digest, and the weekly offer to tidy Downloads."""

import re
from datetime import datetime, time
from pathlib import Path

import pytest
from test_morning_digest import GOOD_BACKUP, PROGRAMS, Tools
from test_schedule import Notes, service

from gloxi import schedule, tidy_flow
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
