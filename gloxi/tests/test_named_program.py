# SPDX-License-Identifier: GPL-3.0-or-later
"""A catalogue program named in the message gets its functions offered (#1022)."""

import tomllib
from pathlib import Path

import pytest
from test_tools import Connector, FakeSandro, tools

from gloxi.bench.pick import listed_programs
from gloxi.tools import _name_words, _names

ROOT = Path(__file__).resolve().parents[2]
TEXTO = "io.github.stdenis1980.tintatexto"


def _listed() -> list[dict]:
    catalogue = ROOT / "sandro" / "catalogue"
    if not catalogue.is_dir():
        pytest.skip("the package build runs without Sandro's manifests")
    texto = [t for t in listed_programs(root=ROOT, manifests=catalogue) if t["tool"] == TEXTO]
    manifest = tomllib.loads((catalogue / f"{TEXTO}.toml").read_text(encoding="utf-8"))
    assert manifest["description"].startswith("Tinta Texto:")
    return listed_programs(root=ROOT) + texto


def _tools():
    return tools(Connector(FakeSandro(listed=_listed())), picker="bm25")  # as the apps run


@pytest.mark.parametrize(
    "message",
    [
        "Перелічи документи Tinta Texto",
        "Які документи відкриті в Тінта Тексто?",
        "Покажи, що відкрито в Tinta Texto",
        "List the documents in Tinta Texto",
        "Lista los documentos de Tinta Texto",
    ],
)
def test_the_reading_function_is_offered(message):
    offering = _tools()
    names = [p.function for p in offering.programs(message)]
    assert "tintatexto_list_documents" in names
    # A later step for the same message keeps the set: the model has read it.
    assert [p.function for p in offering.programs(message)] == names


def test_a_message_that_names_no_program_brings_none():
    offering = _tools()
    for message in ["Переклади цей текст", "Яка погода у Валенсії?"]:
        assert not any(p.tool == TEXTO for p in offering.programs(message))


@pytest.mark.parametrize("message", ["Resume este texto", "Купи чорнило tinta", "Прочитай текст"])
def test_one_word_of_a_name_is_not_the_name(message):
    assert not _names(_name_words(message), "Tinta Texto: documents in the allowed folders")
