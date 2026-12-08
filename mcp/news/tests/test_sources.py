# SPDX-License-Identifier: Apache-2.0
"""Offline tests for the news-source catalog and its loader (D134)."""

from __future__ import annotations

from pathlib import Path

import pytest

from vilna_mcp_news import sources as catalog

LANGS = list(catalog.LANGUAGES)


def test_shipped_catalog_covers_all_fifteen_languages_with_two_to_four_sources():
    items = catalog.load_catalog()
    assert items
    by_lang = {lang: [s for s in items if s.language == lang] for lang in LANGS}
    assert set(by_lang) == set(LANGS)
    for lang, group in by_lang.items():
        assert 2 <= len(group) <= 4, lang
        assert all(s.language == lang for s in group)


def test_shipped_catalog_uses_https_unique_ids_and_allowed_types():
    items = catalog.load_catalog()
    ids = [s.id for s in items]
    urls = [s.url.casefold() for s in items]
    assert len(ids) == len(set(ids))
    assert len(urls) == len(set(urls))
    for source in items:
        assert source.url.startswith("https://")
        assert "http://" not in source.url
        assert source.kind in catalog.TYPES
        assert source.country.isupper() and len(source.country) == 2
        assert source.country not in {"RU", "BY"}
        assert source.note
        assert isinstance(source.verified, bool)


def test_shipped_catalog_has_no_russian_or_belarusian_hosts():
    items = catalog.load_catalog()
    for source in items:
        host = source.url.split("/")[2].casefold()
        assert not host.endswith(".ru")
        assert not host.endswith(".by")
        assert "rt.com" not in host
        assert "sputnik" not in host
        assert "tass." not in host


def test_filter_by_language_returns_that_language_only():
    items = catalog.load_catalog()
    for lang in LANGS:
        found = catalog.filter_sources(items, language=lang)
        assert found
        assert all(s.language == lang for s in found)


def test_filter_by_country_is_case_insensitive():
    items = catalog.load_catalog()
    found = catalog.filter_sources(items, country="es")
    assert found
    assert {s.country for s in found} == {"ES"}


def test_unknown_language_or_country_is_an_empty_list_not_an_invention():
    items = catalog.load_catalog()
    assert catalog.filter_sources(items, language="xx") == []
    assert catalog.filter_sources(items, country="ZZ") == []
    both = catalog.filter_sources(items, language="uk", country="ES")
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
type = "private"
verified = false
note = "Invented for tests (D134). Not a real feed."
""",
        encoding="utf-8",
    )
    items = catalog.load_catalog_file(path)
    assert len(items) == 1
    assert items[0].id == "demo-sheet"
    assert items[0].country == "PT"
    assert items[0].verified is False
    assert items[0].kind == "private"
    assert catalog.load_catalog(path) == items


def test_http_and_userinfo_urls_are_rejected():
    base = {
        "id": "x",
        "name": "X",
        "language": "en",
        "country": "ES",
        "url": "http://feeds.example.invalid/x.xml",
        "type": "private",
        "verified": False,
        "note": "Invented.",
    }
    with pytest.raises(catalog.CatalogError, match="https"):
        catalog.source_from_row(base)
    base["url"] = "https://user:pass@feeds.example.invalid/x.xml"
    with pytest.raises(catalog.CatalogError, match="userinfo"):
        catalog.source_from_row(base)
    base["url"] = "https://feeds.example.invalid:8443/x.xml"
    with pytest.raises(catalog.CatalogError, match="port"):
        catalog.source_from_row(base)


def test_duplicate_ids_and_empty_files_are_rejected(tmp_path: Path):
    path = tmp_path / "bad.toml"
    path.write_text("sources = []\n", encoding="utf-8")
    with pytest.raises(catalog.CatalogError):
        catalog.load_catalog_file(path)
    path.write_text(
        """
[[sources]]
id = "same"
name = "A"
language = "en"
country = "ES"
url = "https://feeds.example.invalid/a.xml"
type = "private"
verified = false
note = "Invented."
[[sources]]
id = "same"
name = "B"
language = "en"
country = "ES"
url = "https://feeds.example.invalid/b.xml"
type = "private"
verified = false
note = "Invented."
""",
        encoding="utf-8",
    )
    with pytest.raises(catalog.CatalogError, match="duplicate"):
        catalog.load_catalog_file(path)


def test_verified_must_be_a_boolean():
    row = {
        "id": "x",
        "name": "X",
        "language": "en",
        "country": "ES",
        "url": "https://feeds.example.invalid/x.xml",
        "type": "private",
        "verified": "yes",
        "note": "Invented.",
    }
    with pytest.raises(catalog.CatalogError, match="boolean"):
        catalog.source_from_row(row)


def test_broken_toml_and_missing_file_are_rejected(tmp_path: Path):
    missing = tmp_path / "nope.toml"
    with pytest.raises(catalog.CatalogError, match="cannot read"):
        catalog.load_catalog_file(missing)
    bad = tmp_path / "bad.toml"
    bad.write_text("[[[not toml", encoding="utf-8")
    with pytest.raises(catalog.CatalogError, match="cannot read"):
        catalog.load_catalog_file(bad)


def test_default_path_is_beside_the_module():
    path = catalog.default_path()
    assert path.name == "sources.toml"
    assert path.parent == Path(catalog.__file__).resolve().parent
    assert path.is_file()


@pytest.mark.parametrize("lang", LANGS)
def test_each_language_is_filterable(lang: str):
    found = catalog.filter_sources(catalog.load_catalog(), language=lang)
    assert {s.language for s in found} == {lang}
