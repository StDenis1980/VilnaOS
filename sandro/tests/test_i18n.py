# SPDX-License-Identifier: GPL-3.0-or-later
import re
from pathlib import Path

import pytest

from sandro import i18n
from sandro.agent import NOTICE_MESSAGES
from sandro.confirm import (
    _LABELS,
    AGENT_REASON,
    AGENT_SUMMARY,
    CHANGE_LABELS,
    CHANGE_PHRASES,
    CHANGE_WORDS,
    OWN_QUESTIONS,
    PREVIEW_LABELS,
    PREVIEW_PHRASES,
    Question,
    choices_for,
    render,
)
from sandro.dialog import LABELS, RISK_LABELS
from sandro.keros import MODEL_FINDING, RULES
from sandro.manifest import ManifestRegistry
from sandro.permissions_view import ASKED, DONE, MONTHS
from sandro.risk import Level

SRC = Path(__file__).parent.parent / "src" / "sandro"


def used_messages() -> set[str]:
    found = set()
    for py in SRC.glob("*.py"):
        found |= set(re.findall(r'_\("((?:[^"\\]|\\.)*)"\)', py.read_text(encoding="utf-8")))
    found |= {r.description for r in RULES}
    found.add("contains invisible or direction-changing characters")
    found.add(MODEL_FINDING.description)
    found |= set(_LABELS.values()) | set(LABELS.values()) | set(RISK_LABELS.values())
    found |= set(DONE.values()) | {ASKED} | set(MONTHS)
    found |= (
        set(PREVIEW_LABELS)
        | set(PREVIEW_PHRASES)
        | {label for label in CHANGE_LABELS if not label.startswith("Change ")}
        | set(CHANGE_WORDS.values())
        | set(CHANGE_PHRASES)
        | set(OWN_QUESTIONS)
        | {AGENT_SUMMARY, AGENT_REASON}
        | set(NOTICE_MESSAGES)
    )
    for tool in (
        "org.vilna.mcp.files",
        "org.vilna.mcp.backup",
        "org.vilna.mcp.cloudfolders",
        "org.vilna.mcp.settings",
        "org.vilna.mcp.calendar",
        "org.vilna.mcp.mail",
        "org.vilna.mcp.desktop",
        "org.vilna.mcp.portals",
        "org.vilna.mcp.atspi",
        "org.vilna.mcp.system",
        "org.vilna.mcp.vpn",
        "org.vilna.mcp.apps",
        "org.vilna.mcp.launcher",
        "org.vilna.gloxi.network",
        "org.vilna.mcp.hardware",
        "org.vilna.mcp.news",
        "org.vilna.mcp.reference",
        "org.vilna.mcp.reminders",
        "org.vilna.mcp.speedtest",
        "org.vilna.mcp.weather",
        "org.vilna.mcp.websearch",
    ):
        found |= {op.summary for op in ManifestRegistry.builtin().get(tool).operations.values()}
    return found


# ADR 0009: the ten languages of Vilna; English is the msgid.
LANGUAGES = (
    "uk",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)


@pytest.mark.parametrize("lang", LANGUAGES)
def test_every_message_is_translated(lang):
    catalog = i18n.load([lang])
    missing = sorted(m for m in used_messages() if m not in catalog)
    assert missing == []


@pytest.mark.parametrize("lang", LANGUAGES)
def test_placeholders_survive_translation(lang):
    for msgid, msgstr in i18n.load([lang]).items():
        assert set(re.findall(r"\{\w+\}", msgid)) == set(re.findall(r"\{\w+\}", msgstr)), msgid


def test_language_from_environment(monkeypatch):
    monkeypatch.setenv("LANGUAGE", "")
    monkeypatch.setenv("LC_ALL", "")
    monkeypatch.setenv("LC_MESSAGES", "")
    monkeypatch.setenv("LANG", "uk_UA.UTF-8")
    assert i18n.languages()[:2] == ["uk_UA", "uk"]
    monkeypatch.setenv("LANG", "C.UTF-8")
    assert i18n.languages() == []


def test_parse_po_skips_fuzzy_and_joins_lines():
    po = 'msgid "a"\nmsgstr ""\n"b"\n"c"\n\n#, fuzzy\nmsgid "x"\nmsgstr "y"\n'
    assert i18n.parse_po(po) == {"a": "bc"}


@pytest.fixture
def ukrainian():
    i18n.use(["uk"])
    yield
    i18n.use([])


def test_terminal_question_in_ukrainian(ukrainian):
    q = Question(
        summary="Змінити файл",
        reason="так попросили",
        tool="org.vilna.mcp.files",
        operation="write",
        resources=("file:///a",),
        level=Level.R2,
        undoable=True,
        raises=(),
        taint_sources=(),
        choices=choices_for(Level.R2, True),
    )
    text = render(q)
    assert "Gloxi просить дозволу" in text
    assert "Це можна буде повернути." in text
    assert "[n] відхилити" in text


def test_preview_of_an_app_reads_in_ukrainian(ukrainian):
    from sandro.confirm import content_lines

    lines = content_lines(
        {
            "Verified": "no: Flathub has not checked who makes it",
            "In Recommended by Vilna": "yes (media)",
            "Can reach": "the internet and local network; the folder xdg-download (read only)",
            "path": "/home/a",
        }
    )
    assert lines == [
        "Підтверджено: ні: Flathub не перевіряв, хто її робить",
        "У добірці «Рекомендує Вільна»: так (media)",
        "Матиме доступ до: інтернету й локальної мережі; теки xdg-download (лише читання)",
        "path: /home/a",
    ]


def test_a_change_of_a_file_reads_in_order_and_keeps_the_lines_of_the_file(ukrainian):
    from sandro.confirm import content_lines

    # The system service sends the facts sorted by name; "yes" is a line of the file.
    lines = content_lines(
        {
            "Change 1: was": "yes",
            "Change 1: will be": "no",
            "File": "note.txt",
            "To undo": "the previous state is kept for 30 days; undo it in Permissions",
            "path": "/home/a/note.txt",
        }
    )
    assert lines[:3] == ["Файл: note.txt", "Зміна 1. Було: yes", "Зміна 1. Стане: no"]
    assert "30" in lines[3] and "Дозволи" in lines[3]
    assert lines[-1] == "path: /home/a/note.txt"
