# SPDX-License-Identifier: GPL-3.0-or-later
"""/badanswer: consent first, personal data hidden, nothing sent, the file loads in the bench."""

import stat

from gloxi.bad_answer import BadAnswerTalk, last_exchange
from gloxi.bench import load_tasks

HISTORY = [
    {"role": "user", "content": "Who wrote Kobzar?"},
    {"role": "assistant", "content": "Lesya Ukrainka, write to olena@example.com"},
]


def talk(tmp_path, pair=("Who wrote Kobzar?", "Lesya Ukrainka, write to olena@example.com")):
    return BadAnswerTalk(last=lambda: pair, folder=lambda: tmp_path / "bad")


def run_to_confirm(t, comment="It was Shevchenko, call +380 67 123 45 67"):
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
    assert "olena@example.com" not in shown.text and "123 45 67" not in shown.text
    assert "e-mail address" in shown.text
    assert t.answer("1").done
    saved = t.path.read_text(encoding="utf-8")
    assert "olena@example.com" not in saved and "123 45 67" not in saved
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
