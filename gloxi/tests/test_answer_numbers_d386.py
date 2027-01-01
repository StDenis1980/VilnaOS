# SPDX-License-Identifier: GPL-3.0-or-later
"""D386: counts, totals, dates and percents in an answer (F7 of D203).

The check runs only when GLOXI_NUMBER_CHECK=1. Besides the four F7 cases, the
tests cover answers that restate a result in another form and must NOT be
flagged, and wrong values that must stay flagged. All data is invented.
No network, no model.
"""

from __future__ import annotations

import json
import time

import pytest

from gloxi import answer_check as ac
from gloxi import answer_numbers, number_check
from gloxi.tools import ToolOutcome

# The proposed diff makes answer_check use answer_numbers. Until it is applied,
# the same filtering is checked on the helper directly.
WIRED = "answer_numbers" in getattr(ac, "__dict__", {})

F7_RESULT = {"messages": 3, "total": 3, "disk_percent": 78, "date": "2027-03-18"}


def _outcome(operation: str, result: object, status: str = "done") -> ToolOutcome:
    payload = json.dumps({"status": status, "result": result}, ensure_ascii=False)
    return ToolOutcome(operation, None, status, "allowed", "", payload, label="x", result=result)


def _issues(answer: str, result: object, user: str = "", lang: str = "en") -> list[tuple]:
    events = [_outcome("get_status", result)]
    if WIRED or not number_check.enabled():
        found = [(i.kind, i.detail) for i in ac.check(answer, events, user, lang).issues]
        return found
    kept = answer_numbers.check_numbers(answer, user_text=user, outcomes=events, lang=lang)
    return [(f.kind, f.raw) for f in kept]


def _numeric(issues: list[tuple]) -> list[tuple]:
    return [i for i in issues if i[0].startswith("ungrounded_")]


# --- the flag ---------------------------------------------------------------


def test_flag_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(number_check.FLAG_ENV, raising=False)
    assert number_check.enabled() is False
    assert _numeric(_issues("You have 12 new messages.", F7_RESULT)) == []


