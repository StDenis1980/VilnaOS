# SPDX-License-Identifier: GPL-3.0-or-later
"""The record of test builds (gloxi.usage_log) and sending it (gloxi.usage_share)."""

import json

import pytest
from fake_server import FakeLlamaServer
from helpers import ask, make_conversation
from test_gui_controller import RecordingView

from gloxi.gui.controller import ChatController
from gloxi.llm import ModelError
from gloxi.usage_log import UsageLog, summary
from gloxi.usage_share import MAX_CHARS, UsageShare

SECRET = "таємний план для anna@example.org"


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


def make(tmp_path, *, taken=True):
    clock = Clock()
    log = UsageLog(tmp_path / "usage.jsonl", clock=clock)
    posted: list[str] = []

    def post(text):
        posted.append(text)
        return (f"id-{len(posted)}", None) if taken else (None, "HTTP 500")

    share = UsageShare(log, post=post, delete=lambda ids: None, clock=clock, test_build=True)
    return log, share, clock, posted


def message(log, clock, seconds=1):
    clock.now += seconds
    turn = log.turn()
    turn.said("ok")
    log.write(turn, None)


def test_a_message_is_recorded_without_any_of_its_text(tmp_path):
    log = UsageLog(tmp_path / "usage.jsonl")
    conv = make_conversation(FakeLlamaServer("секретна відповідь"))
    conv.usage_log = log
    ask(conv, SECRET)
    (record,) = log.read()
    assert record["path"] == "model"
    assert record["first_s"] is not None
    assert not record["empty"]
    text = log.path.read_text(encoding="utf-8")
    assert "anna" not in text and "таємний" not in text and "секретна" not in text


def test_a_failed_answer_keeps_only_the_type_of_the_error(tmp_path):
    log = UsageLog(tmp_path / "usage.jsonl")
    conv = make_conversation(FakeLlamaServer(status=500))
    conv.usage_log = log
    with pytest.raises(ModelError):
        ask(conv, SECRET)
    (record,) = log.read()
    assert record["error"] == "ModelError"
    assert record["empty"]
    assert "ModelError" in summary(log.read())


def test_nothing_goes_without_a_yes_and_nothing_from_before_it(tmp_path):
    log, share, clock, posted = make(tmp_path)
    message(log, clock)
    assert share.send() is None and not posted
    share.start()
    clock.now += 1
    share.answer("1")
    assert share.send() is None and not posted  # the older line stays here
    message(log, clock)
    share.send()
    assert len(posted) == 1
    assert len(posted[0].splitlines()) == 2  # the heading and the one new line


def test_a_no_is_remembered_and_nothing_goes(tmp_path):
    log, share, clock, posted = make(tmp_path)
    share.start()
    share.answer("2")
    message(log, clock)
    share.send_if_due()
    assert not share.offer() and not posted


def test_long_backlog_goes_in_pieces_without_losing_lines(tmp_path):
    log, share, clock, posted = make(tmp_path)
    share.answer("1")
    for _i in range(150):
        message(log, clock)
    share.send()
    assert len(posted) > 1
    assert all(len(text) <= MAX_CHARS for text in posted)
    assert sum(len(text.splitlines()) - 1 for text in posted) == 150
    assert share.pending() == []


def test_a_server_that_is_down_is_asked_once_a_day(tmp_path):
    log, share, clock, posted = make(tmp_path, taken=False)
    share.answer("1")
    message(log, clock)
    assert share.send() == "HTTP 500"
    assert share.pending()  # nothing is lost
    share._keep(last=clock.now)
    assert not share.due()
    clock.now += 90_000
    assert share.due()


def test_forget_deletes_what_was_sent_and_stops(tmp_path):
    log, share, clock, posted = make(tmp_path)
    deleted: list[list[str]] = []
    share.delete = lambda ids: deleted.append(ids)
    share.answer("1")
    message(log, clock)
    share.send()
    assert share.forget() is None
    assert deleted == [["id-1"]]
    assert share.consent() is False and share.sent_ids() == []


def test_a_damaged_state_file_means_no_consent(tmp_path):
    _log, share, _clock, _posted = make(tmp_path)
    share.path.write_text("{not json", encoding="utf-8")
    assert share.consent() is None and share.pending() == []
    share.path.write_text(json.dumps([1]), encoding="utf-8")
    assert share.consent() is None


def test_the_window_asks_on_start_and_takes_the_answer(tmp_path):
    conv = make_conversation(FakeLlamaServer("ok"))
    conv.usage_log = UsageLog(tmp_path / "usage.jsonl")
    view = RecordingView()
    controller = ChatController(conv, view, runner=lambda job: job())
    controller.usage.test_build = True
    assert controller.offer_intro()
    assert "/stats" in view.answer()
    assert controller.submit("1")
    assert controller.usage.consent() is True
    assert not controller.usage.offer()
