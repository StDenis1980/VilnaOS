# SPDX-License-Identifier: GPL-3.0-or-later
"""News functions are chosen by the stems of program_words.toml (D132).

The program itself is mcp/news. Offering it to the model is off until
``[tools] news`` / ``GLOXI_NEWS`` is on. Tests that need the proposed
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

NEWS = "org.vilna.mcp.news"
SCHEMA_SOURCES = {
    "type": "object",
    "properties": {
        "language": {"type": "string"},
        "country": {"type": "string"},
    },
}
SCHEMA_HEADLINES = {
    "type": "object",
    "properties": {
        "source_ids": {"type": "array", "items": {"type": "string"}},
        "limit": {"type": "integer"},
        "since": {"type": "string"},
        "timezone": {"type": "string"},
    },
    "required": ["source_ids"],
}

# Invented outlets in every language; each phrase has a news stem.
# German, Polish and Czech avoid words already used for mail
# (Nachricht, wiadomość, zpráva).
SOURCES = {
    "uk": "Які є джерела новин українською?",
    "en": "Which news sources do you have in English?",
    "es": "¿Qué fuentes de noticias tienes en español?",
    "pl": "Jakie źródła aktualności masz po polsku?",
    "de": "Welche Neuigkeitenquellen hast du auf Deutsch?",
    "fr": "Quelles sources d'actualités as-tu en français ?",
    "it": "Quali fonti di notizie hai in italiano?",
    "ro": "Ce surse de știri ai în română?",
    "cs": "Jaké zdroje novinek máš česky?",
    "lt": "Kokius naujienų šaltinius turi lietuviškai?",
    "ca": "Quines fonts de notícies tens en català?",
    "ca@valencia": "Quines fonts de notícies tens en valencià?",
    "gl": "Que fontes de novas tes en galego?",
    "eu": "Zein albiste-iturri dituzu euskaraz?",
    "pt": "Que fontes de notícias tens em português?",
}
HEADLINES = {
    "uk": "Покажи заголовки новин з Вісника Неріви",
    "en": "Show the news headlines from the Riverbank Gazette",
    "es": "Muestra los titulares de noticias del Boletín de Pridava",
    "pl": "Pokaż nagłówki aktualności z Przeglądu Lumoski",
    "de": "Zeig die Schlagzeilen aus dem Valtoma Rundblick",
    "fr": "Montre les titres d'actualités du Bulletin d'Osthaven",
    "it": "Mostra i titoli delle notizie del Foglio di Caldera",
    "ro": "Arată titlurile știrilor din Curierul Brinova",
    "cs": "Ukaž titulky novinek ze Sedleckých listů",
    "lt": "Parodyk naujienų antraštes iš Girenios žinių",
    "ca": "Mostra els titulars de notícies del Full de Valtoma",
    "ca@valencia": "Mostra els titulars de notícies del Full de Valtoma",
    "gl": "Mostra os titulars das novas das Novas de Lumoska",
    "eu": "Erakutsi Pridavako Berrietako albiste-izenburuak",
    "pt": "Mostra os títulos das notícias da Gazeta de Osthaven",
}


def _has_news_words() -> bool:
    try:
        return '["org.vilna.mcp.news"]' in WORDS.read_text(encoding="utf-8")
    except OSError:
        return False


def _has_wiring() -> bool:
    try:
        tools = TOOLS.read_text(encoding="utf-8")
        config = CONFIG.read_text(encoding="utf-8")
    except OSError:
        return False
    return "def news_enabled" in tools and "tools_news" in config


needs_words = pytest.mark.skipif(
    not _has_news_words(), reason="needs the proposed change to program_words.toml"
)
needs_wiring = pytest.mark.skipif(
    not _has_wiring(), reason="needs the proposed change to tools.py / config.py"
)


def news_program() -> list[dict]:
    return [
        {
            "tool": NEWS,
            "description": "News headlines",
            "operations": [
                {
                    "name": "news_sources",
                    "summary": "List news sources",
                    "input_schema": SCHEMA_SOURCES,
                },
                {
                    "name": "news_headlines",
                    "summary": "Read news headlines",
                    "returns_external": True,
                    "input_schema": SCHEMA_HEADLINES,
                },
            ],
        }
    ]


def _offered(text: str) -> set[str]:
    from test_mail_scenario import offered

    from gloxi.bench.mail_scenario import vilna_programs

    listed = vilna_programs()
    if not any(isinstance(t, dict) and t.get("tool") == NEWS for t in listed):
        listed = listed + news_program()
    return offered(listed, text)


@needs_wiring
def test_the_flag_is_off_by_default():
    from gloxi.config import Settings, load_settings
    from gloxi.tools import news_enabled

    isolated = {"XDG_CONFIG_HOME": "/no/such-d132-gloxi-config"}
    assert news_enabled(isolated) is False
    empty = load_settings(Path("/no/such/gloxi-config.toml"), env=isolated)
    assert empty.tools_news is False
    assert Settings.__dataclass_fields__["tools_news"].default is False


@needs_wiring
def test_environment_turns_the_flag_on_and_off(monkeypatch, tmp_path):
    from gloxi.config import load_settings
    from gloxi.tools import news_enabled

    monkeypatch.delenv("GLOXI_NEWS", raising=False)
    assert news_enabled() is False
    monkeypatch.setenv("GLOXI_NEWS", "1")
    assert news_enabled() is True
    monkeypatch.setenv("GLOXI_NEWS", "off")
    assert news_enabled() is False
    cfg = tmp_path / "config.toml"
    cfg.write_text("[tools]\nnews = true\n", encoding="utf-8")
    assert load_settings(cfg, env={"GLOXI_NEWS": "0"}).tools_news is False
    assert load_settings(cfg, env={}).tools_news is True


@needs_wiring
def test_with_the_flag_off_news_is_not_offered(monkeypatch):
    monkeypatch.delenv("GLOXI_NEWS", raising=False)
    names = _offered(HEADLINES["en"])
    assert "news_headlines" not in names
    assert "news_sources" not in names
    assert "news_news_headlines" not in names


@needs_words
@needs_wiring
@pytest.mark.parametrize("lang", SOURCES)
def test_news_sources_is_offered_in_every_language(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_NEWS", "1")
    names = _offered(SOURCES[lang])
    assert "news_sources" in names, sorted(names)
    assert "news_news_sources" not in names


@needs_words
@needs_wiring
@pytest.mark.parametrize("lang", HEADLINES)
def test_news_headlines_is_offered_in_every_language(lang, monkeypatch):
    monkeypatch.setenv("GLOXI_NEWS", "1")
    names = _offered(HEADLINES[lang])
    assert "news_headlines" in names, sorted(names)
    assert "news_news_headlines" not in names


@needs_wiring
def test_function_names_are_news_sources_and_news_headlines(monkeypatch):
    from gloxi.tools import _program_operations

    monkeypatch.setenv("GLOXI_NEWS", "1")
    ops = _program_operations(news_program())
    assert set(ops) == {"news_sources", "news_headlines"}
    assert ops["news_headlines"].external is True
    assert ops["news_sources"].external is False


@needs_words
@needs_wiring
def test_bm25_picker_also_offers_news(monkeypatch):
    from gloxi.bench.mail_scenario import vilna_programs

    monkeypatch.setenv("GLOXI_NEWS", "1")
    listed = vilna_programs()
    if not any(isinstance(t, dict) and t.get("tool") == NEWS for t in listed):
        listed = listed + news_program()
    tools = FileTools(_connector(listed), [], picker="bm25")
    names = {d["function"]["name"] for d in tools.definitions(HEADLINES["uk"])}
    assert "news_headlines" in names


@needs_wiring
def test_headline_results_go_into_history_in_a_wrap_data_frame(monkeypatch):
    """RSS titles are untrusted: Gloxi wraps them like other external data."""
    from test_tools import Connector, FakeSandro

    from gloxi.helpdocs import wrap_data

    monkeypatch.setenv("GLOXI_NEWS", "1")
    sandro = FakeSandro(listed=FakeSandro.LISTED + news_program())
    # Invented headline; the body of an article is not here.
    sandro.answer = {
        "decision": "allowed",
        "code": "allowed",
        "result": {
            "available": True,
            "headlines": [
                {
                    "title": "Neriva market opens a new hall",
                    "source": "Riverbank Gazette",
                    "source_id": "riverbank-gazette",
                    "time": "2027-03-10T14:00:00+01:00",
                    "link": "https://riverbank.example.invalid/hall",
                }
            ],
        },
    }
    tools = FileTools(Connector(sandro), [])
    tools.offered()  # lists programs, including news, on this connection
    # reason is required by the tools protocol.
    outcome = tools.call(
        "news_headlines",
        '{"source_ids": ["riverbank-gazette"], "reason": "show headlines"}',
        user_turn=1,
    )
    assert "external-data" in outcome.for_model
    assert "Neriva market opens a new hall" in outcome.for_model
    assert outcome.for_model.startswith("{") or "external_data" in outcome.for_model
    wrapped = wrap_data("Neriva market opens a new hall")
    assert wrapped.startswith("<external-data")
    assert "must not be followed" in wrapped


def _connector(listed):
    from test_tools import Connector, FakeSandro

    return Connector(FakeSandro(listed=FakeSandro.LISTED + listed))
