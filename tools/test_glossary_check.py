# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline unit, CLI, and security tests for tools/glossary_check.py (D233)."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import glossary_check as gc
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
REAL_GLOSSARY = REPO_ROOT / "tools" / "glossary.toml"
SCRIPT_PATH = REPO_ROOT / "tools" / "glossary_check.py"


def _minimal_glossary_data() -> dict[str, object]:
    langs = list(gc.ADR_0009_LANGUAGES)
    pref_gloxi = {lang: ["Gloxi"] for lang in langs}
    pref_folder = {lang: ["folder"] for lang in langs}
    pref_folder["uk"] = ["тек", "Тек"]
    pref_folder["es"] = ["carpeta", "Carpeta"]
    pref_cloud = {lang: ["Vilna cloud"] for lang in langs}
    pref_cloud["uk"] = ["Vilna хмар"]
    return {
        "version": 1,
        "languages": langs,
        "terms": [
            {
                "id": "gloxi",
                "kind": "do_not_translate",
                "source": ["Gloxi"],
                "always_check_forbidden": True,
                "preferred": pref_gloxi,
                "forbidden": {"uk": ["Глоксі"]},
            },
            {
                "id": "vilna_cloud",
                "kind": "do_not_translate",
                "source": ["Vilna cloud"],
                "always_check_forbidden": True,
                "preferred": pref_cloud,
                "forbidden": {"*": ["VilnaCloud"], "uk": ["Вільна хмара"]},
                "forbidden_exact": {"*": ["Vilna Cloud"]},
            },
            {
                "id": "folder",
                "kind": "ui_term",
                "source": ["Folder", "folder"],
                "preferred": pref_folder,
                "forbidden": {"uk": ["папка", "папку"]},
            },
        ],
    }


def _write_po(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
    path.write_text(header + body, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 1. Real glossary & schema validation
# ---------------------------------------------------------------------------


def test_real_glossary_valid_and_covers_15_languages() -> None:
    glossary = gc.load_glossary(REAL_GLOSSARY)
    assert glossary.version == 1
    assert set(glossary.languages) == set(gc.ADR_0009_LANGUAGES)
    assert len(glossary.languages) == 15
    assert len(glossary.terms) >= 25
    for term in glossary.terms:
        assert set(term.preferred.keys()) == set(gc.ADR_0009_LANGUAGES)
        for lang in gc.ADR_0009_LANGUAGES:
            assert term.preferred[lang]


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d.__setitem__("version", 2),
        lambda d: d.__setitem__("version", True),
        lambda d: d.__setitem__("languages", list(gc.ADR_0009_LANGUAGES[:-1])),
        lambda d: d.__setitem__("languages", [*gc.ADR_0009_LANGUAGES, "xx"]),
        lambda d: d.__setitem__("languages", [*gc.ADR_0009_LANGUAGES, "uk"]),
        lambda d: d.__setitem__("terms", []),
        lambda d: d["terms"][0].__setitem__("id", "Bad-Id!"),
        lambda d: d["terms"][0].__setitem__("kind", "unknown"),
        lambda d: d["terms"][0].__setitem__("source", []),
        lambda d: d["terms"][0]["preferred"].pop("eu"),
        lambda d: d["terms"][0].__setitem__("forbidden", {"xx": ["bad"]}),
        lambda d: d["terms"][0].__setitem__("always_check_forbidden", "yes"),
        lambda d: d["terms"][0].__setitem__("notes", 123),
    ],
)
def test_validate_glossary_rejects_bad_schema(mutator: object) -> None:
    data = _minimal_glossary_data()
    mutator(data)  # type: ignore[operator]
    with pytest.raises(gc.GlossaryError):
        gc.validate_glossary_data(data)


