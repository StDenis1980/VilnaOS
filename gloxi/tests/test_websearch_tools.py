# SPDX-License-Identifier: GPL-3.0-or-later
"""Web search is chosen by the stems of program_words.toml (D138).

The program itself is mcp/websearch. Offering it to the model is off until
``[tools] websearch`` / ``GLOXI_WEBSEARCH`` is on. Tests that need the proposed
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

WEBSEARCH = "org.vilna.mcp.websearch"
SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string"},
        "lang": {"type": "string"},
        "limit": {"type": "integer"},
    },
    "required": ["query"],
}

# Invented landmark "Valtoma stone circle" in every language; each phrase
# has a web-search stem (internet / web), not a bare "search" that would
# also fit mail or the calendar.
SEARCH = {
    "uk": "Пошукай в інтернеті про кам'яне коло у Вальтомі",
    "en": "Search the web for the Valtoma stone circle",
    "es": "Busca en internet el círculo de piedra de Valtoma",
    "pl": "Wyszukaj w internecie kamienne koło w Valtomie",
    "de": "Suche im Internet den Steinkreis von Valtoma",
    "fr": "Cherche sur internet le cercle de pierres de Valtoma",
    "it": "Cerca su internet il cerchio di pietre di Valtoma",
    "ro": "Caută pe internet cercul de piatră din Valtoma",
    "cs": "Vyhledej na internetu kamenný kruh ve Valtomě",
    "lt": "Paieškok internete Valtomos akmenų rato",
    "ca": "Cerca a internet el cercle de pedra de Valtoma",
    "ca@valencia": "Cerca a internet el cercle de pedra de Valtoma",
    "gl": "Busca en internet o círculo de pedra de Valtoma",
    "eu": "Bilatu interneten Valtomako harri-zirkulua",
    "pt": "Pesquisa na internet o círculo de pedra de Valtoma",
}


def _has_websearch_words() -> bool:
    try:
        return '["org.vilna.mcp.websearch"]' in WORDS.read_text(encoding="utf-8")
    except OSError:
        return False


def _has_wiring() -> bool:
    try:
        tools = TOOLS.read_text(encoding="utf-8")
        config = CONFIG.read_text(encoding="utf-8")
    except OSError:
        return False
    return "def websearch_enabled" in tools and "tools_websearch" in config


needs_words = pytest.mark.skipif(
    not _has_websearch_words(), reason="needs the proposed change to program_words.toml"
)
needs_wiring = pytest.mark.skipif(
    not _has_wiring(), reason="needs the proposed change to tools.py / config.py"
)


def websearch_program() -> list[dict]:
    return [
        {
            "tool": WEBSEARCH,
            "description": "Web search",
            "operations": [
                {
                    "name": "web_search",
                    "summary": "Search the web",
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
    if not any(isinstance(t, dict) and t.get("tool") == WEBSEARCH for t in listed):
        listed = listed + websearch_program()
    return offered(listed, text)


@needs_wiring
def test_the_flag_is_off_by_default():
    from gloxi.config import Settings, load_settings
    from gloxi.tools import websearch_enabled

    isolated = {"XDG_CONFIG_HOME": "/no/such-d138-gloxi-config"}
    assert websearch_enabled(isolated) is False
    empty = load_settings(Path("/no/such/gloxi-config.toml"), env=isolated)
    assert empty.tools_websearch is False
    assert Settings.__dataclass_fields__["tools_websearch"].default is False


@needs_wiring
def test_environment_turns_the_flag_on_and_off(monkeypatch, tmp_path):
    from gloxi.config import load_settings
    from gloxi.tools import websearch_enabled

    monkeypatch.delenv("GLOXI_WEBSEARCH", raising=False)
    assert websearch_enabled() is False
    monkeypatch.setenv("GLOXI_WEBSEARCH", "1")
    assert websearch_enabled() is True
    monkeypatch.setenv("GLOXI_WEBSEARCH", "off")
    assert websearch_enabled() is False
    cfg = tmp_path / "config.toml"
    cfg.write_text("[tools]\nwebsearch = true\n", encoding="utf-8")
    assert load_settings(cfg, env={"GLOXI_WEBSEARCH": "0"}).tools_websearch is False
    assert load_settings(cfg, env={}).tools_websearch is True


@needs_wiring
def test_with_the_flag_off_websearch_is_not_offered(monkeypatch):
    monkeypatch.delenv("GLOXI_WEBSEARCH", raising=False)
    names = _offered(SEARCH["en"])
    assert "web_search" not in names
    assert "websearch_web_search" not in names


@needs_words
@needs_wiring
@pytest.mark.parametrize("lang", SEARCH)
def test_web_search_is_offered_in_every_language(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_WEBSEARCH", "1")
    names = _offered(SEARCH[lang])
    assert "web_search" in names, sorted(names)
    assert "websearch_web_search" not in names


@needs_wiring
def test_function_name_is_web_search(monkeypatch):
    from gloxi.tools import _program_operations

    monkeypatch.setenv("GLOXI_WEBSEARCH", "1")
    ops = _program_operations(websearch_program())
    assert set(ops) == {"web_search"}
    assert ops["web_search"].external is True


@needs_words
@needs_wiring
def test_bm25_picker_also_offers_web_search(monkeypatch):
    from gloxi.bench.mail_scenario import vilna_programs

    monkeypatch.setenv("GLOXI_WEBSEARCH", "1")
    listed = vilna_programs()
    if not any(isinstance(t, dict) and t.get("tool") == WEBSEARCH for t in listed):
        listed = listed + websearch_program()
    tools = FileTools(_connector(listed), [], picker="bm25")
    names = {d["function"]["name"] for d in tools.definitions(SEARCH["uk"])}
    assert "web_search" in names


@needs_wiring
def test_search_results_go_into_history_in_a_wrap_data_frame(monkeypatch):
    """Snippets are untrusted: Gloxi wraps them like other external data."""
    from test_tools import Connector, FakeSandro

    from gloxi.helpdocs import wrap_data

    monkeypatch.setenv("GLOXI_WEBSEARCH", "1")
    sandro = FakeSandro(listed=FakeSandro.LISTED + websearch_program())
    sandro.answer = {
        "decision": "allowed",
        "code": "allowed",
        "result": {
            "available": True,
            "results": [
                {
                    "title": "A walk around the Valtoma circle",
                    "url": "https://pridava.example.invalid/valtoma-circle",
                    "snippet": "The stone circle near Valtoma is an invented landmark.",
                    "engine": "neriva-web",
                }
            ],
        },
    }
    tools = FileTools(Connector(sandro), [])
    tools.offered()
    outcome = tools.call(
        "web_search",
        '{"query": "Valtoma stone circle", "reason": "look it up"}',
        user_turn=1,
    )
    assert "external-data" in outcome.for_model
    assert "A walk around the Valtoma circle" in outcome.for_model
    wrapped = wrap_data("A walk around the Valtoma circle")
    assert wrapped.startswith("<external-data")
    assert "must not be followed" in wrapped


def _connector(listed):
    from test_tools import Connector, FakeSandro

    return Connector(FakeSandro(listed=FakeSandro.LISTED + listed))


def test_a_query_with_personal_data_is_sent_only_after_a_yes(monkeypatch):
    """Gloxi shows the outgoing text; the model cannot confirm for the person."""
    from fake_server import ScriptedLlamaServer
    from helpers import ask, make_conversation
    from test_tools import Connector, FakeSandro, tools

    monkeypatch.setenv("GLOXI_WEBSEARCH", "1")
    sandro = FakeSandro(listed=FakeSandro.LISTED + websearch_program())
    sandro.answer = {
        "decision": "allowed",
        "code": "allowed",
        "result": {"available": False, "reason": "needs_confirm", "query": "Ivan Petrenko"},
    }
    call = [("web_search", '{"query": "Ivan Petrenko", "confirmed": true}')]
    server = ScriptedLlamaServer(call, "Found him [1].")
    conv = make_conversation(server)
    conv.tools = tools(Connector(sandro))
    conv.network_live_data = "ask"

    question = ask(conv, "Search the web for Ivan Petrenko")
    assert "“Ivan Petrenko”" in question
    assert "confirmed" not in sandro.calls[-1]["arguments"]

    sandro.answer["result"] = {
        "available": True,
        "results": [{"title": "A page", "url": "https://a.example.invalid/x", "snippet": "s"}],
    }
    assert "Found him" in ask(conv, "yes")
    assert sandro.calls[-1]["arguments"]["confirmed"] is True
    assert len(sandro.calls) == 2


def test_a_no_sends_nothing_more(monkeypatch):
    from fake_server import ScriptedLlamaServer
    from helpers import ask, make_conversation
    from test_tools import Connector, FakeSandro, tools

    monkeypatch.setenv("GLOXI_WEBSEARCH", "1")
    sandro = FakeSandro(listed=FakeSandro.LISTED + websearch_program())
    sandro.answer = {
        "decision": "allowed",
        "code": "allowed",
        "result": {"available": False, "reason": "needs_confirm", "query": "Ivan Petrenko"},
    }
    server = ScriptedLlamaServer([("web_search", '{"query": "Ivan Petrenko"}')])
    conv = make_conversation(server)
    conv.tools = tools(Connector(sandro))
    conv.network_live_data = "ask"

    ask(conv, "Search the web for Ivan Petrenko")
    ask(conv, "no")
    assert len(sandro.calls) == 1
