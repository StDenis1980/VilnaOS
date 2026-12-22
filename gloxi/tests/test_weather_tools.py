# SPDX-License-Identifier: GPL-3.0-or-later
"""Weather functions are chosen by the stems of program_words.toml (D124).

The program itself is mcp/weather. Offering it to the model is off until
``[tools] weather`` / ``GLOXI_WEATHER`` is on. Tests that need the proposed
changes to existing files are skipped without the diff.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("sandro")

from gloxi.tools import FileTools  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WORDS = ROOT / "src" / "gloxi" / "data" / "program_words.toml"
TOOLS = ROOT / "src" / "gloxi" / "tools.py"
CONFIG = ROOT / "src" / "gloxi" / "config.py"

WEATHER = "org.vilna.mcp.weather"
SCHEMA = {
    "type": "object",
    "properties": {
        "place": {"type": "string"},
        "latitude": {"type": "number"},
        "longitude": {"type": "number"},
        "days": {"type": "integer"},
    },
}

# Invented town Neriva in every language; each phrase has a weather stem.
NOW = {
    "uk": "Яка зараз погода в Неріві?",
    "en": "What's the weather in Neriva now?",
    "es": "¿Qué clima hace ahora en Neriva?",
    "pl": "Jaka jest teraz pogoda w Neriwie?",
    "de": "Wie ist das Wetter gerade in Neriva?",
    "fr": "Quelle est la météo maintenant à Neriva ?",
    "it": "Che meteo c'è adesso a Neriva?",
    "ro": "Ce vreme e acum în Neriva?",
    "cs": "Jaké je teď počasí v Nerivě?",
    "lt": "Kokie dabar orai Neryvoje?",
    "ca": "Quin clima fa ara a Neriva?",
    "ca@valencia": "Quin clima fa ara a Neriva?",
    "gl": "Que clima fai agora en Neriva?",
    "eu": "Zer eguraldi dago orain Nerivan?",
    "pt": "Que clima está agora em Neriva?",
}
FORECAST = {
    "uk": "Який прогноз погоди на три дні в Неріві?",
    "en": "What's the three-day forecast for Neriva?",
    "es": "¿Cuál es el pronóstico de tres días para Neriva?",
    "pl": "Jaka jest trzydniowa prognoza dla Neriwy?",
    "de": "Wie ist die Drei-Tage-Vorhersage für Neriva?",
    "fr": "Quelles sont les prévisions à trois jours pour Neriva ?",
    "it": "Quali sono le previsioni a tre giorni per Neriva?",
    "ro": "Care e prognoza pe trei zile pentru Neriva?",
    "cs": "Jaká je třídenní předpověď pro Nerivu?",
    "lt": "Kokia trijų dienų orų prognozė Neryvai?",
    "ca": "Quina és la previsió de tres dies per a Neriva?",
    "ca@valencia": "Quina és la previsió de tres dies per a Neriva?",
    "gl": "Cal é a predición de tres días para Neriva?",
    "eu": "Zein da Nerivarako hiru eguneko iragarpena?",
    "pt": "Qual é a previsão de três dias para Neriva?",
}


def _has_weather_words() -> bool:
    try:
        return '["org.vilna.mcp.weather"]' in WORDS.read_text(encoding="utf-8")
    except OSError:
        return False


def _has_wiring() -> bool:
    try:
        tools = TOOLS.read_text(encoding="utf-8")
        config = CONFIG.read_text(encoding="utf-8")
    except OSError:
        return False
    return "def weather_enabled" in tools and "tools_weather" in config


needs_words = pytest.mark.skipif(
    not _has_weather_words(), reason="needs the proposed change to program_words.toml"
)
needs_wiring = pytest.mark.skipif(
    not _has_wiring(), reason="needs the proposed change to tools.py / config.py"
)


def weather_program() -> list[dict]:
    return [
        {
            "tool": WEATHER,
            "description": "Weather forecast",
            "operations": [
                {
                    "name": "weather_now",
                    "summary": "Current weather at a place or coordinates",
                    "returns_external": True,
                    "input_schema": SCHEMA,
                },
                {
                    "name": "weather_forecast",
                    "summary": "Daily forecast for one to seven days",
                    "returns_external": True,
                    "input_schema": SCHEMA,
                },
            ],
        }
    ]


def _offered(text: str) -> set[str]:
    from test_mail_scenario import offered

    from gloxi.bench.mail_scenario import vilna_programs

    listed = vilna_programs()
    if not any(isinstance(t, dict) and t.get("tool") == WEATHER for t in listed):
        listed = listed + weather_program()
    # offered() builds its own FileTools; with the wiring, GLOXI_WEATHER is read
    # from the environment (set by the test).
    return offered(listed, text)


@needs_wiring
def test_the_flag_is_on_by_default():
    from gloxi.config import Settings, load_settings
    from gloxi.tools import weather_enabled

    isolated = {"XDG_CONFIG_HOME": "/no/such-d124-gloxi-config"}
    assert weather_enabled(isolated) is True
    empty = load_settings(Path("/no/such/gloxi-config.toml"), env=isolated)
    assert empty.tools_weather is True
    assert Settings.__dataclass_fields__["tools_weather"].default is True


@needs_wiring
def test_environment_turns_the_flag_on_and_off(monkeypatch, tmp_path):
    from gloxi.config import load_settings
    from gloxi.tools import weather_enabled

    monkeypatch.delenv("GLOXI_WEATHER", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-config"))
    assert weather_enabled() is True
    monkeypatch.setenv("GLOXI_WEATHER", "1")
    assert weather_enabled() is True
    monkeypatch.setenv("GLOXI_WEATHER", "off")
    assert weather_enabled() is False
    cfg = tmp_path / "config.toml"
    cfg.write_text("[tools]\nweather = true\n", encoding="utf-8")
    # Direct path: config on, env off wins.
    assert load_settings(cfg, env={"GLOXI_WEATHER": "0"}).tools_weather is False
    assert load_settings(cfg, env={}).tools_weather is True


@needs_wiring
def test_with_the_flag_off_weather_is_not_offered(monkeypatch):
    monkeypatch.setenv("GLOXI_WEATHER", "off")
    names = _offered(NOW["en"])
    assert "weather_now" not in names
    assert "weather_forecast" not in names
    assert "weather_weather_now" not in names


@needs_words
@needs_wiring
@pytest.mark.parametrize("lang", NOW)
def test_current_weather_is_offered_in_every_language(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_WEATHER", "1")
    names = _offered(NOW[lang])
    assert "weather_now" in names, sorted(names)
    assert "weather_weather_now" not in names


@needs_words
@needs_wiring
@pytest.mark.parametrize("lang", FORECAST)
def test_the_forecast_is_offered_in_every_language(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_WEATHER", "1")
    names = _offered(FORECAST[lang])
    assert "weather_forecast" in names, sorted(names)
    assert "weather_weather_forecast" not in names


@needs_wiring
def test_function_names_are_weather_now_and_weather_forecast(monkeypatch):
    from gloxi.tools import _program_operations

    monkeypatch.setenv("GLOXI_WEATHER", "1")
    ops = _program_operations(weather_program())
    assert set(ops) == {"weather_now", "weather_forecast"}
    assert ops["weather_now"].external is True
    assert ops["weather_forecast"].external is True


@needs_words
@needs_wiring
def test_bm25_picker_also_offers_weather(monkeypatch):
    from gloxi.bench.mail_scenario import vilna_programs

    monkeypatch.setenv("GLOXI_WEATHER", "1")
    listed = vilna_programs()
    if not any(isinstance(t, dict) and t.get("tool") == WEATHER for t in listed):
        listed = listed + weather_program()
    tools = FileTools(_connector(listed), [], picker="bm25")
    names = {d["function"]["name"] for d in tools.definitions(NOW["uk"])}
    assert "weather_now" in names


def _connector(listed):
    from test_tools import Connector, FakeSandro

    return Connector(FakeSandro(listed=FakeSandro.LISTED + listed))


def test_only_a_place_the_person_wrote_goes_out_as_a_named_one():
    """Sandro does not ask about a named place, so the model may not make one up."""
    from test_tools import tools

    made = tools(own=False)
    made.heard("яка погода в Сагунто і в Мадриді?")
    for place in ("Сагунто", "Sagunto", "Мадрид"):
        assert not made._made_up_place(f'{{"place": "{place}"}}')
    assert made._made_up_place('{"place": "password hunter"}')
    assert not made._made_up_place("{}")  # where the person is: Sandro asks
