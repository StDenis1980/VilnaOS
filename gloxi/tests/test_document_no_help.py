# SPDX-License-Identifier: GPL-3.0-or-later
"""A request about a named document gets no Vilna help (#1063)."""

import pytest

from gloxi.chat import extras, is_document_request
from gloxi.config import load_settings


@pytest.mark.parametrize(
    "said",
    [
        "Відкрий у Tinta Texto файл /home/u/Documents/лист.docx і скажи, про що він",
        "Open the file /home/u/vilna-test/letter.odt and tell me what it is about",
        "Abre el archivo informe.pdf y dime de qué trata",
        "Otwórz plik notatki.txt i powiedz, o czym jest",
        "Öffne die Datei Bericht.docx und sage mir, worum es geht",
    ],
)
def test_a_request_about_a_document_gets_no_help(said):
    assert is_document_request(said)
    assert "vilna_help" not in extras(said, help_mode="inline")


@pytest.mark.parametrize(
    "said",
    [
        "Чи може Gloxi прочитати файл report.pdf?",
        "How do I open report.docx in Vilna?",
        "Що вміє Gloxi?",
        "Як увімкнути темну тему у Вільна?",
    ],
)
def test_a_question_about_vilna_is_not_taken_for_a_document(said):
    assert not is_document_request(said)


def test_a_question_about_vilna_still_gets_the_help():
    assert "vilna_help" in extras("Що вміє Gloxi?", help_mode="inline")


def test_the_local_answer_has_a_limit_and_the_cloud_one_has_none(tmp_path):
    cloud = {"GLOXI_CLOUD_URL": "https://example.org/v1", "GLOXI_CLOUD_MODEL": "m"}
    settings = load_settings(tmp_path / "none.toml", env={**cloud, "HOME": str(tmp_path)})
    assert settings.local.max_tokens > 0
    assert settings.cloud.max_tokens is None
