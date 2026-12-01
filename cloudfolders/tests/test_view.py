# SPDX-License-Identifier: GPL-3.0-or-later
import ast
import re
from pathlib import Path

import pytest

from vilna_cloudfolders import i18n, view

SRC = Path(__file__).parent.parent / "src" / "vilna_cloudfolders"


def used_messages() -> set[str]:
    found = set(view.BUILD_DIRS_QUESTION)
    for py in SRC.glob("*.py"):
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "_"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                found.add(node.args[0].value)
    return found


def test_every_message_is_translated_to_ukrainian():
    catalog = i18n.load(["uk"])
    assert sorted(m for m in used_messages() if m not in catalog) == []


def test_placeholders_survive_translation():
    for msgid, msgstr in i18n.load(["uk"]).items():
        assert set(re.findall(r"\{\w+\}", msgid)) == set(re.findall(r"\{\w+\}", msgstr)), msgid


@pytest.mark.parametrize(
    "current,new,asks",
    [
        ("local", "ondemand", True),
        ("local", "off", True),
        ("ondemand", "off", True),
        ("ondemand", "local", False),
        ("off", "local", False),
        ("off", "ondemand", False),
    ],
)
def test_question_only_before_losing_the_copy_or_the_folder(current, new, asks):
    assert (view.confirm_text("Docs", current, new) is not None) == asks


def test_sizes_grow_with_units():
    i18n.use([])
    assert view.human_size(999).endswith("B")
    assert "GB" in view.human_size(5 * 1000**3)
