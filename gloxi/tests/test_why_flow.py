# SPDX-License-Identifier: GPL-3.0-or-later
"""Why-does-it-not-work flow: fixed steps, fixed sentences; nothing found is said, not invented."""

from __future__ import annotations

import json

import pytest

from gloxi.morning_digest import BACKUP_TOOL
from gloxi.tools import HARDWARE_TOOL, ToolOutcome
from gloxi.why_flow import SAY, WhyFlow, wants

NOW = 1_800_000_000.0
PROGRAMS = {
    (HARDWARE_TOOL, "hardware_services"): "hw_services",
    (HARDWARE_TOOL, "hardware_health"): "hw_health",
    (BACKUP_TOOL, "status"): "backup_status",
}
FAILED = {"failed": [{"unit": "bluetooth.service", "scope": "system"}], "count": 1}
NONE_FAILED = {"failed": [], "count": 0}
DISK = {"attention": [{"kind": "disk_almost_full", "mount": "/", "free_gib": 2.1}]}
CLEAN = {"attention": []}
BACKUP_OK = {"enabled": True, "last_backup": {"ok": True, "time": NOW - 60}}


class Tools:
    def __init__(self, results, programs=None, fail=()):
        self.results = results
        self.programs = PROGRAMS if programs is None else programs
        self.fail = set(fail)
        self.calls = []

    def function_for(self, tool, operation):
        return self.programs.get((tool, operation))

    def call(self, name, raw, *, user_turn):
        assert json.loads(raw)["reason"]
        operation = next(op for (_, op), fn in self.programs.items() if fn == name)
        self.calls.append(operation)
        bad = operation in self.fail
        return ToolOutcome(
            operation=operation, path=None, status="error" if bad else "done", code="",
            message="", for_model="", label="x", result=None if bad else self.results[operation],
        )  # fmt: skip


def ok(**over):
    base = {"hardware_services": NONE_FAILED, "hardware_health": CLEAN, "status": BACKUP_OK}
    return {**base, **over}


def run(tools, text, ui_lang=None):
    return "".join(WhyFlow(tools, user_turn=1, ui_lang=ui_lang, now=lambda: NOW).run(text))


@pytest.mark.parametrize(
    "text",
    [
        "Чому щось не працює?",
        "Why is my computer slow?",
        "Why isn't it working",
        "¿Por qué no funciona mi ordenador?",
        "Dlaczego komputer wolno działa?",
        "Warum ist mein Rechner so langsam?",
        "Pourquoi mon ordinateur ne fonctionne pas ?",
        "Perché qualcosa non funziona?",
        "Por que o computador está lento?",
    ],
)
def test_wants_a_short_question_about_something_not_working(text):
    assert wants(Tools({}), text)


@pytest.mark.parametrize(
    "text",
    [
        "Why is the sky blue?",
        "The file is broken",
        "Чому лист не надіслано?",
        "Why is my email not working",
        "Open the settings",
        "Why is my computer slow and what should I buy next year for the office?",
        "",
    ],
)
def test_other_requests_are_left_alone(text):
    assert not wants(Tools({}), text)


def test_without_any_program_to_read_it_does_not_take_the_request():
    assert not wants(Tools({}, programs={}), "Why is my computer slow?")


def test_failed_services_and_a_full_disk_are_told_in_the_language_of_the_message():
    tools = Tools(ok(hardware_services=FAILED, hardware_health=DISK))
    text = run(tools, "¿Por qué no funciona mi ordenador?")
    assert "bluetooth.service" in text and "Poco espacio en /" in text
    assert tools.calls == ["hardware_services", "hardware_health", "status"]


def test_nothing_found_asks_what_is_wrong_and_does_not_invent_a_cause():
    text = run(Tools(ok()), "Why is my computer slow?")
    assert text == SAY["en"]["fine"]


def test_a_program_that_failed_is_said_once_next_to_what_was_found():
    tools = Tools(ok(hardware_services=FAILED), fail={"hardware_health"})
    text = run(tools, "Why is my computer slow?")
    assert "bluetooth.service" in text
    assert text.count("could not be read") == 1


def test_only_five_units_are_listed_and_the_rest_counted():
    many = {"failed": [{"unit": f"u{i}.service", "scope": "system"} for i in range(8)], "count": 12}
    text = run(Tools(ok(hardware_services=many)), "Why is my computer slow?")
    assert "u4.service" in text and "u5.service" not in text and "and 7 more" in text


def test_unit_names_are_one_plain_line():
    odd = {"failed": [{"unit": "a.service\n\u202eevil", "scope": "system"}], "count": 1}
    text = run(Tools(ok(hardware_services=odd)), "Why is my computer slow?")
    assert "\u202e" not in text and "\nevil" not in text


def test_every_language_has_every_sentence():
    keys = set(SAY["en"])
    assert all(set(v) == keys for v in SAY.values())
