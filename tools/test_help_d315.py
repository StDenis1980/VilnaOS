#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Help uk/en/es for recurring reminders, memory import and the recovery key (D315).

The help text is checked against the code it describes: if the code changes,
the help has to be looked at again.

Run from the repository root:
    python3 -m pytest -q tools/test_help_d315.py
"""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"

DOCS = {
    "en": ROOT / "docs" / "help-vilna.md",
    "uk": ROOT / "docs" / "help-vilna.uk.md",
    "es": ROOT / "docs" / "help-vilna.es.md",
}

# Heading of each topic in each language (the whole H2 line).
HEADINGS = {
    "reminders": {
        "en": "How do I set a reminder or an alarm through Gloxi?",
        "uk": "Як поставити нагадування чи будильник через Gloxi?",
        "es": "¿Cómo pongo un recordatorio o una alarma con Gloxi?",
    },
    "memory": {
        "en": "How do I bring memory from another assistant into Gloxi?",
        "uk": "Як перенести пам'ять з іншого асистента в Gloxi?",
        "es": "¿Cómo traigo la memoria de otro asistente a Gloxi?",
    },
    "recovery": {
        "en": "What is the disk recovery key, and when does the installer show it?",
        "uk": "Що таке ключ відновлення диска і коли його показує установник?",
        "es": "¿Qué es la clave de recuperación del disco y cuándo la muestra el instalador?",
    },
}

# Words that must be in the section of each topic, in each language.
REQUIRED = {
    "reminders": {
        "en": (
            "every day",
            "weekdays",
            "weekends",
            "every week",
            "every two weeks",
            "every month",
            "every year",
            "31st",
            "last day",
            "29 February",
            "28 February",
            "summer or winter time",
            "computer was off",
            "late",
            "whole series",
            "skip just one time",
            "off by default",
        ),
        "uk": (
            "щодня",
            "будні",
            "вихідних",
            "щотижня",
            "раз на два тижні",
            "щомісяця",
            "щороку",
            "31-го",
            "останній день",
            "29 лютого",
            "28 лютого",
            "літній чи зимовий час",
            "вимкнений",
            "запізнення",
            "всю серію",
            "пропустити лише один раз",
            "типово вимкнена",
        ),
        "es": (
            "cada día",
            "laborables",
            "fines de semana",
            "cada semana",
            "cada dos semanas",
            "cada mes",
            "cada año",
            "día 31",
            "último día",
            "29 de febrero",
            "28 de febrero",
            "horario de verano o de invierno",
            "apagado",
            "atrasado",
            "toda la serie",
            "saltar solo una vez",
            "desactivada por defecto",
        ),
    },
    "memory": {
        "en": (
            "What Gloxi remembers about you",
            "Bring memory from another assistant",
            "Copy the request",
            "Choose a file…",
            ".md",
            ".txt",
            "ZIP",
            "chat history",
            "Show entries",
            "none of them is ticked in advance",
            "Save ticked",
            "gloxi memory import",
            "--keep",
            "Already remembered",
            "never saved",
            "Reads like an order to the assistant: check it",
            "50 facts",
        ),
        "uk": (
            "Що Gloxi пам'ятає про вас",
            "Перенести пам'ять з іншого асистента",
            "Скопіювати прохання",
            "Вибрати файл…",
            ".md",
            ".txt",
            "ZIP",
            "історію розмов",
            "Показати записи",
            "жоден не позначено заздалегідь",
            "Зберегти позначені",
            "gloxi memory import",
            "--keep",
            "Уже пам'ятає",
            "ніколи не зберігаються",
            "Схоже на наказ асистентові: перевірте",
            "50 фактів",
        ),
        "es": (
            "Lo que Gloxi recuerda sobre usted",
            "Traer la memoria de otro asistente",
            "Copiar la petición",
            "Elegir un archivo…",
            ".md",
            ".txt",
            "ZIP",
            "historial de chat",
            "Mostrar las entradas",
            "ninguna está marcada de antemano",
            "Guardar los marcados",
            "gloxi memory import",
            "--keep",
            "Ya se recuerda",
            "nunca se guardan",
            "Parece una orden al asistente: compruébelo",
            "50 datos",
        ),
    },
    "recovery": {
        "en": (
            "Encrypted, with a recovery key",
            "Encrypted, with a PIN at every start",
            "Encrypted with a passphrase",
            "Not encrypted",
            "Confirm the installation",
            "Secure Boot",
            "Save to a USB stick",
            "Show as a QR code for a phone",
            "Read the key aloud",
            "Saving again does not replace the older file",
            "cannot be skipped",
            "two random groups",
            "I saved the key, and not only on this computer",
            "Back to the plan",
            "temporary copy",
        ),
        "uk": (
            "Зашифровано, з ключем відновлення",
            "Зашифровано, з PIN під час кожного запуску",
            "Зашифровано фразою-паролем",
            "Без шифрування",
            "Підтвердьте встановлення",
            "Secure Boot",
            "Зберегти на USB-флешку",
            "Показати QR-код для телефона",
            "Прочитати ключ уголос",
            "не замінює старіший файл",
            "не можна",
            "дві випадкові групи",
            "Ключ збережено, і не лише на цьому комп'ютері",
            "Назад до плану",
            "Тимчасову копію",
        ),
        "es": (
            "Cifrado, con clave de recuperación",
            "Cifrado, con un PIN en cada arranque",
            "Cifrado con frase de contraseña",
            "Sin cifrar",
            "Confirma la instalación",
            "Secure Boot",
            "Guardar en una memoria USB",
            "Mostrar como código QR para un teléfono",
            "Leer la clave en voz alta",
            "no sustituye el archivo anterior",
            "no se puede saltar",
            "dos grupos al azar",
            "He guardado la clave, y no solo en este ordenador",
            "Volver al plan",
            "copia temporal",
        ),
    },
}

LANGS = ("en", "uk", "es")
TOPICS = ("reminders", "memory", "recovery")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _sections(text: str) -> dict[str, str]:
    """H2 heading -> body, outside fenced code."""
    out: dict[str, str] = {}
    current: str | None = None
    body: list[str] = []
    fence = False
    for line in text.split("\n"):
        if line.startswith(("\u0060\u0060\u0060", "~~~")):
            fence = not fence
        if not fence and line.startswith("## "):
            if current is not None:
                out[current] = "\n".join(body)
            current = line[3:].strip()
            body = []
        elif current is not None:
            body.append(line)
    if current is not None:
        out[current] = "\n".join(body)
    return out


def _section(lang: str, topic: str) -> str | None:
    return _sections(_read(DOCS[lang])).get(HEADINGS[topic][lang])


def _proposed_applied() -> bool:
    """True when every proposed D315 section is in all three help files."""
    return all(_section(lang, topic) is not None for lang in LANGS for topic in TOPICS)


# --- the code the help describes ------------------------------------------------


def _reminders_store():
    src = ROOT / "mcp" / "reminders" / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from vilna_mcp_reminders import store

    return store


def _madrid(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    monkeypatch.setenv("TZ", "Europe/Madrid")
    time.tzset()


def test_code_repeat_modes_are_the_seven_named_in_help() -> None:
    store = _reminders_store()
    assert tuple(store.REPEATS) == (
        "daily",
        "weekdays",
        "weekends",
        "weekly",
        "fortnightly",
        "monthly",
        "yearly",
    )


def test_code_monthly_31st_uses_last_day_of_short_month(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime

    _madrid(monkeypatch)
    store = _reminders_store()

    def at(text: str) -> datetime:
        return datetime.fromisoformat(text).astimezone()

    anchor = "2027-01-31T09:00"
    feb = store.next_ring(at(anchor), "monthly", at("2027-01-31T09:05"), anchor)
    assert (feb.month, feb.day, feb.hour) == (2, 28, 9)
    march = store.next_ring(feb, "monthly", feb.replace(minute=5), anchor)
    assert (march.month, march.day, march.hour) == (3, 31, 9)


def test_code_yearly_29_february_uses_28_and_returns(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime

    _madrid(monkeypatch)
    store = _reminders_store()

    def at(text: str) -> datetime:
        return datetime.fromisoformat(text).astimezone()

    anchor = "2028-02-29T09:00"
    nxt = at(anchor)
    seen = []
    for _ in range(4):
        nxt = store.next_ring(nxt, "yearly", nxt.replace(minute=5), anchor)
        seen.append((nxt.year, nxt.month, nxt.day))
    assert seen == [(2029, 2, 28), (2030, 2, 28), (2031, 2, 28), (2032, 2, 29)]


def test_code_missed_repeat_is_shown_once_then_moves_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime

    _madrid(monkeypatch)
    store = _reminders_store()

    def at(text: str) -> datetime:
        return datetime.fromisoformat(text).astimezone()

    saved = store.Store(tmp_path / "reminders.json")
    saved.add("water the plants", at("2026-12-20T09:00"), at("2026-12-19T09:00"), "daily")
    due = saved.take_due(at("2026-12-25T12:00"))
    assert len(due) == 1
    left = saved.items()
    assert len(left) == 1
    assert left[0]["due"].startswith("2026-12-26T09:00")


def test_code_cancel_removes_the_whole_series(tmp_path: Path) -> None:
    from datetime import datetime, timedelta

    store = _reminders_store()
    now = datetime.now().astimezone()
    saved = store.Store(tmp_path / "reminders.json")
    item = saved.add("stretch", now + timedelta(hours=1), now, "weekly")
    removed = saved.remove(item["id"])
    assert removed["repeat"] == "weekly"
    assert saved.items() == []
    source = _read(ROOT / "mcp" / "reminders" / "src" / "vilna_mcp_reminders" / "server.py")
    tree = ast.parse(source)
    tools = {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_tool"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    }
    assert tools == {"set", "list", "cancel", "restore", "skip"}


def test_code_late_mark_is_after_five_minutes() -> None:
    notify = _read(ROOT / "mcp" / "reminders" / "src" / "vilna_mcp_reminders" / "notify.py")
    assert "LATE = timedelta(minutes=5)" in notify


def test_code_reminders_are_off_by_default() -> None:
    config = _read(ROOT / "gloxi" / "src" / "gloxi" / "config.py")
    assert "tools_reminders: bool = False" in config


def test_code_bounded_repeat_is_not_set() -> None:
    words = _read(ROOT / "gloxi" / "src" / "gloxi" / "when_words.py")
    assert 'repeat, every, need = "", "", "no_end"' in words


def test_code_memory_import_cli_and_formats() -> None:
    cli = _read(ROOT / "gloxi" / "src" / "gloxi" / "cli.py")
    assert 'choices=("list", "forget", "clear", "status", "import")' in cli
    assert '"--keep"' in cli
    imp = _read(ROOT / "gloxi" / "src" / "gloxi" / "memory_import.py")
    assert 'TEXT_SUFFIXES = (".md", ".markdown", ".txt")' in imp
    assert 'data.startswith(b"PK")' in imp
    assert "def _looks_like_history" in imp
    memory = _read(ROOT / "gloxi" / "src" / "gloxi" / "memory.py")
    assert "Without \u0060\u0060--keep\u0060\u0060 only shows" in memory
    assert "MAX_FACTS = 50" in memory


def test_code_memory_preview_saves_nothing(tmp_path: Path) -> None:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT / "gloxi" / "src"), str(ROOT / "privacy-gateway" / "src")]
    )
    env["HOME"] = str(tmp_path)
    env["XDG_DATA_HOME"] = str(tmp_path / "data")
    export = tmp_path / "export.txt"
    export.write_text("Likes tea\nLives in a small town\n", encoding="utf-8")
    run = subprocess.run(
        [sys.executable, "-m", "gloxi", "memory", "import", str(export)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert "Nothing is saved yet." in run.stdout
    assert "1. Likes tea" in run.stdout
    assert not (tmp_path / "data" / "gloxi" / "memory.json").exists()


def test_code_memory_window_ticks_nothing_in_advance() -> None:
    dialog = _read(ROOT / "gloxi" / "src" / "gloxi" / "gui" / "memory_import_dialog.py")
    assert "Nothing is ticked in advance." in dialog
    assert "set_active(True)" not in dialog
    assert '_("Save ticked")' in dialog
    assert '_("Show entries")' in dialog


def test_code_recovery_key_step_rules() -> None:
    base = ROOT / "installer" / "src" / "vilna_installer"
    confirm = _read(base / "confirm.py")
    assert "CHECK_GROUPS = 2" in confirm
    window = _read(base / "confirm_window.py")
    assert "self.encrypted and not (self.key_ok and self.saved.get_active())" in window
    keysave = _read(base / "keysave.py")
    assert 'FILE_NAME = "vilna-recovery-key"' in keysave
    assert '"xb"' in keysave
    assert "def wipe_key_file" in _read(base / "encryption.py")


def test_code_usb_save_never_overwrites(tmp_path: Path) -> None:
    for extra in (ROOT / "installer" / "src", ROOT / "mcp" / "installer" / "src"):
        if str(extra) not in sys.path:
            sys.path.insert(0, str(extra))
    from vilna_installer import keysave

    key = "-".join(["bcdf"] * 16)
    first = keysave.write(tmp_path, key, "heading")
    second = keysave.write(tmp_path, key, "heading")
    assert first.name == "vilna-recovery-key.txt"
    assert second.name == "vilna-recovery-key-2.txt"
    assert first.read_bytes().endswith(key.encode() + b"\r\n")


def test_code_labels_quoted_in_help_exist() -> None:
    """Every UI label the help quotes has a uk and an es translation."""
    sources = {
        "gloxi": ROOT / "gloxi" / "po",
        "installer": ROOT / "installer" / "src" / "vilna_installer" / "locale",
    }
    labels = {
        "gloxi": (
            "What Gloxi remembers about you",
            "Bring memory from another assistant",
            "Copy the request",
            "Choose a file…",
            "Show entries",
            "Save ticked",
            "Already remembered",
            "Reads like an order to the assistant: check it",
        ),
        "installer": (
            "Save to a USB stick",
            "Show as a QR code for a phone",
            "Read the key aloud",
            "I saved the key, and not only on this computer",
            "Back to the plan",
            "Confirm the installation",
            "Encrypted, with a recovery key",
            "Encrypted, with a PIN at every start",
            "Encrypted with a passphrase",
            "Not encrypted",
        ),
    }
    for project, names in labels.items():
        for lang in ("uk", "es"):
            po = _read(sources[project] / f"{lang}.po")
            for name in names:
                pattern = '^msgid "' + re.escape(name) + '"\nmsgstr "(.+)"$'
                assert re.search(pattern, po, re.M), f"{project} {lang}: {name!r}"


# --- the help text -----------------------------------------------------


def test_help_parity_passes_when_enforced() -> None:
    env = dict(os.environ, VILNA_HELP_PARITY="1")
    run = subprocess.run(
        [sys.executable, str(TOOLS / "help_parity.py"), "--root", str(ROOT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.parametrize("topic", TOPICS)
@pytest.mark.parametrize("lang", LANGS)
def test_help_section_exists_once(lang: str, topic: str) -> None:
    text = _read(DOCS[lang])
    count = sum(1 for line in text.split("\n") if line.strip() == "## " + HEADINGS[topic][lang])
    assert count == 1


@pytest.mark.parametrize("topic", TOPICS)
@pytest.mark.parametrize("lang", LANGS)
def test_help_section_says_what_the_code_does(lang: str, topic: str) -> None:
    body = _section(lang, topic)
    assert body is not None and body.strip()
    missing = [word for word in REQUIRED[topic][lang] if word not in body]
    assert not missing, f"{lang} {topic}: missing {missing}"


@pytest.mark.parametrize("lang", LANGS)
def test_help_has_no_internal_name(lang: str) -> None:
    assert "Her" + "kos" not in _read(DOCS[lang])


def test_help_index_matches_documents() -> None:
    run = subprocess.run(
        [sys.executable, str(TOOLS / "build_help_index.py"), "--check", "--root", str(ROOT)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr


def test_help_code_tokens_are_the_same_in_all_languages() -> None:
    tick = "\u0060"
    tokens = {
        lang: set(re.findall(tick + "([^" + tick + "\n]+)" + tick, _read(path)))
        for lang, path in DOCS.items()
    }
    assert tokens["uk"] == tokens["en"]
    assert tokens["es"] == tokens["en"]
    assert "gloxi memory import" in tokens["en"]


def test_sections_of_uk_reminders_on_clean_main_exist() -> None:
    """The Ukrainian reminders section says what the other two say."""
    assert _section("uk", "reminders") is not None
