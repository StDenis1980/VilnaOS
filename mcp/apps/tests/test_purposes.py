# SPDX-License-Identifier: Apache-2.0
"""Search by what an app is for, in the person's words (#619)."""

from __future__ import annotations

import pytest

from vilna_mcp_apps.apps import Apps, MemoryBackend
from vilna_mcp_apps.appstream import Component, parse_components, read_hidden, read_picks
from vilna_mcp_apps.purposes import purposes


def app(id_, name, summary, *categories, keywords=()):
    return Component(
        id=id_,
        names={"": name},
        summaries={"": summary},
        categories=list(categories),
        keywords=list(keywords),
    )


CATALOGUE = [
    app("org.x.Cut", "Cut", "Video editor", "AudioVideo", "Video", "AudioVideoEditing"),
    app("org.x.Play", "Play", "Video player", "AudioVideo", "Video", "Player"),
    app("org.x.Easel", "Easel", "Painting for artists", "Graphics", "2DGraphics",
        "RasterGraphics"),
    app("org.x.Safe", "Safe", "Password manager", "Utility"),
    app("org.x.Knight", "Knight", "Play chess", "Game", "BoardGame"),
    app("org.x.Rows", "Rows", "Spreadsheet", "Office", "Spreadsheet"),
    app("org.x.CutPlus", "Cut Plus", "Video editor with more", "Video", "AudioVideoEditing"),
]  # fmt: skip


def found(query, **kwargs):
    apps = Apps(MemoryBackend({"flathub": CATALOGUE}), **kwargs)
    return [a["app_id"].rsplit(".", 1)[1] for a in apps.search(query)["apps"]]


@pytest.mark.parametrize(
    "query",
    [
        "монтажу відео",
        "to edit videos",
        "para editar vídeos",
        "do montażu wideo",
        "Videoschneiden",
        "pour monter des vidéos",
        "per montare video",
        "pentru editare video",
        "na úpravu videa",
        "vaizdo įrašams redaguoti",
        "per editar vídeos",
        "para editar vídeos",
        "bideoak editatzeko",
    ],
)
def test_a_purpose_in_any_language_finds_the_apps_that_serve_it(query):
    assert set(found(query)) == {"Cut", "CutPlus"}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("щоб дивитися відео", ["Play"]),
        ("для малювання", ["Easel"]),
        ("zum Zeichnen", ["Easel"]),
        ("для паролів", ["Safe"]),
        ("гру в шахи", ["Knight"]),
        ("для таблиць", ["Rows"]),
    ],
)
def test_a_purpose_does_not_bring_unrelated_apps(query, expected):
    assert found(query) == expected


def test_picks_come_first_unless_an_app_is_named():
    assert found("монтаж відео", picks={"org.x.CutPlus": "music"}) == ["CutPlus", "Cut"]
    assert found("Cut", picks={"org.x.CutPlus": "music"}) == ["Cut", "CutPlus"]


def test_an_unknown_purpose_finds_nothing():
    assert found("для настроювання терменвокса") == []


def test_apps_the_store_hides_are_not_offered(tmp_path):
    xml = tmp_path / "hidden.xml"
    xml.write_text(
        '<components><component merge="remove-component"><id>org.x.Cut</id></component>'
        "</components>"
    )
    hidden = read_hidden([xml, tmp_path / "missing.xml"])
    assert found("to edit videos", hidden=hidden) == ["CutPlus"]


def test_an_app_whose_id_ends_in_desktop_is_not_lost():
    xml = (
        '<components><component type="desktop-application"><id>org.telegram.desktop</id>'
        "<name>Telegram</name>"
        '<bundle type="flatpak">app/org.telegram.desktop/x86_64/stable</bundle></component>'
        '<component type="desktop"><id>org.x.Old.desktop</id><name>Old</name></component>'
        "</components>"
    )
    assert [c.id for c in parse_components(xml.encode())] == ["org.telegram.desktop", "org.x.Old"]


def test_a_short_word_matches_only_the_start_of_a_word():
    catalogue = [
        app("org.x.Board", "Board", "Дизайн печатных плат"),
        app("org.x.Talk", "Talk", "Чат для друзів"),
    ]
    apps = Apps(MemoryBackend({"flathub": catalogue}))
    assert [a["app_id"] for a in apps.search("чат")["apps"]] == ["org.x.Talk"]


def test_a_pick_whose_id_ends_in_desktop_is_still_a_pick(tmp_path):
    xml = tmp_path / "picks.xml"
    xml.write_text(
        '<components><component merge="append"><id>org.telegram.desktop</id>'
        '<custom><value key="Vilna::Pick">internet</value></custom></component></components>'
    )
    assert read_picks([xml]) == {"org.telegram.desktop": "internet"}


def test_the_narrower_purpose_wins_over_games_and_documents():
    assert [p.name for p in purposes("гру в шахи")] == ["chess"]
    assert [p.name for p in purposes("escanear documentos")] == ["scanning"]
    assert [p.name for p in purposes("для читання книжок")] == ["e-books"]


@pytest.mark.parametrize(
    "query",
    ["обрізати відео", "склеїти ролик", "trim a video", "recortar un vídeo", "przyciąć wideo",
     "couper une vidéo", "vaizdo įrašą apkirpti", "bideoa moztu"],
)  # fmt: skip
def test_cutting_a_video_is_video_editing(query):
    assert set(found(query)) == {"Cut", "CutPlus"}


def test_compressing_a_video_is_not_an_archive():
    assert [p.name for p in purposes("стиснути відео")] == ["video conversion"]


def test_what_only_shares_words_is_kept_apart_from_answers():
    apps = Apps(MemoryBackend({"flathub": CATALOGUE}), hidden=frozenset({"org.x.CutPlus"}))
    result = apps.search("artists theremin")
    assert result["apps"] == []
    assert [a["name"] for a in result["close"]] == ["Easel"]
    assert "close" not in apps.search("chess")
    assert apps.search("theremin")["close"] == []


def test_among_equals_the_app_whose_name_fits_better_comes_first():
    catalogue = [
        app("org.x.A", "Alpha", "Organise your recipes and also a little cooking"),
        app("org.x.Z", "Zeta", "Cooking recipes", keywords=("recipes", "cooking")),
    ]
    apps = Apps(MemoryBackend({"flathub": catalogue}))
    assert [a["name"] for a in apps.search("cooking recipes")["apps"]] == ["Zeta", "Alpha"]


@pytest.mark.parametrize("query", ['" OR *', 'NEAR( "a', "відео AND NOT"])
def test_the_index_reads_no_query_syntax(query):
    apps = Apps(MemoryBackend({"flathub": CATALOGUE}))
    assert apps.search(query)["apps"] == []
