# SPDX-License-Identifier: Apache-2.0
"""Catalog of invented sources: filters, https-only, no real feed claims."""

from __future__ import annotations

from pathlib import Path

import pytest

from vilna_mcp_news.catalog import (
    CatalogError,
    builtin_sources,
    filter_sources,
    load_catalog,
    load_catalog_file,
    public_row,
    source_from_row,
)

LANGS = [
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
]


def test_builtin_catalog_covers_all_fifteen_languages_and_is_invented():
    sources = builtin_sources()
    assert len(sources) == 15
    assert {s.language for s in sources} == set(LANGS)
    for source in sources:
        assert source.verified is False
        assert source.url.startswith("https://")
        assert "example.invalid" in source.url
        row = public_row(source)
        assert set(row) == {"id", "name", "language", "country"}
        assert "url" not in row
        assert "http://" not in source.url


@pytest.mark.parametrize("lang", LANGS)
def test_filter_by_language_returns_that_language_only(lang):
    found = filter_sources(builtin_sources(), language=lang)
    assert found
    assert all(s.language == lang for s in found)


def test_filter_by_country_is_case_insensitive():
    found = filter_sources(builtin_sources(), country="es")
    assert {s.country for s in found} == {"ES"}
    assert {s.language for s in found} >= {"en", "es", "ca", "ca@valencia", "gl", "eu"}


def test_unknown_language_or_country_is_an_empty_list_not_an_invention():
    assert filter_sources(builtin_sources(), language="xx") == []
    assert filter_sources(builtin_sources(), country="ZZ") == []
    both = filter_sources(builtin_sources(), language="uk", country="ES")
    assert both == []


def test_catalog_file_round_trip(tmp_path: Path):
    path = tmp_path / "demo.toml"
    path.write_text(
        """
[[sources]]
id = "demo-sheet"
name = "Demo Sheet"
language = "en"
country = "pt"
url = "https://feeds.example.invalid/demo.xml"
verified = false
note = "Invented for tests (D132). Not a real feed."
""",
        encoding="utf-8",
    )
    sources = load_catalog_file(path)
    assert len(sources) == 1
    assert sources[0].id == "demo-sheet"
    assert sources[0].country == "PT"
    assert sources[0].verified is False
    assert load_catalog(path) == sources


def test_http_and_userinfo_urls_are_rejected():
    base = {
        "id": "x",
        "name": "X",
        "language": "en",
        "country": "ES",
        "url": "http://feeds.example.invalid/x.xml",
    }
    with pytest.raises(CatalogError, match="https"):
        source_from_row(base)
    base["url"] = "https://user:pass@feeds.example.invalid/x.xml"
    with pytest.raises(CatalogError, match="userinfo"):
        source_from_row(base)
    base["url"] = "https://feeds.example.invalid:8443/x.xml"
    with pytest.raises(CatalogError, match="port"):
        source_from_row(base)


def test_duplicate_ids_and_empty_files_are_rejected(tmp_path: Path):
    path = tmp_path / "bad.toml"
    path.write_text("sources = []\n", encoding="utf-8")
    with pytest.raises(CatalogError):
        load_catalog_file(path)
    path.write_text(
        """
[[sources]]
id = "same"
name = "A"
language = "en"
country = "ES"
url = "https://feeds.example.invalid/a.xml"
[[sources]]
id = "same"
name = "B"
language = "en"
country = "ES"
url = "https://feeds.example.invalid/b.xml"
""",
        encoding="utf-8",
    )
    with pytest.raises(CatalogError, match="duplicate"):
        load_catalog_file(path)


def test_verified_must_be_explicit_true():
    row = {
        "id": "x",
        "name": "X",
        "language": "en",
        "country": "ES",
        "url": "https://feeds.example.invalid/x.xml",
        "verified": "yes",
    }
    assert source_from_row(row).verified is False