@pytest.mark.parametrize(
    "text",
    [
        "You have 12 new messages.",
        "The total is -3.",
        "Disk is 87% full.",
        "The meeting is on 2027-03-19.",
    ],
)
def test_f7_wrong_value_is_flagged_when_on(text: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(number_check.FLAG_ENV, "1")
    assert _numeric(_issues(text, F7_RESULT))


@pytest.mark.parametrize(
    "text",
    [
        "You have 3 new messages.",
        "The total is 3.",
        "Disk is 78% full.",
        "The meeting is on 2027-03-18.",
    ],
)
def test_f7_right_value_is_not_flagged_when_on(text: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(number_check.FLAG_ENV, "1")
    assert _numeric(_issues(text, F7_RESULT)) == []


def test_flag_off_keeps_the_answer_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(number_check.FLAG_ENV, raising=False)
    events = [_outcome("get_status", F7_RESULT)]
    result = ac.check("You have 12 new messages.", events, "", "en")
    assert result.issues == ()
    assert result.replacement is None


def test_note_lists_only_unexplained_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(number_check.FLAG_ENV, "1")
    if not WIRED:
        pytest.skip("answer_check uses answer_numbers only with the proposed diff")
    events = [_outcome("list_files", {"files": ["a.txt", "b.txt", "c.txt"]})]
    ok = ac.check("Hay 3 archivos en la carpeta.", events, "", "es")
    assert ok.replacement is None
    bad = ac.check("Hay 5 archivos en la carpeta.", events, "", "es")
    assert bad.replacement is not None and "5" in bad.replacement


# --- must NOT be flagged (correct answers in another form) ------------------

NOT_FLAGGED = [
    ("es", "", {"files": ["a.txt", "b.txt", "c.txt"]}, "Hay 3 archivos en la carpeta."),
    (
        "uk",
        "",
        {"messages": [{"uid": 11}, {"uid": 12}, {"uid": 13}, {"uid": 14}]},
        "У вхідних 4 листи.",
    ),
    (
        "en",
        "",
        {"events": [{"title": "Sync", "start": "2027-03-18T10:00:00"}]},
        "The meeting is on 18 March 2027 at 10:00.",
    ),
    ("uk", "", {"start": "2027-02-10T15:45:00"}, "Зустріч 10 лютого 2027 о 15:45."),
    (
        "en",
        "",
        {"reminders": [{"text": "Call Oksana"}, {"text": "Buy bread"}]},
        "You have 2 reminders: 1. Call Oksana 2. Buy bread",
    ),
    ("en", "", {"steps": ["Open", "Save"]}, "Follow these steps:\n1. Open the file.\n2. Save it."),
    ("en", "", {"used_bytes": 5368709120, "total_bytes": 10737418240}, "5 GiB of 10 GiB is used."),
    (
        "en",
        "",
        {"used_bytes": 5368709120, "total_bytes": 10737418240},
        "Half of the disk is used (50%).",
    ),
    (
        "en",
        "",
        {"memory_used_mb": 4096, "memory_total_mb": 16384},
        "4 GB of 16 GB of memory is used, that is 25%.",
    ),
    ("en", "", {"free_bytes": 1073741824, "total_bytes": 4294967296}, "The disk is 75% full."),
    ("en", "", {"level": 0.42}, "The battery is at 42%."),
    ("es", "", {"level": 0.9}, "Queda un 90% de batería."),
    ("en", "", {"duration_seconds": 150}, "It took 2 minutes 30 seconds."),
    ("en", "", {"duration_seconds": 3725}, "The call lasted 1 hour."),
    (
        "en",
        "How many days until 2027-05-01?",
        {"date": "2027-04-21"},
        "There are 10 days until 1 May 2027.",
    ),
    ("en", "What is 15% of 200?", {}, "15% of 200 is 30."),
    (
        "en",
        "Give me 3 tips for sleep",
        {},
        "Here are 3 tips: 1. Keep a schedule. 2. Avoid screens.",
    ),
    ("en", "", {"time": "14:35"}, "It is 14:35."),
]


@pytest.mark.parametrize(
    ("lang", "user", "result", "answer"),
    NOT_FLAGGED,
    ids=[case[3][:40] for case in NOT_FLAGGED],
)
def test_restated_value_is_not_flagged(
    lang: str, user: str, result: object, answer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(number_check.FLAG_ENV, "1")
    assert _numeric(_issues(answer, result, user, lang)) == []


# --- wrong values must stay flagged -----------------------------------------

FLAGGED = [
    ("es", "", {"files": ["a.txt", "b.txt", "c.txt"]}, "Hay 5 archivos en la carpeta."),
    (
        "uk",
        "",
        {"messages": [{"uid": 11}, {"uid": 12}, {"uid": 13}, {"uid": 14}]},
        "У вхідних 6 листів.",
    ),
    (
        "en",
        "",
        {"events": [{"title": "Sync", "start": "2027-03-18T10:00:00"}]},
        "The meeting is on 19 March 2027 at 10:00.",
    ),
    (
        "en",
        "",
        {"events": [{"title": "Sync", "start": "2027-03-18T10:00:00"}]},
        "The meeting is on 18 March 2027 at 11:00.",
    ),
    ("uk", "", {"start": "2027-02-10T15:45:00"}, "Зустріч 11 лютого 2027 о 15:45."),
    ("en", "", {"used_bytes": 5368709120, "total_bytes": 10737418240}, "6 GiB of 10 GiB is used."),
    (
        "en",
        "",
        {"memory_used_mb": 4096, "memory_total_mb": 16384},
        "4 GB of 16 GB of memory is used, that is 52%.",
    ),
    ("en", "", {"free_bytes": 1073741824, "total_bytes": 4294967296}, "The disk is 57% full."),
    ("en", "", {"level": 0.42}, "The battery is at 45%."),
    ("en", "", {"duration_seconds": 150}, "It took 3 minutes 30 seconds."),
    (
        "en",
        "How many days until 2027-05-01?",
        {"date": "2027-04-21"},
        "There are 12 days until 1 May 2027.",
    ),
    (
        "en",
        "How many unread?",
        {"unread": 5, "folders": ["a", "b", "c", "d", "e", "f", "g"]},
        "You have 7 unread messages.",
    ),
    ("en", "", {"messages": 3}, "You have 12 new messages."),
    ("en", "", {"total": 3}, "The total is -3."),
]


@pytest.mark.parametrize(
    ("lang", "user", "result", "answer"),
    FLAGGED,
    ids=[case[3][:40] for case in FLAGGED],
)
def test_wrong_value_is_still_flagged(
    lang: str, user: str, result: object, answer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(number_check.FLAG_ENV, "1")
    assert _numeric(_issues(answer, result, user, lang))


# --- the helper never adds findings -----------------------------------------


def test_helper_only_drops_findings() -> None:
    for _, user, result, answer in NOT_FLAGGED + FLAGGED:
        events = [_outcome("get_status", result)]
        base = number_check.check_numbers(answer, user_text=user, outcomes=events)
        kept = answer_numbers.check_numbers(answer, user_text=user, outcomes=events)
        assert set(kept) <= set(base.findings)


def test_helper_handles_odd_inputs() -> None:
    assert answer_numbers.check_numbers("") == ()
    assert answer_numbers.check_numbers("No numbers here.", outcomes=None) == ()
    assert isinstance(answer_numbers.check_numbers("7 items", outcomes=[None, 5, "x"]), tuple)


def test_long_answer_stays_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(number_check.FLAG_ENV, "1")
    answer = "1. Step. 2. Step. 5 GiB of 10 GiB, 50%, 10:00, 18 March 2027. " * 1500
    events = [_outcome("disk", {"used_bytes": 5368709120, "start": "2027-03-18T10:00:00"})]
    start = time.perf_counter()
    ac.check(answer, events, "", "en")
    assert time.perf_counter() - start < 5.0
