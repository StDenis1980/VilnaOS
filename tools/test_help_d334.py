#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Help uk/en/es for dictation, "Erase everything" and the clock with Windows (D334).

The help changes themselves are a proposal (a unified diff in the delivery),
so the checks of the new help text are strict xfails while the proposal is not
applied, and must pass once it is. The checks of the code that the help
describes always run: if the code changes, the help has to be looked at again.

Run from the repository root:
    python3 -m pytest -q tools/test_help_d334.py
"""

from __future__ import annotations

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
LANGS = ("en", "uk", "es")
TOPICS = ("dictation", "erase", "clock")

HEADINGS = {
    "dictation": {
        "en": "How do I dictate text by voice?",
        "uk": "Як продиктувати текст голосом?",
        "es": "¿Cómo dicto un texto con la voz?",
    },
    "erase": {
        "en": "How do I erase everything before I sell or give away the computer?",
        "uk": "Як стерти все перед продажем чи передачею комп'ютера?",
        "es": "¿Cómo borro todo antes de vender o regalar el ordenador?",
    },
    "clock": {
        "en": "Why does the clock show the wrong time, especially after Windows?",
        "uk": "Чому годинник показує неправильний час, особливо після Windows?",
        "es": "¿Por qué el reloj muestra una hora incorrecta, sobre todo después de usar Windows?",
    },
}

# Words that the proposed text adds to the section of each topic, in each language.
PROPOSED = {
    "dictation": {
        "en": ("Ctrl+M", "Super+Shift+D", '"Dictate text"', '"Finish"', '"Copy"', "Ctrl+Shift+V"),
        "uk": ("Ctrl+M", "Super+Shift+D", "«Диктувати текст»", "«Завершити»", "«Копіювати»"),
        "es": (
            "Ctrl+M",
            "Super+Shift+D",
            "«Dictar texto»",
            "«Terminar»",
            "«Copiar»",
            "Ctrl+Mayús+V",
        ),
    },
    "erase": {
        "en": ("vilna-erase status", "vilna-erase now", "installed again", "did not finish"),
        "uk": ("vilna-erase status", "vilna-erase now", "заново", "не завершилося"),
        "es": ("vilna-erase status", "vilna-erase now", "de nuevo", "no ha terminado"),
    },
    "clock": {"en": (), "uk": (), "es": ()},
}

# Words every language's section must keep, proposal or not.
KEPT = {
    "erase": {
        "en": ("recovery key", "cannot be undone", "not encrypted", "Gloxi cannot"),
        "uk": ("ключем відновлення", "Скасувати це не можна", "Незашифрований", "Gloxi не може"),
        "es": ("clave de recuperación", "No se puede deshacer", "sin cifrar", "Gloxi no puede"),
    },
    "clock": {
        "en": ("RealTimeIsUniversal", "UTC", "local time"),
        "uk": ("RealTimeIsUniversal", "UTC", "місцевому"),
        "es": ("RealTimeIsUniversal", "UTC", "hora local"),
    },
}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _sections(text: str) -> dict[str, str]:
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
    """True when the proposed dictation section is in all three help files."""
    return all(_section(lang, "dictation") is not None for lang in LANGS)


NOT_APPLIED = pytest.mark.xfail(
    not _proposed_applied(),
    strict=True,
    reason="the D334 help proposal is not applied",
)


def _run(args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


# --- the code the help describes ------------------------------------------------


def test_code_dictation_to_the_clipboard_is_started_three_ways() -> None:
    window = _read(ROOT / "gloxi" / "src" / "gloxi" / "gui" / "window.py")
    assert '"dictate",' in window
    desktop = _read(ROOT / "gloxi" / "data" / "io.github.stdenis1980.Gloxi.desktop")
    assert "Actions=dictate;vpn;" in desktop
    assert "Exec=gloxi-gtk --dictate" in desktop
    assert "Name[uk]=Диктувати текст" in desktop
    assert "Name[es]=Dictar texto" in desktop
    shortcuts = _read(ROOT / "gloxi" / "src" / "gloxi" / "gui" / "shortcuts.py")
    assert 'DICTATE_SHORTCUT = ("dictate", "LOGO+SHIFT+d")' in shortcuts
    assert "on_dictate=self.dictate if voice_available() else None" in window


def test_code_dictation_in_the_chat_uses_the_microphone_button_and_ctrl_m() -> None:
    window = _read(ROOT / "gloxi" / "src" / "gloxi" / "gui" / "window.py")
    assert 'tooltip_text=_("Speak instead of typing (Ctrl+M)")' in window
    assert 'trigger=Gtk.ShortcutTrigger.parse_string("<Control>m")' in window
    assert "def _on_escape" in window
    assert "self.voice.cancel_listening()" in window


def test_code_phrase_ends_on_silence_a_second_press_or_a_minute() -> None:
    stt = _read(ROOT / "gloxi" / "src" / "gloxi" / "voice" / "stt.py")
    assert "MAX_SECONDS = 60" in stt
    assert "SILENCE_AFTER_SPEECH = 1.2" in stt
    session = _read(ROOT / "gloxi" / "src" / "gloxi" / "voice" / "session.py")
    assert "if self.listening:\n            self.runner(self._finish)" in session
    assert "def cancel_listening" in session
    assert "dictation.wipe()" in session


def test_code_sound_is_wiped_after_recognition_and_on_cancel() -> None:
    stt = _read(ROOT / "gloxi" / "src" / "gloxi" / "voice" / "stt.py")
    finish = stt[stt.index("    def finish(") : stt.index("    def wipe(")]
    assert "finally:\n            self.wipe()" in finish
    assert "open(" not in stt and "write" not in stt


def test_code_clipboard_copy_depends_on_the_active_window() -> None:
    dictation = _read(ROOT / "gloxi" / "src" / "gloxi" / "gui" / "dictation.py")
    assert "if self.is_active():\n            self._copy()" in dictation
    assert '_("Click “Copy” to put the text on the clipboard.")' in dictation
    assert "if keyval != 0xFF1B:  # Escape" in dictation
    assert "self.voice.abandon()" in dictation


def test_code_dictated_text_is_not_sent_by_default() -> None:
    session = _read(ROOT / "gloxi" / "src" / "gloxi" / "voice" / "session.py")
    assert "auto_send: bool = False" in session
    window = _read(ROOT / "gloxi" / "src" / "gloxi" / "gui" / "window.py")
    assert 'title=_("Send dictated text at once")' in window
    assert 'tooltip_text=_("Panel size and look")' in window


def test_code_models_are_downloaded_only_after_consent() -> None:
    session = _read(ROOT / "gloxi" / "src" / "gloxi" / "voice" / "session.py")
    ensure = session[session.index("    def _ensure(") : session.index("    def answer(")]
    assert "self.view.ask_voice_download(" in ensure
    assert "never leaves this computer and is not saved." in session


def test_code_catalan_galician_basque_get_a_note() -> None:
    session = _read(ROOT / "gloxi" / "src" / "gloxi" / "voice" / "session.py")
    assert 'WAKE_NET_LANGUAGES = frozenset(["ca", "ca@valencia", "gl", "eu"])' in session
    dictation = _read(ROOT / "gloxi" / "src" / "gloxi" / "gui" / "dictation.py")
    assert "if self.voice.lang in WAKE_NET_LANGUAGES:" in dictation
    assert '_("Speech recognition does not know your language yet.")' in dictation


def test_code_erase_asks_for_the_name_and_the_administrator() -> None:
    gui = _read(ROOT / "erase" / "src" / "vilna_erase" / "gui.py")
    assert "self.button.set_sensitive(entry.get_text().strip() == self.name)" in gui
    messages = _read(ROOT / "erase" / "src" / "vilna_erase" / "messages.py")
    assert '("pkexec", HELPER, typed)' in messages
    assert "PKEXEC_REFUSED = (126, 127)" in messages
    policy = _read(ROOT / "erase" / "data" / "org.vilna.erase.policy")
    assert "<allow_active>auth_admin</allow_active>" in policy
    desktop = _read(ROOT / "erase" / "data" / "io.github.stdenis1980.VilnaErase.desktop")
    assert "Name=Erase everything" in desktop and "Name[uk]=Стерти все" in desktop
    assert "Name[es]=Borrar todo" in desktop


def test_code_erase_destroys_keys_then_powers_off_or_stays_on() -> None:
    wipe = _read(ROOT / "erase" / "src" / "vilna_erase" / "wipe.py")
    assert '("cryptsetup", "erase", "--batch-mode", device)' in wipe
    assert "device = target(volume.path)" in wipe
    assert "target: Target = block_device" in wipe
    assert '("systemctl", "poweroff", "--force")' in wipe
    assert "Stay on: the person can still copy files and try again." in wipe
    messages = _read(ROOT / "erase" / "src" / "vilna_erase" / "messages.py")
    assert "Vilna has to be installed again." in messages
    assert "Do not give the computer away yet." in messages
    assert "Remove this computer from your online accounts yourself." in messages
    plan = _read(ROOT / "erase" / "src" / "vilna_erase" / "plan.py")
    assert "NOT_ENCRYPTED = N_(" in plan
    assert "File systems that stay as they are (Windows, other disks, memory cards)." in plan


def test_code_erase_terminal_needs_a_terminal_and_the_name() -> None:
    cli = _read(ROOT / "erase" / "src" / "vilna_erase" / "cli.py")
    assert 'choices=("status", "now")' in cli
    assert "if not sys.stdin.isatty():" in cli
    assert "messages.run_helper(typed)" in cli


def test_code_vilna_has_no_switch_for_the_clock_with_windows() -> None:
    """No Vilna code sets the hardware clock to local time; the help tells Windows to use UTC."""
    hits = []
    for folder in ("installer/src", "gloxi/src", "obs/packages", "image", "shell-extension"):
        base = ROOT / folder
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if path.suffix in {".py", ".sh", ".conf", ".xml", ".js"} and path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                if "set-local-rtc" in text or "local-rtc" in text:
                    hits.append(str(path.relative_to(ROOT)))
    assert hits == []


def test_code_labels_quoted_in_help_exist() -> None:
    """Every UI label the proposed help quotes has a uk and an es translation."""
    labels = {
        "gloxi": (
            "Dictation",
            "Finish",
            "Dictate again",
            "Copy",
            "Cancel",
            "Send dictated text at once",
            "Panel size and look",
            "Speak instead of typing (Ctrl+M)",
        ),
        "erase": ("Erase everything",),
    }
    sources = {
        "gloxi": ROOT / "gloxi" / "po",
        "erase": ROOT / "erase" / "src" / "vilna_erase" / "locale",
    }
    for project, names in labels.items():
        for lang in ("uk", "es"):
            po = _read(sources[project] / f"{lang}.po")
            for name in names:
                pattern = '^msgid "' + re.escape(name) + '"\nmsgstr "(.+)"$'
                assert re.search(pattern, po, re.M), f"{project} {lang}: {name!r}"


# --- the help text --------------------------------------------------------------


def test_help_parity_passes_when_enforced() -> None:
    env = dict(os.environ, VILNA_HELP_PARITY="1")
    run = _run([str(TOOLS / "help_parity.py"), "--root", str(ROOT)], env)
    assert run.returncode == 0, run.stdout + run.stderr


@NOT_APPLIED
@pytest.mark.parametrize("lang", LANGS)
def test_help_dictation_section_exists_once(lang: str) -> None:
    text = _read(DOCS[lang])
    heading = "## " + HEADINGS["dictation"][lang]
    count = sum(1 for line in text.split("\n") if line.strip() == heading)
    assert count == 1


@NOT_APPLIED
@pytest.mark.parametrize("topic", ("dictation", "erase"))
@pytest.mark.parametrize("lang", LANGS)
def test_help_section_has_the_proposed_words(lang: str, topic: str) -> None:
    body = _section(lang, topic)
    assert body is not None and body.strip()
    missing = [word for word in PROPOSED[topic][lang] if word not in body]
    assert not missing, f"{lang} {topic}: missing {missing}"


@pytest.mark.parametrize("topic", ("erase", "clock"))
@pytest.mark.parametrize("lang", LANGS)
def test_help_section_keeps_what_it_said(lang: str, topic: str) -> None:
    body = _section(lang, topic)
    assert body is not None and body.strip()
    missing = [word for word in KEPT[topic][lang] if word not in body]
    assert not missing, f"{lang} {topic}: missing {missing}"


@pytest.mark.parametrize("lang", LANGS)
def test_help_has_no_internal_name(lang: str) -> None:
    assert "Her" + "kos" not in _read(DOCS[lang])


def test_help_index_matches_documents() -> None:
    run = _run([str(TOOLS / "build_help_index.py"), "--check", "--root", str(ROOT)])
    assert run.returncode == 0, run.stdout + run.stderr


@NOT_APPLIED
def test_help_code_tokens_are_the_same_in_all_languages() -> None:
    tick = "\u0060"
    tokens = {
        lang: set(re.findall(tick + "([^" + tick + "\n]+)" + tick, _read(path)))
        for lang, path in DOCS.items()
    }
    assert tokens["uk"] == tokens["en"]
    assert tokens["es"] == tokens["en"]
    assert "gloxi-gtk --dictate" in tokens["en"]
    assert "vilna-erase now" in tokens["en"]


def test_sections_of_erase_and_clock_exist_on_clean_main() -> None:
    for lang in LANGS:
        assert _section(lang, "erase") is not None
        assert _section(lang, "clock") is not None
