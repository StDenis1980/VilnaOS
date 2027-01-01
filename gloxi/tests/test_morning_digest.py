# SPDX-License-Identifier: GPL-3.0-or-later
"""Morning digest: fixed steps, fixed sentences; a program that fails is said, not guessed."""

from __future__ import annotations

import contextlib
import json

import pytest

from gloxi.morning_digest import BACKUP_TOOL, SAY, MorningDigest, wants
from gloxi.tools import CALENDAR_TOOL, HARDWARE_TOOL, MAIL_TOOL, ToolOutcome

NOW = 1_800_000_000.0
DAY = 86400

EVENTS = {
    "events": [
        {"title": "Dentist", "start": "2026-12-10T10:30", "all_day": False},
        {"title": "Holiday\u202e", "start": "2026-12-10", "all_day": True},
    ]
}
GOOD_BACKUP = {"enabled": True, "last_backup": {"ok": True, "time": NOW - 3600}}
OLD_BACKUP = {"enabled": True, "last_backup": {"ok": True, "time": NOW - 5 * DAY}}
HEALTH = {"attention": [{"kind": "disk_almost_full", "mount": "/", "free_gib": 3.2}]}

PROGRAMS = {
    (CALENDAR_TOOL, "list_events"): "calendar_list_events",
    (BACKUP_TOOL, "status"): "backup_status",
    (HARDWARE_TOOL, "hardware_health"): "hardware_hardware_health",
    (MAIL_TOOL, "list_folders"): "mail_list_folders",
}


class Tools:
    def __init__(self, results, programs=None, fail=()):
        self.results = results
        self.programs = PROGRAMS if programs is None else programs
        self.fail = set(fail)
        self.calls: list[tuple[str, dict]] = []

    def function_for(self, tool, operation):
        return self.programs.get((tool, operation))

    def unasked(self):
        return contextlib.nullcontext()

    def call(self, name, raw, *, user_turn):
        args = json.loads(raw)
        assert args.pop("reason")
        self.calls.append((name, args))
        operation = next(op for (_, op), fn in self.programs.items() if fn == name)
        failed = operation in self.fail
        return ToolOutcome(
            operation=operation,
            path=None,
            status="error" if failed else "done",
            code="",
            message="",
            for_model="",
            label="x",
            result=None if failed else self.results.get(operation),
        )


def told(tools, text="Що на сьогодні? Дайджест"):
    return "".join(MorningDigest(tools, user_turn=1, now=lambda: NOW).run(text))


@pytest.mark.parametrize(
    "text",
    ["Дайджест на сьогодні", "Morning briefing", "Resumen de hoy", "Podsumowanie na dziś",
     "Zusammenfassung für heute", "Digest"],
)  # fmt: skip
def test_a_clear_request_starts_it(text):
    assert wants(Tools({}), text)


@pytest.mark.parametrize(
    "text",
    ["Привіт", "Підсумуй цей лист", "Resumen del correo de hoy", "Summary of the book",
     "Summary of my emails today", "Email digest",
     "Що таке дайджест тієї довгої статті яку я читав вчора ввечері на роботі"],
)  # fmt: skip
def test_other_requests_are_left_alone(text):
    assert not wants(Tools({}), text)


def test_nothing_to_read_means_no_digest():
    assert not wants(Tools({}, programs={}), "Morning briefing")


def test_events_and_problems_are_told_in_fixed_words():
    out = told(Tools({"list_events": EVENTS, "status": OLD_BACKUP, "hardware_health": HEALTH}))
    assert "10:30 Dentist" in out and "Holiday" in out and "\u202e" not in out
    assert "5" in out and "3.2" in out


def test_all_good_says_so():
    out = told(
        Tools({"list_events": {"events": []}, "status": GOOD_BACKUP, "hardware_health": {}}),
        "Morning briefing",
    )
    assert SAY["en"]["no_events"] in out and SAY["en"]["fine"] in out


def test_a_program_that_failed_is_said_not_guessed():
    out = told(
        Tools({"list_events": EVENTS, "status": GOOD_BACKUP}, fail={"hardware_health"}),
        "Morning briefing",
    )
    assert SAY["en"]["partial"] in out and "Dentist" in out


def test_every_language_has_every_sentence():
    keys = set(SAY["en"])
    assert all(set(v) == keys for v in SAY.values()) and len(SAY) == 15


def test_unread_mail_is_the_inbox_count_and_no_message_is_read():
    mail = {"folders": [{"folder": "Spam", "role": "junk", "unread": 40},
                        {"folder": "INBOX", "role": "inbox", "unread": 7}]}  # fmt: skip
    tools = Tools({"list_events": {"events": []}, "list_folders": mail})
    out = told(tools, "Morning briefing")
    assert "7" in out and "40" not in out
    # Reading a message would make Sandro warn about every program called after it.
    assert all("messages" not in name for name, _ in tools.calls)


def test_the_calendar_is_read_last_so_mail_needs_no_extra_consent():
    tools = Tools({"list_events": EVENTS, "list_folders": {"folders": []}})
    told(tools, "Morning briefing")
    names = [name for name, _ in tools.calls]
    assert names.index("calendar_list_events") == len(names) - 1


def test_a_short_spanish_request_is_answered_in_spanish():
    out = told(Tools({"list_events": {"events": []}, "status": GOOD_BACKUP}), "Resumen de hoy")
    assert SAY["es"]["no_events"] in out


def test_a_program_that_is_not_there_is_said_not_skipped():
    programs = {k: v for k, v in PROGRAMS.items() if k[0] != HARDWARE_TOOL}
    out = told(Tools({"list_events": EVENTS, "status": GOOD_BACKUP}, programs), "Morning briefing")
    assert SAY["en"]["partial"] in out


def test_a_small_boot_partition_is_not_a_problem():
    health = {"attention": [{"kind": "disk_almost_full", "mount": "/boot/efi", "free_gib": 0.1}]}
    out = told(Tools({"list_events": EVENTS, "hardware_health": health}), "Morning briefing")
    assert "/boot/efi" not in out


@pytest.mark.parametrize(
    ("text", "lang"),
    [("Resumo de hoje", "pt"), ("Resum d'avui", "ca"), ("Résumé du jour d'aujourd'hui", "fr")],
)
def test_neighbouring_languages_are_not_read_as_spanish(text, lang):
    out = told(Tools({"list_events": {"events": []}, "status": GOOD_BACKUP}), text)
    assert SAY[lang]["no_events"] in out