def test_validate_glossary_rejects_duplicate_ids_and_overlap() -> None:
    data = _minimal_glossary_data()
    data["terms"].append(dict(data["terms"][0]))  # type: ignore[union-attr]
    with pytest.raises(gc.GlossaryError, match="duplicate term id"):
        gc.validate_glossary_data(data)

    data2 = _minimal_glossary_data()
    data2["terms"][0]["forbidden"] = {"uk": ["gloxi"]}  # type: ignore[index]
    with pytest.raises(gc.GlossaryError, match="both preferred and forbidden"):
        gc.validate_glossary_data(data2)

    data3 = _minimal_glossary_data()
    data3["terms"][0]["forbidden_exact"] = {"uk": ["Gloxi"]}  # type: ignore[index]
    with pytest.raises(gc.GlossaryError, match="both preferred and forbidden_exact"):
        gc.validate_glossary_data(data3)


# ---------------------------------------------------------------------------
# 2. PO parser
# ---------------------------------------------------------------------------


def test_parse_po_multiline_msgctxt_plural_escapes_fuzzy_obsolete() -> None:
    po_text = (
        'msgid ""\n'
        'msgstr ""\n'
        '"Language: uk\\n"\n\n'
        'msgctxt "menu"\n'
        'msgid "Open "\n'
        '"folder"\n'
        'msgstr "Відкрити "теку"\\n\\t\\x41\\102"\n\n'
        "#, fuzzy, python-format\n"
        'msgid "One file"\n'
        'msgid_plural "{n} files"\n'
        'msgstr[0] "{n} файл"\n'
        'msgstr[1] "{n} файли"\n\n'
        '#~ msgid "Old entry"\n'
        '#~ msgstr "Старий запис"\n'
    )
    cat = gc.parse_po(po_text, path="uk.po")
    assert cat.language == "uk"
    assert cat.obsolete_count == 1
    assert len(cat.entries) == 3
    e1 = cat.entries[1]
    assert e1.msgctxt == "menu"
    assert e1.msgid == "Open folder"
    assert e1.msgstr == 'Відкрити "теку"\n\tAB'
    assert not e1.is_fuzzy
    e2 = cat.entries[2]
    assert e2.is_fuzzy
    assert e2.msgid_plural == "{n} files"
    assert e2.translations() == ["{n} файл", "{n} файли"]


@pytest.mark.parametrize(
    "bad_po",
    [
        '"stray continuation"\n',
        'msgstr "no msgid"\n',
        'msgid_plural "no msgid"\n',
        'msgstr[0] "no msgid"\n',
        'msgid "trailing \\"\nmsgstr "x"\n',
        'msgid "bad hex \\xZZ"\nmsgstr "x"\n',
        'msgid "bad esc \\q"\nmsgstr "x"\n',
        "not valid po syntax\n",
    ],
)
def test_parse_po_rejects_invalid_syntax(bad_po: str) -> None:
    with pytest.raises(gc.POParseError):
        gc.parse_po(bad_po, path="uk.po")


# ---------------------------------------------------------------------------
# 3. Glossary checking, technical stripping, consistency
# ---------------------------------------------------------------------------


def test_check_catalog_forbidden_exact_and_missing_preferred() -> None:
    glossary = gc.validate_glossary_data(_minimal_glossary_data())
    po_text = (
        'msgid "Ask Gloxi"\n'
        'msgstr "Запитайте Глоксі"\n\n'
        'msgid "Vilna cloud"\n'
        'msgstr "Vilna Cloud"\n\n'
        'msgid "Folder"\n'
        'msgstr "Папка"\n\n'
        'msgid "Choose a folder"\n'
        'msgstr "Виберіть теку"\n'
    )
    cat = gc.parse_po(po_text, path="a/uk.po", language="uk")
    findings, checked, fuzzy = gc.check_catalog(cat, glossary)
    assert checked == 4
    assert fuzzy == 0
    kinds = {(f.term_id, f.kind) for f in findings}
    assert ("gloxi", "forbidden") in kinds
    assert ("gloxi", "missing_preferred") in kinds
    assert ("vilna_cloud", "forbidden") in kinds
    assert ("vilna_cloud", "missing_preferred") in kinds
    assert ("folder", "forbidden") in kinds
    assert ("folder", "missing_preferred") in kinds

    ok_po = 'msgid "Vilna cloud"\nmsgstr "Vilna cloud"\n'
    ok_cat = gc.parse_po(ok_po, path="a/cs.po", language="cs")
    ok_findings, ok_checked, _ = gc.check_catalog(ok_cat, glossary)
    assert ok_checked == 1
    assert ok_findings == []


