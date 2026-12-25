# SPDX-License-Identifier: Apache-2.0
"""Search by what an app is for, in the person's words (#619)."""

from __future__ import annotations

import pytest

from vilna_mcp_apps.apps import Apps, MemoryBackend
from vilna_mcp_apps.appstream import Component, read_hidden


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
