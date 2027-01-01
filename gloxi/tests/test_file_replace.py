# SPDX-License-Identifier: GPL-3.0-or-later
"""A change to a file replaces one place and keeps the rest (#952)."""

from __future__ import annotations

import json

import pytest

from gloxi import file_read, file_replace, move_guard
from gloxi.tools import FileTools

NOTE = "Зустріч з Олею 3 січня о 10:00\r\nКупити каву\r\n"


def test_only_the_named_place_changes():
    new, why = file_replace.apply(NOTE, "3 січня", "7 січня", "Зміни дату на 7 січня")
    assert why == ""
    before, after = NOTE.encode().split("3 січня".encode())
    assert new.encode() == before + "7 січня".encode() + after


@pytest.mark.parametrize(
    "old,new",
    [
        ("5 січня", "7 січня"),  # not there
        ("а", "б"),  # there more than once, never as a word of its own
        ("Зустріч з Олею 3 січня", "Зустріч з Олеєю 7 січня"),  # a name misspelt
        ("3 січня", "3 січня"),
    ],
)
def test_a_doubtful_change_changes_nothing(old, new):
    changed, why = file_replace.apply(NOTE, old, new, "Зміни дату на 7 січня")
    assert changed is None and "nothing was changed" in why


def test_a_part_of_a_number_is_not_the_number():
    changed, _ = file_replace.apply("13 May\n", "3 May", "7 May")
    assert changed is None


def test_a_name_the_person_asked_for_is_written():
    changed, why = file_replace.apply(NOTE, "з Олею", "з Олею та Олею-Марією", "додай Олею-Марію")
    assert why == "" and changed.endswith("Купити каву\r\n")


def test_a_request_to_add_takes_nothing_away():
    changed, why = file_replace.apply(NOTE, "Купити каву", "Купити чай", "Додай: Купити чай")
    assert changed is None and "add" in why
    changed, _ = file_replace.apply(NOTE, "Купити каву", "Купити каву і чай", "Додай чай")
    assert changed == NOTE.replace("каву", "каву і чай")


def test_nothing_old_adds_a_line_at_the_end():
    added, _ = file_replace.apply(NOTE, "", "Купити чай")
    assert added == NOTE + "Купити чай\r\n"


class _Sandro:
    def __init__(self, text: str):
        self.text, self.asked = text, []

    def request_action(self, **kwargs):
        self.asked.append(kwargs)
        result = {"path": kwargs["arguments"]["path"], "text": self.text, "truncated": False}
        if kwargs["operation"] == "write":
            self.text = kwargs["arguments"]["text"]
            result = {"path": kwargs["arguments"]["path"], "backup_id": "1"}
        return {"decision": "allowed", "code": "allowed", "message": "", "result": result}

    def tools(self):
        operations = [{"name": name} for name in ("read", "write")]
        return [{"tool": "org.vilna.mcp.files", "operations": operations}]

    def close(self):
        pass


def test_the_model_changes_a_file_without_writing_the_whole_of_it(tmp_path):
    pytest.importorskip("sandro.client")  # not there where the RPM runs the tests
    note = tmp_path / "notes.txt"
    note.write_bytes(NOTE.encode())
    sandro = _Sandro(NOTE)
    tools = FileTools(lambda: sandro, roots=(tmp_path,))
    tools.heard("Зміни дату у файлі на 7 січня")
    offered = [d["function"]["name"] for d in tools.definitions("Зміни дату на 7 січня")]
    assert "files_replace" in offered and "files_write" not in offered
    rewrite = [d["function"]["name"] for d in tools.definitions("Перепиши цей файл")]
    assert "files_write" in rewrite

    part = {"path": str(note), "old": "3 січня", "new": "7 січня", "reason": "r"}
    assert tools.call("files_replace", json.dumps(part), user_turn=1).status == "done"
    assert sandro.text == NOTE.replace("3 січня", "7 січня")


@pytest.mark.parametrize(
    "text,moves_a_time",
    [
        ("У файлі з нотатками перенеси дзвінок Андрієві на 16:00", True),
        ("Move the meeting in my notes to Friday", True),
        ("Cambia de hora: mueve la reunión a las 11:15", True),
        ("Перенеси звіт у теку Архів", False),
        ("Move the photos of 7 May into the folder Trip", False),
        ("Перемісти report.pdf в Архів", False),
    ],
)
def test_moving_a_time_is_not_moving_the_file(text, moves_a_time):
    assert move_guard.reschedules(text) is moves_a_time


@pytest.mark.parametrize(
    "asked,old,new",
    [
        ("Додай у файл з нотатками рядок «Купити драбину»", "о 14:00.", " Купити драбину"),
        ("Додай: Купити драбину", "о 14:00.", " Купити драбину"),
        ("Add a line to my notes: buy a ladder", "Дзвінок о 14:00.", " buy a ladder"),
    ],
)
def test_an_added_line_is_not_glued_to_the_last_one(asked, old, new):
    text = "Нотатки\nДзвінок о 14:00.\n"
    changed, why = file_replace.apply(text, old, old + new, asked)
    assert why == "" and changed == text + new.strip() + "\n"


def test_words_added_inside_a_line_stay_there():
    changed, _ = file_replace.apply(NOTE, "Купити каву", "Купити каву і чай", "Додай до рядка чай")
    assert changed == NOTE.replace("каву", "каву і чай")


@pytest.mark.parametrize(
    "text,name",
    [
        ("Зміни дату у файлі notes.txt на 7 січня", "notes.txt"),
        ("Cambia la fecha en notes.txt al 7 de enero", "notes.txt"),
        ("Не змінюй дату у файлі notes.txt", None),
        ("Що у файлі notes.txt?", None),
        ("Зміни дату у файлі з нотатками", None),
    ],
)
def test_a_named_file_to_change_is_read_first(text, name):
    assert file_read.changed(text) == name


def test_new_lines_go_to_the_end_unless_the_person_said_where():
    old, new = "з Олею 3 січня о 10:00", "з Олею 3 січня о 10:00\r\nКупити чай"
    added, _ = file_replace.apply(NOTE, old, new, "Додай рядок «Купити чай»")
    assert added == NOTE + "Купити чай\r\n"
    after, _ = file_replace.apply(NOTE, old, new, "Додай після зустрічі рядок «Купити чай»")
    assert after.index("чай") < after.index("каву")


def test_a_value_the_person_names_and_the_file_lacks_changes_nothing():
    text = "Оплатити інтернет до 25 грудня\n"
    asked = "У файлі з нотатками зміни 3 січня на 5 січня"
    changed, why = file_replace.apply(text, "25 грудня", "5 січня", asked)
    assert changed is None and "3" in why
    changed, _ = file_replace.apply(text, "25 грудня", "28 грудня", "Зміни 25 грудня на 28 грудня")
    assert changed == "Оплатити інтернет до 28 грудня\n"


@pytest.mark.parametrize(
    "asked,old,new",
    [
        ("Перенеси з 9 на 10", "9:00", "10:00"),
        ("Change from 1,000 to 1,200", "1000", "1200"),
        ("Зміни 3 січня на 5 січня", "03.01", "05.01"),
    ],
)
def test_a_value_written_another_way_is_still_the_one_named(asked, old, new):
    changed, why = file_replace.apply(f"Запис: {old}\n", old, new, asked)
    assert why == "" and changed == f"Запис: {new}\n"
