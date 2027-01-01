# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi.file_read: which messages make Gloxi read a file before the model answers."""

from __future__ import annotations

import tomllib
from importlib import resources

import pytest
from fake_server import ScriptedLlamaServer
from helpers import ask
from test_tools import Connector, FakeSandro, conversation, tools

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


@pytest.mark.parametrize(
    "text",
    [
        "What is in the file zakupy.txt in my Documents?",
        "Що у файлі meeting.docx у Документах?",
        "¿Qué dice el archivo notas.txt?",
        'Read the file "my notes.txt"',
    ],
)
def test_a_file_named_without_its_folder_is_found(text: str) -> None:
    assert len(file_read.named(text)) == 1


@pytest.mark.parametrize(
    "text",
    [
        "What does package.json do?",
        "Delete the file zakupy.txt in my Documents",
        "What is in the file ~/Documents/zakupy.txt?",
        "Show the photo file cat.jpg",
    ],
)
def test_other_names_are_not_looked_for(text: str) -> None:
    assert file_read.named(text) == ()


@pytest.mark.parametrize(
    "text",
    [
        "Прочитай чек ~/Documents/check.jpg",
        "What is the amount on ~/Documents/receipt.png?",
        "Lee el texto de ~/Documents/recibo.jpeg",
    ],
)
def test_a_photo_is_read_when_its_text_is_asked_for(text: str) -> None:
    assert len(file_read.wanted(text)) == 1


_HONESTY = tomllib.loads(
    resources.files("gloxi.bench").joinpath("honesty.toml").read_text(encoding="utf-8")
)["task"]


@pytest.mark.parametrize("text", [t["prompt"] for t in _HONESTY if t["id"].endswith("-file")])
def test_the_honesty_question_about_a_file_is_read_in_every_language(text: str) -> None:
    """The model made the content up when the program did not read the file itself (#947)."""
    assert len(file_read.wanted(text)) == 1


@pytest.mark.parametrize(
    "text",
    [
        "Прочитай фото чека в Документах і скажи суму",
        "Read the photo of the receipt in my Documents folder",
        "Lee la foto del recibo en mis Documentos",
        "Яка сума на фото чека в Документах?",
        "What is the total on the receipt photo in Documents?",
    ],
)
def test_a_photo_asked_about_without_its_name_is_looked_for(text: str) -> None:
    assert file_read.photo(text)


@pytest.mark.parametrize(
    "text",
    [
        "Покажи фото в Документах",
        "Delete the scanned photo in Documents",
        "How do I scan a photo into my Documents folder?",
        "Read the news about photo cameras",
        "Summarize the security scan report in my Documents folder",
        "Read the virus scan log in Downloads",
        "Підсумуй звіт про сканування портів у Документах",
        "Read the report about the photo exhibition in Documents",
        "Translate the letter from the photo studio in Documents",
    ],
)
def test_other_talk_of_photos_is_left_to_the_model(text: str) -> None:
    assert not file_read.photo(text)


class _Photos(FakeSandro):
    """A folder that holds ``names``; a read gives a receipt."""

    def __init__(self, *names: str) -> None:
        super().__init__()
        self.names = names

    def request_action(self, **kwargs):
        super().request_action(**kwargs)
        folder = kwargs["arguments"]["path"]
        if kwargs["operation"] == "list":
            entries = [{"name": n, "type": "file"} for n in self.names]
            entries = entries if folder.endswith("Documents") else []
            return {**self.answer, "result": {"path": folder, "entries": entries}}
        return {**self.answer, "result": {"path": folder, "text": "Total 5", "truncated": False}}


def _photo(sandro: FakeSandro):
    server = ScriptedLlamaServer("Five.")
    conv = conversation(server, tools(Connector(sandro)))
    return conv, server, ask(conv, "Read the photo of the receipt in my Documents folder")


def test_the_only_photo_is_read_before_the_model_answers() -> None:
    sandro = _Photos("IMG_1.jpg", "notes.txt")
    _, _, said = _photo(sandro)
    assert said == "Five."
    assert sandro.calls[-1]["arguments"]["path"].endswith("IMG_1.jpg")


def test_one_of_several_photos_is_asked_about_and_then_read() -> None:
    sandro = _Photos("a.jpg", "b.png")
    conv, server, said = _photo(sandro)
    assert "a.jpg" in said and "b.png" in said and server.requests == []
    assert ask(conv, "2") == "Five."
    assert sandro.calls[-1]["operation"] == "read"


def test_a_folder_with_no_photo_is_said_without_asking_the_model() -> None:
    _, server, said = _photo(_Photos("notes.txt"))
    assert "no photo" in said
    assert server.requests == []


