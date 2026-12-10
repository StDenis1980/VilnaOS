# SPDX-License-Identifier: GPL-3.0-or-later
"""Morning digest: fixed steps, fixed sentences; a program that fails is said, not guessed."""

from __future__ import annotations

import json

import pytest

from gloxi.morning_digest import BACKUP_TOOL, SAY, MorningDigest, wants
from gloxi.tools import CALENDAR_TOOL, HARDWARE_TOOL, MAIL_TOOL, ToolOutcome

NOW = 1_800_000_000.0
DAY = 86400

EVENTS = {
    "events": [
        {"title": "Dentist", "start": "2026-12-10T10:30", "all_day": False},
        {"title": "Holiday‮", "start": "2026-12-10", "all_day": True},
    ]
}
GOOD_BACKUP = {"enabled": True, "last_backup": {"ok": True, "time": NOW - 3600}}
OLD_BACKUP = {"enabled": True, "last_backup": {"ok": True, "time": NOW - 5 * DAY}}
HEALTH = {"attention": [{"kind": "disk_almost_full", "mount": "/", "free_gib": 3.2}]}

PROGRAMS = {
    (CALENDAR_TOOL, "list_events"): "calendar_list_events",
    (BACKUP_TOOL, "status"): "backup_status",
    (HARDWARE_TOOL, "hardware_health"): "hardware_hardware_health",
    (MAIL_TOOL, "list_messages"): "mail_list_messages",
}


class Tools:
    def __init__(self, results, programs=None, fail=()):
        self.results = results
        self.programs = PROGRAMS if programs is None else programs
        self.fail = set(fail)
        self.calls: list[tuple[str, dict]] = []

    def function_for(self, tool, operation):
        return self.programs.get((tool, operation))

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
     "Що таке дайджест тієї довгої статті яку я читав вчора ввечері на роботі"],
)  # fmt: skip
def test_other_requests_are_left_alone(text):
    assert not wants(Tools({}), text)


def test_nothing_to_read_means_no_digest():
    assert not wants(Tools({}, programs={}), "Morning briefing")


def test_events_and_problems_are_told_in_fixed_words():
    out = told(Tools({"list_events": EVENTS, "status": OLD_BACKUP, "hardware_health": HEALTH}))
    assert "10:30 Dentist" in out and "Holiday" in out and "‮" not in out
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


def test_unread_mail_is_a_count_without_senders_or_subjects():
    mail = {"total": 7, "messages": [{"uid": 1, "from": "Eve", "subject": "Secret plan"}]}
    out = told(Tools({"list_events": {"events": []}, "list_messages": mail}), "Morning briefing")
    assert "7" in out and "Eve" not in out and "Secret" not in out
