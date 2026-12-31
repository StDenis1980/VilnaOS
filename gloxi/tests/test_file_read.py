# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi.file_read: which messages make Gloxi read a file before the model answers."""

from __future__ import annotations

import tomllib
from importlib import resources

import pytest

from gloxi import file_read

_CASES = tomllib.loads(
    resources.files("gloxi.bench").joinpath("agent_cases.toml").read_text(encoding="utf-8")
)["case"]
_READ = next(case for case in _CASES if case["id"] == "read-file")


@pytest.mark.parametrize("lang", sorted(_READ["messages"]))
def test_the_bench_case_is_read_in_every_language(lang: str) -> None:
    assert file_read.wanted(_READ["messages"][lang]) == ("~/Documents/notes.txt",)


@pytest.mark.parametrize(
    "text",
    [
        "read /home/example/Documents/old-note.txt",
        "що в файлі ~/Documents/нотатка.txt?",
        'What is in "/home/ola/Documents/my notes.txt"?',
    ],
)
def test_reads_the_named_file(text: str) -> None:
    assert len(file_read.wanted(text)) == 1


@pytest.mark.parametrize(
    "text",
    [
        "delete /home/ola/Documents/old.txt",
        "how do I read /etc/fstab.d/x.conf?",
        "do not read /home/ola/a.txt",
        "send /home/ola/a.pdf to Marta",
        "add a line to /home/ola/a.txt and show me",
        "read https://example.org/a.txt",
        "read notes.txt",
        "Show /home/ola/photo.jpg",
        "Show me how big /home/ola/film.mp4 is",
        "Compress /home/ola/a.txt and show the size",
        "Unzip /home/ola/a.zip and show me",
        "Summarise this letter and save it to /home/ola/Documents/summary.txt",
        "Translate 'hello' into Spanish and write it to ~/hello.txt",
        "Create ~/list.txt with the contents: milk, bread",
        "Haz un resumen y guárdalo en ~/resumen.txt",
        "Підсумуй нашу розмову й запиши в /home/ola/підсумок.txt",
        "I get the error 'cannot load /usr/share/x/plugin.so', what does it mean?",
        "Attach ~/cv.pdf, my resume, to the letter",
        "Send /home/ola/report.pdf to Anna, show her the totals",
        "Supprime le fichier /home/ola/a.txt",
        "Move /home/ola/a.txt to the folder that is ready",
    ],
)
def test_leaves_other_requests_to_the_model(text: str) -> None:
    assert file_read.wanted(text) == ()


@pytest.mark.parametrize(
    "text",
    [
        "Відкрий у Tinta Texto файл ~/Documents/a.docx і скажи, про що він",
        "Відкрий у Tinta Texto ~/Documents/a.docx і скажи, що в ньому",
        "Open ~/Documents/a.docx in Tinta Texto and summarise it",
    ],
)
def test_a_document_to_open_in_a_program_is_left_to_the_model(text: str) -> None:
    assert file_read.wanted(text) == ()


@pytest.mark.parametrize(
    "text",
    [
        "що він робить із ~/a.txt?",
        "What is incorrect with ~/a.txt?",
        "qué hayas hecho con ~/a.txt",
    ],
)
def test_a_longer_word_is_not_a_question_about_the_content(text: str) -> None:
    assert file_read.wanted(text) == ()


@pytest.mark.parametrize(
    "words",
    [
        "qué dicen",
        "qué contienen",
        "què diuen",
        "què contenen",
        "o que dizem",
        "o que contêm",
        "que din",
        "zer dagoen",
        "zer dioen",
        "cosa dicono",
        "ce conțin",
        "co obsahují",
    ],
)
def test_a_plural_or_longer_form_still_asks_about_the_content(words: str) -> None:
    assert file_read.wanted(f"{words} ~/a.txt") == ("~/a.txt",)