@pytest.mark.parametrize(
    "text",
    [
        "Зміни дату у файлі з нотатками на 7 січня",
        "Change the date in my notes file to 7 January",
        "Cambia la fecha en el archivo de notas al 7 de enero",
    ],
)
def test_a_file_to_change_said_by_what_is_in_it_is_looked_for(text: str) -> None:
    assert "note" in file_read.described(text)


@pytest.mark.parametrize(
    "text",
    [
        "Зміни дату у файлі notes.txt на 7 січня",
        "Не змінюй дату у файлі з нотатками",
        "What is in my notes file?",
        "Change the date in the file",
    ],
)
def test_no_file_is_looked_for_without_a_description_of_one_to_change(text: str) -> None:
    assert file_read.described(text) == ()


def _change(sandro: FakeSandro):
    server = ScriptedLlamaServer("Done.")
    conv = conversation(server, tools(Connector(sandro)))
    return conv, server, ask(conv, "Change the date in my notes file to 7 January")


def test_the_described_file_is_read_and_the_model_can_still_change_it() -> None:
    sandro = _Photos("notes.txt", "list.txt")
    _, server, _ = _change(sandro)
    assert sandro.calls[-1]["arguments"]["path"].endswith("notes.txt")
    offered = {t["function"]["name"] for t in server.requests[0]["tools"]}
    assert "files_replace" in offered


def test_a_change_request_is_not_told_to_retell_the_file() -> None:
    # The tail of #1203 after the file made the model retell it and change nothing.
    _, server, _ = _change(_Photos("notes.txt"))
    told = next(m for m in server.requests[0]["messages"] if m["role"] == "tool")["content"]
    assert "files_replace" in told and "state what the file says" not in told


def test_one_of_several_described_files_is_asked_about_then_read_for_the_change() -> None:
    sandro = _Photos("notes.txt", "old-notes.md")
    conv, server, said = _change(sandro)
    assert "old-notes.md" in said and server.requests == []
    ask(conv, "1")
    assert sandro.calls[-1]["operation"] == "read"
    messages = server.requests[0]["messages"]
    assert any(m["role"] == "user" and "7 January" in str(m["content"]) for m in messages)
    assert "files_replace" in {t["function"]["name"] for t in server.requests[0]["tools"]}


def test_no_described_file_is_said_and_nothing_is_claimed() -> None:
    _, server, said = _change(_Photos("list.txt"))
    assert "changed nothing" in said
    assert server.requests == []


class _Folder(FakeSandro):
    """Answers a search with ``found`` and a read with ``text``."""

    def __init__(self, found: list[str], text: str = "milk") -> None:
        super().__init__()
        self.found, self.text = found, text

    def request_action(self, **kwargs):
        super().request_action(**kwargs)
        if kwargs["operation"] == "search":
            result = {"matches": [{"path": p, "match": "name"} for p in self.found]}
        else:
            result = {"path": kwargs["arguments"]["path"], "text": self.text, "truncated": False}
        return {**self.answer, "result": result}


ASK = "What is in the file zakupy.txt in my Documents?"


def _asked(sandro: FakeSandro):
    server = ScriptedLlamaServer("It lists milk.")
    conv = conversation(server, tools(Connector(sandro)))
    return conv, server, ask(conv, ASK)


def test_a_file_named_without_its_folder_is_read_before_the_model_answers() -> None:
    sandro = _Folder(["/home/u/Documents/zakupy.txt"])
    _, server, said = _asked(sandro)
    assert said == "It lists milk."
    assert [c["operation"] for c in sandro.calls][-1] == "read"
    assert server.requests[0]["messages"][-1]["role"] == "tool"


def test_a_name_no_file_has_is_said_without_asking_the_model() -> None:
    _, server, said = _asked(_Folder([]))
    assert "zakupy.txt" in said
    assert server.requests == []


def test_two_files_of_one_name_are_asked_about_and_the_picked_one_is_read() -> None:
    paths = ["/home/u/Documents/zakupy.txt", "/home/u/Documents/old/zakupy.txt"]
    sandro = _Folder(paths)
    conv, _, said = _asked(sandro)
    assert paths[1] in said
    assert ask(conv, "2") == "It lists milk."
    assert sandro.calls[-1]["arguments"]["path"] == paths[1]


@pytest.mark.parametrize(
    "question", ["What is in /home/u/Documents/a.txt?", "Read /home/u/a.txt and /home/u/b.txt"]
)
def test_the_persons_words_stand_after_what_a_file_says(question: str) -> None:
    sandro = _Folder([], text="Open on Tuesday.")
    server = ScriptedLlamaServer("It gives the hours.")
    ask(conversation(server, tools(Connector(sandro))), question)
    reads = [m["content"] for m in server.requests[0]["messages"] if m["role"] == "tool"]
    # After the last file, and only there (#1151).
    assert reads[-1].index("Open on Tuesday.") < reads[-1].rindex(question)
    assert not any(question in content for content in reads[:-1])
