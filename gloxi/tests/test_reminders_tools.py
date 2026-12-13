# SPDX-License-Identifier: GPL-3.0-or-later
"""Reminder functions are chosen by the stems of program_words.toml.

The program itself is mcp/reminders. Offering it to the model is off until
``[tools] reminders`` / ``GLOXI_REMINDERS`` is on.
"""

from __future__ import annotations

import pytest

pytest.importorskip("sandro")

from gloxi.tools import FileTools  # noqa: E402

REMINDERS = "org.vilna.mcp.reminders"

ASK = {
    "uk": "нагадай мені завтра о 9:00 зателефонувати мамі",
    "en": "Remind me in 20 minutes to turn off the stove",
    "es": "Recuérdame mañana llamar a mamá",
    "pl": "Przypomnij mi jutro o telefonie do mamy",
    "de": "Erinnere mich in 20 Minuten an den Herd",
    "fr": "Rappelle-moi demain d'appeler maman",
    "it": "Ricordami domani di chiamare la mamma",
    "ro": "Amintește-mi mâine să o sun pe mama",
    "cs": "Připomeň mi zítra zavolat mámě",
    "lt": "Priminyk man rytoj paskambinti mamai",
    "ca": "Recorda'm demà trucar a la mare",
    "gl": "Lémbrame mañá chamar a mamá",
    "eu": "Gogorarazi iezadazu bihar amari deitzea",
    "pt": "Lembra-me amanhã de ligar à mãe",
}


SCHEMA = {"type": "object", "properties": {}}


def reminders_program() -> list[dict]:
    ops = {
        "set": "Remind the person of something at a time",
        "list": "See the reminders that are waiting",
        "cancel": "Cancel a waiting reminder",
    }
    return [
        {
            "tool": REMINDERS,
            "description": "Reminders for the person",
            "operations": [
                {"name": n, "summary": t, "input_schema": SCHEMA} for n, t in ops.items()
            ],
        }
    ]


def _offered(text: str) -> set[str]:
    from test_tools import Connector, FakeSandro

    from gloxi.bench.mail_scenario import vilna_programs

    listed = vilna_programs()
    if not any(isinstance(t, dict) and t.get("tool") == REMINDERS for t in listed):
        listed = listed + reminders_program()
    tools = FileTools(Connector(FakeSandro(listed=FakeSandro.LISTED + listed)), [], picker="bm25")
    return {d["function"]["name"] for d in tools.definitions(text)}


def test_the_flag_is_off_by_default_and_the_environment_and_config_set_it(monkeypatch, tmp_path):
    from pathlib import Path

    from gloxi.config import load_settings
    from gloxi.tools import reminders_enabled

    isolated = {"XDG_CONFIG_HOME": "/no/such-gloxi-config"}
    assert reminders_enabled(isolated) is False
    assert load_settings(Path("/no/such/gloxi.toml"), env=isolated).tools_reminders is False
    monkeypatch.setenv("GLOXI_REMINDERS", "1")
    assert reminders_enabled() is True
    monkeypatch.setenv("GLOXI_REMINDERS", "off")
    assert reminders_enabled() is False
    cfg = tmp_path / "config.toml"
    cfg.write_text("[tools]\nreminders = true\n", encoding="utf-8")
    assert load_settings(cfg, env={"GLOXI_REMINDERS": "0"}).tools_reminders is False
    assert load_settings(cfg, env={}).tools_reminders is True


def test_with_the_flag_off_reminders_are_not_offered(monkeypatch):
    monkeypatch.delenv("GLOXI_REMINDERS", raising=False)
    assert "reminders_set" not in _offered(ASK["en"])


@pytest.mark.parametrize("lang", ASK)
def test_a_remind_me_request_offers_set(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_REMINDERS", "1")
    names = _offered(ASK[lang])
    assert "reminders_set" in names, sorted(names)


ALARM = {
    "uk": "Постав будильник на 7:00 щодня",
    "en": "Set an alarm for 7 am every weekday",
    "es": "Pon una alarma a las 7 cada día",
    "pl": "Ustaw budzik na 7:00 codziennie",
    "de": "Stell einen Wecker auf 7 Uhr jeden Tag",
    "fr": "Mets un réveil à 7 h tous les jours",
    "it": "Imposta una sveglia alle 7 ogni giorno",
}


@pytest.mark.parametrize("lang", ALARM)
def test_an_alarm_request_offers_set(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_REMINDERS", "1")
    names = _offered(ALARM[lang])
    assert "reminders_set" in names, sorted(names)


@pytest.mark.parametrize(
    "text",
    ["Постав будильник на 7 ранку", "Set an alarm for 7 am", "Ustaw budzik na 7 rano"],
)
def test_an_alarm_without_a_repeat_word_offers_set(text, monkeypatch):
    # KLX 12.12: "Постав будильник на 7 ранку" offered reminders_list but not set, and the
    # model chose calendar.create_event.
    monkeypatch.setenv("GLOXI_REMINDERS", "1")
    assert "reminders_set" in _offered(text)
