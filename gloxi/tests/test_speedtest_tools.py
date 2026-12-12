# SPDX-License-Identifier: GPL-3.0-or-later
"""The internet speed test is chosen by words that name the internet, and is off by default."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("sandro")

from gloxi.tools import FileTools  # noqa: E402

SPEEDTEST = "org.vilna.mcp.speedtest"
SCHEMA = {"type": "object", "properties": {}}

ASKED = {
    "uk": "яка в мене швидкість інтернету?",
    "en": "How fast is my internet?",
    "es": "¿Qué velocidad tiene mi internet?",
    "pl": "Jaka jest prędkość mojego internetu?",
    "de": "Wie schnell ist mein Internet?",
    "fr": "Quelle est la vitesse de mon internet ?",
    "it": "Qual è la velocità del mio internet?",
    "ro": "Care e viteza internetului meu?",
    "cs": "Jaká je rychlost mého internetu?",
    "lt": "Koks mano interneto greitis?",
    "ca": "Quina és la velocitat del meu internet?",
    "gl": "Cal é a velocidade do meu internet?",
    "eu": "Zein da nire interneten abiadura?",
    "pt": "Qual é a velocidade da minha internet?",
}


def speedtest_program() -> list[dict]:
    return [
        {
            "tool": SPEEDTEST,
            "description": "Speed of the internet connection",
            "operations": [
                {
                    "name": "speedtest_run",
                    "summary": "Measure the speed of the internet",
                    "input_schema": SCHEMA,
                }
            ],
        }
    ]


def _offered(text: str) -> set[str]:
    from test_tools import Connector, FakeSandro

    from gloxi.bench.mail_scenario import vilna_programs

    listed = vilna_programs()
    if not any(isinstance(t, dict) and t.get("tool") == SPEEDTEST for t in listed):
        listed = listed + speedtest_program()
    tools = FileTools(Connector(FakeSandro(listed=FakeSandro.LISTED + listed)), [], picker="bm25")
    return {d["function"]["name"] for d in tools.definitions(text)}


def test_the_flag_is_off_by_default():
    from gloxi.config import Settings, load_settings
    from gloxi.tools import speedtest_enabled

    isolated = {"XDG_CONFIG_HOME": "/no/such-gloxi-config"}
    assert speedtest_enabled(isolated) is False
    assert load_settings(Path("/no/such/gloxi.toml"), env=isolated).tools_speedtest is False
    assert Settings.__dataclass_fields__["tools_speedtest"].default is False


def test_environment_beats_config(monkeypatch, tmp_path):
    from gloxi.config import load_settings
    from gloxi.tools import speedtest_enabled

    monkeypatch.delenv("GLOXI_SPEEDTEST", raising=False)
    monkeypatch.setenv("GLOXI_SPEEDTEST", "1")
    assert speedtest_enabled() is True
    monkeypatch.setenv("GLOXI_SPEEDTEST", "off")
    assert speedtest_enabled() is False
    cfg = tmp_path / "config.toml"
    cfg.write_text("[tools]\nspeedtest = true\n", encoding="utf-8")
    assert load_settings(cfg, env={"GLOXI_SPEEDTEST": "0"}).tools_speedtest is False
    assert load_settings(cfg, env={}).tools_speedtest is True


def test_with_the_flag_off_the_speed_test_is_not_offered(monkeypatch):
    monkeypatch.delenv("GLOXI_SPEEDTEST", raising=False)
    assert "speedtest_run" not in _offered(ASKED["en"])


@pytest.mark.parametrize("lang", ASKED)
def test_a_question_about_the_internet_offers_the_speed_test(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_SPEEDTEST", "1")
    assert "speedtest_run" in _offered(ASKED[lang])


def test_a_question_about_the_wifi_link_does_not_start_a_speed_test(monkeypatch):
    monkeypatch.setenv("GLOXI_SPEEDTEST", "1")
    assert "speedtest_run" not in _offered("Which drivers does my wifi adapter use?")
