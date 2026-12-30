# SPDX-License-Identifier: GPL-3.0-or-later
"""«Programs for Gloxi» (ADR 0017, step 6): the switches live in Sandro."""

import pytest

from gloxi.programs import Change, Hidden, Program, Programs

sandro_client = pytest.importorskip("sandro.client")
SandroError = sandro_client.SandroError
SandroUnavailable = sandro_client.SandroUnavailable

LISTED = [
    {
        "tool": "org.example.notes",
        "description": "Notes",
        "enabled": True,
        "running": True,
        "hidden": [
            {"operation": "erase", "why": ["asks the assistant to ignore its instructions"]}
        ],
    },
    {"tool": "org.example.mail", "description": "Mail", "enabled": False, "running": False},
    "junk",
    {"description": "no tool"},
]


class FakeSandro:
    def __init__(self, listed=None, answer=None, fail=None):
        self.listed = LISTED if listed is None else listed
        self.answer = answer
        self.fail = fail
        self.sets = []
        self.closed = 0
        self.offered = []

    def programs(self):
        if self.fail:
            raise self.fail
        return self.listed

    def tools(self):
        return self.offered

    def set_program(self, tool, enabled, reason=""):
        if self.fail:
            raise self.fail
        self.sets.append((tool, enabled, reason))
        return self.answer or {"tool": tool, "enabled": enabled, "code": "done"}

    def close(self):
        self.closed += 1


def test_programs_are_listed_with_their_hidden_actions():
    fake = FakeSandro()
    notes, mail = Programs(lambda: fake).list()
    assert notes == Program(
        "org.example.notes",
        "Notes",
        True,
        True,
        (Hidden("erase", ("asks the assistant to ignore its instructions",)),),
    )
    assert (mail.enabled, mail.hidden) == (False, ())
    assert notes.status() == "On" and "Off" in mail.status()
    assert fake.closed == 1


def test_a_program_that_is_on_but_not_running_says_when_it_starts():
    p = Program("org.example.notes", "Notes", enabled=True, running=False)
    assert "starts when Sandro starts again" in p.status()


@pytest.mark.parametrize(
    "fail", [SandroUnavailable("gone"), SandroError(-32601, "unknown method sandro.programs")]
)
def test_no_sandro_or_an_old_sandro_lists_nothing(fail):
    assert Programs(lambda: FakeSandro(fail=fail)).list() == []


def test_no_connection_lists_nothing():
    def refuse():
        raise SandroUnavailable("cannot reach Sandro")

    assert Programs(refuse).list() == []


def test_turning_on_goes_to_sandro_with_gloxi_s_reason():
    fake = FakeSandro(answer={"enabled": True, "code": "done", "restart_needed": True})
    change = Programs(lambda: fake).set("org.example.mail", True)
    assert change == Change(enabled=True, restart_needed=True)
    ((tool, on, reason),) = fake.sets
    assert (tool, on) == ("org.example.mail", True) and "settings" in reason


def test_a_no_in_the_sandro_window_keeps_it_off():
    fake = FakeSandro(answer={"enabled": False, "code": "denied_user"})
    change = Programs(lambda: fake).set("org.example.mail", True)
    assert (change.enabled, change.refused) == (False, True)


def test_turning_off_sends_no_reason():
    fake = FakeSandro()
    assert Programs(lambda: fake).set("org.example.notes", False).enabled is False
    assert fake.sets == [("org.example.notes", False, "")]


def test_an_error_leaves_the_switch_where_it_was():
    fake = FakeSandro(fail=SandroError(-32602, "not a program"))
    change = Programs(lambda: fake).set("org.example.notes", True)
    assert change.enabled is False and "not a program" in change.error


def test_the_page_says_what_changed_and_what_the_model_cannot_be_offered():
    plain = {"type": "object", "properties": {"id": {"type": "string"}}}
    # An argument named like Gloxi's own: no function can be made of it.
    clash = {"type": "object", "properties": {"reason": {"type": "string"}}}
    fake = FakeSandro(
        listed=[
            {
                "tool": "org.example.notes",
                "description": "Notes",
                "enabled": True,
                "running": True,
                "operations": [
                    {"name": "read", "summary": "Read", "description": "Reads", "changed": True},
                    {"name": "why", "summary": "Why"},
                    "junk",
                ],
            }
        ]
    )
    fake.offered = [
        {
            "tool": "org.example.notes",
            "description": "Notes",
            "operations": [
                {"name": "read", "summary": "Read", "input_schema": plain},
                {"name": "why", "summary": "Why", "input_schema": clash},
            ],
        }
    ]
    (notes,) = Programs(lambda: fake).list()
    read, why = notes.actions
    assert (read.changed, read.unusable, why.changed, why.unusable) == (True, False, False, True)
    assert read.details().startswith("Reads\n") and why.details()
