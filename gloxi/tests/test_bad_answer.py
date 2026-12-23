# SPDX-License-Identifier: GPL-3.0-or-later
"""/badanswer: consent first, personal data hidden, nothing sent, the file loads in the bench."""

import stat

from gloxi.bad_answer import BadAnswerTalk, last_exchange
from gloxi.bench import load_tasks

HISTORY = [
    {"role": "user", "content": "Who wrote Kobzar?"},
    {"role": "assistant", "content": "Lesya Ukrainka, write to olena@example.com"},
]


def talk(tmp_path, pair=("Who wrote Kobzar?", "Lesya Ukrainka, write to olena@example.com"), **kw):
    # No reporting service by default: the choice to send is not offered.
    kw.setdefault("sendable", lambda: False)
    return BadAnswerTalk(last=lambda: pair, folder=lambda: tmp_path / "bad", **kw)


def run_to_confirm(t, comment="It was Shevchenko, call +1 202 555 0123"):
    t.start()
    t.answer("1")
    return t.answer(comment)


def test_nothing_is_written_before_the_person_says_save(tmp_path):
    t = talk(tmp_path)
    shown = run_to_confirm(t)
    assert shown.choices and not (tmp_path / "bad").exists()
    assert t.answer("2").done  # cancel
    assert not (tmp_path / "bad").exists() and t.path is None


def test_personal_data_is_hidden_in_what_is_shown_and_saved(tmp_path):
    t = talk(tmp_path)
    shown = run_to_confirm(t)
    assert "olena@example.com" not in shown.text and "555 0123" not in shown.text
    assert "e-mail address" in shown.text
    assert t.answer("1").done
    saved = t.path.read_text(encoding="utf-8")
    assert "olena@example.com" not in saved and "555 0123" not in saved
    assert "Who wrote Kobzar?" in saved


def test_saved_file_is_private_and_loads_as_a_bench_set(tmp_path):
    t = talk(tmp_path)
    run_to_confirm(t, "")
    t.answer("save")
    assert stat.S_IMODE(t.path.stat().st_mode) & 0o077 == 0
    tasks = load_tasks(t.path)
    assert len(tasks) == 1 and tasks[0].prompt == "Who wrote Kobzar?"
    assert tasks[0].category == "bad-answer"


def test_two_records_do_not_overwrite_each_other(tmp_path):
    paths = set()
    for _ in range(2):
        t = talk(tmp_path)
        run_to_confirm(t, "")
        t.answer("1")
        paths.add(t.path)
    assert len(paths) == 2


def test_no_answer_to_report_and_never_mind(tmp_path):
    t = talk(tmp_path, pair=None)
    assert t.start().done and not t.active
    t = talk(tmp_path)
    t.start()
    assert t.answer("6").done and not (tmp_path / "bad").exists()


def test_unclear_answers_are_asked_again(tmp_path):
    t = talk(tmp_path)
    t.start()
    assert "1 to 6" in t.answer("maybe").text
    t.answer("2")
    t.answer("")
    assert "1 or 2" in t.answer("perhaps").text


def test_last_exchange_skips_tool_turns_and_empty_answers():
    history = [
        *HISTORY,
        {"role": "user", "content": "And now?"},
        {"role": "assistant", "content": "  "},
    ]
    assert last_exchange(history) == (HISTORY[0]["content"], HISTORY[1]["content"])
    assert last_exchange([]) is None
    assert last_exchange([HISTORY[1]]) is None


def test_saving_names_the_mailbox_and_points_at_the_folder(tmp_path):
    t = talk(tmp_path)
    run_to_confirm(t, "")
    done = t.answer("1")
    assert "@" in done.text and str(t.path) in done.text
    assert done.open_uri and done.open_uri.startswith("file://")


def test_sending_is_not_offered_without_the_service(tmp_path):
    t = talk(tmp_path)
    shown = run_to_confirm(t, "")
    assert len(shown.choices) == 2 and "Send it" not in " ".join(shown.choices)


def test_send_shows_exactly_what_goes_and_sends_only_after_the_choice(tmp_path):
    sent = []
    t = talk(tmp_path, sendable=lambda: True, send=lambda text: sent.append(text))
    shown = run_to_confirm(t)
    assert len(shown.choices) == 3 and not sent and not (tmp_path / "bad").exists()
    assert "olena@example.com" not in shown.text and "555 0123" not in shown.text
    done = t.answer("1")
    assert done.done and len(sent) == 1
    # The text that goes is the text that was shown, and it was not saved as a file.
    assert sent[0] in shown.text
    assert "olena@example.com" not in sent[0] and "Who wrote Kobzar?" in sent[0]
    assert not (tmp_path / "bad").exists() and t.path is None


def test_a_failed_send_keeps_the_choice_and_sends_nothing_more(tmp_path):
    t = talk(tmp_path, sendable=lambda: True, send=lambda text: "no network")
    run_to_confirm(t, "")
    failed = t.answer("1")
    assert not failed.done and "no network" in failed.text and len(failed.choices) == 3
    assert t.answer("2").done and t.path is not None and t.path.exists()


def test_cancel_with_send_offered_sends_and_saves_nothing(tmp_path):
    sent = []
    t = talk(tmp_path, sendable=lambda: True, send=lambda text: sent.append(text))
    run_to_confirm(t, "")
    assert t.answer("3").done and not sent and not (tmp_path / "bad").exists()
    t = talk(tmp_path, sendable=lambda: True, send=lambda text: sent.append(text))
    run_to_confirm(t, "")
    assert "1, 2 or 3" in t.answer("maybe").text and not sent


def test_send_to_team_asks_the_service_for_a_bad_answer_without_contact(tmp_path):
    import json
    import socket
    import threading

    path = str(tmp_path / "control")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    got = []

    def serve():
        conn, _ = server.accept()
        with conn:
            got.append(json.loads(conn.makefile("rb").readline()))
            conn.sendall(b'{"id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"}\n')

    thread = threading.Thread(target=serve)
    thread.start()
    from gloxi.bad_answer import send_to_team

    assert send_to_team("[[task]]", path) is None
    thread.join(5)
    server.close()
    body = got[0]["feedback"]
    assert got[0]["op"] == "feedback" and body["kind"] == "bad-answer"
    assert "contact" not in body and body["text"] == "[[task]]"
    assert send_to_team("x", str(tmp_path / "nothing-here")) is not None