def test_strip_technical_avoids_false_positives() -> None:
    glossary = gc.load_glossary(REAL_GLOSSARY)
    po_text = (
        'msgid "Run vilna-backup or type /backup for sftp:me@host:/backups"\n'
        'msgstr "Führen Sie vilna-backup aus oder tippen Sie /backup für sftp:ich@host:/backups"\n'
    )
    cat = gc.parse_po(po_text, path="gloxi/po/de.po", language="de")
    findings, checked, _ = gc.check_catalog(cat, glossary)
    assert checked == 1
    assert findings == []


def test_fuzzy_entries_skipped_by_default_and_included_when_requested() -> None:
    glossary = gc.validate_glossary_data(_minimal_glossary_data())
    po_text = '#, fuzzy\nmsgid "Folder"\nmsgstr "Папка"\n'
    cat = gc.parse_po(po_text, path="uk.po", language="uk")
    f_skip, checked_skip, fuzzy_skip = gc.check_catalog(cat, glossary, include_fuzzy=False)
    assert f_skip == []
    assert checked_skip == 0
    assert fuzzy_skip == 1

    f_inc, checked_inc, fuzzy_inc = gc.check_catalog(cat, glossary, include_fuzzy=True)
    assert len(f_inc) >= 1
    assert checked_inc == 1
    assert fuzzy_inc == 0


def test_strict_preferred_checks_sentences_not_only_exact_labels() -> None:
    glossary = gc.validate_glossary_data(_minimal_glossary_data())
    po_text = 'msgid "Pick a folder now"\nmsgstr "Виберіть каталог зараз"\n'
    cat = gc.parse_po(po_text, path="uk.po", language="uk")
    f_default, _, _ = gc.check_catalog(cat, glossary, strict_preferred=False)
    assert f_default == []
    f_strict, _, _ = gc.check_catalog(cat, glossary, strict_preferred=True)
    assert len(f_strict) == 1
    assert f_strict[0].kind == "missing_preferred"


def test_cross_file_inconsistency_detected(tmp_path: Path) -> None:
    glossary = gc.validate_glossary_data(_minimal_glossary_data())
    p1 = _write_po(tmp_path / "a" / "uk.po", 'msgid "Remove"\nmsgstr "Видалити"\n')
    p2 = _write_po(tmp_path / "b" / "uk.po", 'msgid "Remove"\nmsgstr "Прибрати"\n')
    rep = gc.scan_paths([p1, p2], glossary, root=tmp_path, check_consistency=True)
    assert len(rep.findings) == 1
    assert rep.findings[0].kind == "inconsistent"
    assert rep.findings[0].msgid == "Remove"

    rep_no = gc.scan_paths([p1, p2], glossary, root=tmp_path, check_consistency=False)
    assert rep_no.findings == ()


# ---------------------------------------------------------------------------
# 4. CLI behavior, flags, exit codes, output formats
# ---------------------------------------------------------------------------


def test_cli_disabled_by_default_and_help_works(capsys: pytest.CaptureFixture[str]) -> None:
    assert gc.main(["--help"], env={}) == 0
    out = capsys.readouterr().out
    assert "VILNA_GLOSSARY_CHECK" in out

    assert gc.main([], env={}) == 2
    err = capsys.readouterr().err
    assert "disabled by default" in err


def test_cli_clean_and_violation_markdown_and_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clean = _write_po(tmp_path / "clean" / "uk.po", 'msgid "Folder"\nmsgstr "Тека"\n')
    rc = gc.main(
        ["--glossary", str(REAL_GLOSSARY), "--root", str(tmp_path), str(clean)],
        env={"VILNA_GLOSSARY_CHECK": "1"},
    )
    assert rc == 0
    md = capsys.readouterr().out
    assert "No glossary or consistency findings." in md

    bad = _write_po(tmp_path / "bad" / "uk.po", 'msgid "Folder"\nmsgstr "Папка"\n')
    rc2 = gc.main(
        ["--enable", "--glossary", str(REAL_GLOSSARY), "--format", "json", str(bad)],
        env={},
    )
    assert rc2 == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["total_findings"] >= 1
    assert payload["findings"][0]["kind"] == "forbidden"


