# SPDX-License-Identifier: GPL-3.0-or-later
"""Hardware and network functions are chosen by the stems of program_words.toml.

The program itself is mcp/hardware. Offering it to the model is off until
``[tools] hardware`` / ``GLOXI_HARDWARE`` is on.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("sandro")

from gloxi.tools import FileTools  # noqa: E402

HARDWARE = "org.vilna.mcp.hardware"
SCHEMA = {"type": "object", "properties": {}}

# Questions asked in the wild (the first two are from a screenshot of the laptop).
NETWORK = {
    "uk": "яка в мене швидкість мережі?",
    "en": "How fast is my network connection?",
    "es": "¿Qué velocidad tiene mi red wifi?",
    "pl": "Jaka jest prędkość mojej sieci?",
    "de": "Wie schnell ist mein WLAN?",
    "fr": "Quelle est la vitesse de mon réseau ?",
    "it": "Com'è il segnale della mia rete wifi?",
    "ro": "Cât de bun e semnalul rețelei mele?",
    "cs": "Jaká je rychlost mé sítě?",
    "lt": "Koks mano tinklo greitis?",
    "ca": "Quina velocitat té la meva xarxa?",
    "gl": "Que velocidade ten a miña rede?",
    "eu": "Zer abiadura du nire sareak?",
    "pt": "Qual é a velocidade da minha rede?",
}
# What loads the computer right now (hardware_now), from the examples of the file.
NOW = {
    "uk": "Що зараз гальмує комп'ютер?",
    "en": "Which program is using the processor the most?",
    "es": "¿Qué programa consume más procesador?",
    "pl": "Który program najbardziej obciąża procesor?",
    "de": "Welches Programm belastet den Prozessor am meisten?",
    "fr": "Quel programme consomme le plus de processeur ?",
    "it": "Quale programma usa di più il processore?",
    "ro": "Care program încarcă cel mai mult procesorul?",
    "cs": "Který program nejvíc zatěžuje procesor?",
    "lt": "Kokia programa labiausiai apkrauna procesorių?",
    "ca": "Quin programa carrega més el processador?",
    "gl": "Que programa consome máis procesador?",
    "eu": "Zein programak kargatzen du gehien prozesadorea?",
    "pt": "Que programa usa mais o processador?",
}
REPORT = {
    "uk": "яке в мене мережеве обладнання і чи потрібно оновлювати драйвери?",
    "en": "Which drivers does my computer use?",
    "es": "¿Qué controladores usa mi ordenador?",
    "pl": "Jakie sterowniki ma mój komputer?",
    "de": "Welche Treiber nutzt mein Computer?",
    "fr": "Quels pilotes utilise mon ordinateur ?",
    "it": "Quali driver usa il mio computer?",
    "ro": "Ce drivere folosește calculatorul meu?",
    "cs": "Jaké ovladače používá můj počítač?",
    "lt": "Kokias tvarkykles naudoja mano kompiuteris?",
    "ca": "Quins controladors fa servir el meu ordinador?",
    "gl": "Que controladores usa o meu ordenador?",
    "eu": "Zein kontrolatzaile erabiltzen ditu nire ordenagailuak?",
    "pt": "Que drivers usa o meu computador?",
}


def hardware_program() -> list[dict]:
    return [
        {
            "tool": HARDWARE,
            "description": "Hardware and network adapters of this computer",
            "operations": [
                {
                    "name": "hardware_report",
                    "summary": "See the hardware of this computer and its drivers",
                    "input_schema": SCHEMA,
                },
                {
                    "name": "hardware_network",
                    "summary": "See the network adapters of this computer",
                    "input_schema": SCHEMA,
                },
                {
                    "name": "hardware_now",
                    "summary": "See what loads this computer right now",
                    "input_schema": SCHEMA,
                },
            ],
        }
    ]


def _connector(listed):
    from test_tools import Connector, FakeSandro

    return Connector(FakeSandro(listed=FakeSandro.LISTED + listed))


def _offered(text: str) -> set[str]:
    from gloxi.bench.mail_scenario import vilna_programs

    listed = vilna_programs()
    if not any(isinstance(t, dict) and t.get("tool") == HARDWARE for t in listed):
        listed = listed + hardware_program()
    tools = FileTools(_connector(listed), [], picker="bm25")
    return {d["function"]["name"] for d in tools.definitions(text)}


def test_the_flag_is_off_by_default():
    from gloxi.config import Settings, load_settings
    from gloxi.tools import hardware_enabled

    isolated = {"XDG_CONFIG_HOME": "/no/such-gloxi-config"}
    assert hardware_enabled(isolated) is False
    empty = load_settings(Path("/no/such/gloxi-config.toml"), env=isolated)
    assert empty.tools_hardware is False
    assert Settings.__dataclass_fields__["tools_hardware"].default is False


def test_environment_and_config_turn_the_flag_on_and_off(monkeypatch, tmp_path):
    from gloxi.config import load_settings
    from gloxi.tools import hardware_enabled

    monkeypatch.delenv("GLOXI_HARDWARE", raising=False)
    assert hardware_enabled() is False
    monkeypatch.setenv("GLOXI_HARDWARE", "1")
    assert hardware_enabled() is True
    monkeypatch.setenv("GLOXI_HARDWARE", "off")
    assert hardware_enabled() is False
    cfg = tmp_path / "config.toml"
    cfg.write_text("[tools]\nhardware = true\n", encoding="utf-8")
    assert load_settings(cfg, env={"GLOXI_HARDWARE": "0"}).tools_hardware is False
    assert load_settings(cfg, env={}).tools_hardware is True


def test_with_the_flag_off_hardware_is_not_offered(monkeypatch):
    monkeypatch.delenv("GLOXI_HARDWARE", raising=False)
    names = _offered(NETWORK["en"])
    assert not {"hardware_report", "hardware_network"} & names


@pytest.mark.parametrize("lang", NETWORK)
def test_a_network_question_offers_the_network_function(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_HARDWARE", "1")
    names = _offered(NETWORK[lang])
    assert "hardware_network" in names, sorted(names)


@pytest.mark.parametrize("lang", NOW)
def test_a_what_is_slowing_it_question_offers_the_now_function(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_HARDWARE", "1")
    names = _offered(NOW[lang])
    assert "hardware_now" in names, sorted(names)


@pytest.mark.parametrize("lang", REPORT)
def test_a_drivers_question_offers_the_report_function(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_HARDWARE", "1")
    names = _offered(REPORT[lang])
    assert "hardware_report" in names, sorted(names)


def test_function_names_are_not_doubled(monkeypatch):
    from gloxi.tools import _program_operations

    monkeypatch.setenv("GLOXI_HARDWARE", "1")
    assert set(_program_operations(hardware_program())) == {
        "hardware_report",
        "hardware_network",
        "hardware_now",
    }


HEALTH = {
    "uk": "чому комп'ютер гальмує?",
    "en": "Am I running out of disk space?",
    "es": "¿Me queda espacio en el disco?",
    "pl": "Czy mam jeszcze miejsce na dysku?",
    "de": "Wie geht es meinem Akku?",
    "fr": "Comment va ma batterie ?",
    "it": "Ho ancora spazio sul disco?",
    "ro": "Cum stă bateria mea?",
    "cs": "Proč je můj počítač pomalý?",
    "lt": "Kodėl mano kompiuteris lėtas?",
    "ca": "Em queda espai al disc?",
    "gl": "Quédame espazo no disco?",
    "eu": "Badut lekurik diskoan?",
    "pt": "Como está a minha bateria?",
}


@pytest.mark.parametrize("lang", HEALTH)
def test_a_slow_or_full_disk_or_battery_question_offers_the_health_function(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_HARDWARE", "1")
    from gloxi.bench.mail_scenario import vilna_programs

    listed = [
        t for t in vilna_programs() if not (isinstance(t, dict) and t.get("tool") == HARDWARE)
    ]
    program = hardware_program()
    program[0]["operations"].append(
        {
            "name": "hardware_health",
            "summary": "See how the computer is doing",
            "input_schema": SCHEMA,
        }
    )
    tools = FileTools(_connector(listed + program), [], picker="bm25")
    names = {d["function"]["name"] for d in tools.definitions(HEALTH[lang])}
    assert "hardware_health" in names, sorted(names)