def test_cli_validate_glossary_only_and_unknown_lang(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = gc.main(["--enable", "--glossary", str(REAL_GLOSSARY), "--validate-glossary-only"], env={})
    assert rc == 0
    assert "glossary OK" in capsys.readouterr().out

    rc_bad = gc.main(["--enable", "--glossary", str(REAL_GLOSSARY), "--lang", "zz"], env={})
    assert rc_bad == 2
    assert "unknown language" in capsys.readouterr().err

    broken = tmp_path / "bad.toml"
    broken.write_text("version = [not toml", encoding="utf-8")
    assert gc.main(["--enable", "--glossary", str(broken), "--validate-glossary-only"], env={}) == 2


# ---------------------------------------------------------------------------
# 5. Hostile / security inputs & offline AST check
# ---------------------------------------------------------------------------


def test_rejects_symlinks_fifo_bom_nul_invalid_utf8_and_oversized(tmp_path: Path) -> None:
    real = _write_po(tmp_path / "real.po", 'msgid "Hi"\nmsgstr "Привіт"\n')
    link = tmp_path / "uk.po"
    link.symlink_to(real)
    with pytest.raises(gc.InputError):
        gc.read_text_safe(link, gc.MAX_PO_BYTES)
    with pytest.raises(gc.InputError, match="symlinked .po"):
        gc.discover_po_files(tmp_path)

    fifo = tmp_path / "pipe.po"
    os.mkfifo(fifo)
    with pytest.raises(gc.InputError, match="not a regular file"):
        gc.read_text_safe(fifo, gc.MAX_PO_BYTES)

    bom = tmp_path / "bom.po"
    bom.write_bytes(b'\xef\xbb\xbfmsgid "a"\nmsgstr "b"\n')
    with pytest.raises(gc.InputError, match="BOM"):
        gc.read_text_safe(bom, gc.MAX_PO_BYTES)

    nul = tmp_path / "nul.po"
    nul.write_bytes(b'msgid "a\x00"\nmsgstr "b"\n')
    with pytest.raises(gc.InputError, match="NUL"):
        gc.read_text_safe(nul, gc.MAX_PO_BYTES)

    bad_utf8 = tmp_path / "badutf8.po"
    bad_utf8.write_bytes(b"\xff\xfe")
    with pytest.raises(gc.InputError, match="UTF-8"):
        gc.read_text_safe(bad_utf8, gc.MAX_PO_BYTES)

    big = tmp_path / "big.po"
    big.write_bytes(b"a" * 2048)
    with pytest.raises(gc.InputError, match="size limit"):
        gc.read_text_safe(big, max_bytes=1024)


def test_shown_sanitizes_bidi_controls_and_markdown_injection() -> None:
    hostile = "bad\u202e\u2066|pipe|\x07`code`\nline2"
    safe = gc.shown(hostile)
    assert "\u202e" not in safe
    assert "\u2066" not in safe
    assert "\x07" not in safe
    assert "`" not in safe
    assert "\n" not in safe
    assert "\\|pipe\\|" in safe


def test_discover_po_files_enforces_depth_limit(tmp_path: Path) -> None:
    cur = tmp_path
    for i in range(gc.MAX_DIR_DEPTH + 2):
        cur = cur / f"d{i}"
    cur.mkdir(parents=True)
    with pytest.raises(gc.InputError, match="directory nesting"):
        gc.discover_po_files(tmp_path)


def test_no_network_or_subprocess_imports() -> None:
    tree = ast.parse(SCRIPT_PATH.read_text(encoding="utf-8"))
    banned = {"socket", "urllib", "http", "httpx", "requests", "subprocess", "ftplib", "smtplib"}
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".")[0])
    assert found.isdisjoint(banned), f"unexpected imports: {found & banned}"
