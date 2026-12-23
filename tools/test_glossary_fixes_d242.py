#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""D242: glossary discrepancies of tools/glossary_check.py and the proposed fixes.

Offline, no root, standard library + pytest only. The repository catalogues are
only read. Tests marked ``xfail(strict=True)`` describe the state after the D242
proposal (unified diff in the delivery, not applied): they fail on unchanged
``origin/main`` and pass once the proposal is applied.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent
REPO_ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))

import glossary_check as gc  # noqa: E402

GLOSSARY = TOOLS / "glossary.toml"

FIX = "fails on unchanged origin/main; passes once the D242 proposal is applied"

# Findings of the default report that stay after the proposal. Each is a
# context difference (verb vs noun, different action), grammatical agreement,
# a difference of mood/style, or a synonym that needs a translator's decision.
REMAINING_CONTEXTUAL: frozenset[tuple[str, str]] = frozenset(
    {
        ("ca", "Remove"),
        ("ca", "Download"),
        ("ca@valencia", "Remove"),
        ("ca@valencia", "Download"),
        ("cs", "Remove"),
        ("de", "Turn on the VPN kill switch"),
        ("es", "Remove"),
        ("es", "Connected"),
        ("eu", "Download"),
        ("fr", "Remove"),
        ("gl", "Remove"),
        ("gl", "Download"),
        ("it", "Connect"),
        ("it", "Connected"),
        ("it", "Turn on the VPN kill switch"),
        ("it", "You said no"),
        ("lt", "Close"),
        ("lt", "Something else"),
        ("pl", "Done"),
        ("pl", "You said no"),
        ("pl", "Turn on the VPN kill switch"),
        ("pt", "Download"),
        ("ro", "Cancel"),
        ("ro", "Download"),
        ("ro", "Turn on the VPN kill switch"),
        ("uk", "Remove"),
        ("uk", "Done"),
        ("uk", "Download"),
    }
)

# Formal / polite form expected for "You said no" (cs, de, lt, pt, ro address
# the user formally or impersonally in the other catalogues).
FORMAL_YOU_SAID_NO = {
    "cs": "Odmítli jste",
    "de": "Sie haben abgelehnt",
    "lt": "Atsisakėte",
    "pt": "Respondeu que não",
    "ro": "Ați refuzat",
}

ROMANIAN_INSTALLER_BUTTONS = {
    "Send": "Trimite",
    "Remove": "Elimină",
    "Install": "Instalează",
    "Close": "Închide",
}

PLACEHOLDER_RE = re.compile(r"\{[^{}]*\}")
DECLINED_VILNA_RE = re.compile(r"\bВільн(?:ої|ій|у|ою)\b")


def _catalogs() -> list[gc.Catalog]:
    catalogs = []
    for path in gc.discover_po_files(REPO_ROOT):
        rel = path.resolve().relative_to(REPO_ROOT).as_posix()
        text = gc.read_text_safe(path, gc.MAX_PO_BYTES)
        catalogs.append(gc.parse_po(text, path=rel, language=path.stem))
    return catalogs


CATALOGS = _catalogs()


def _entries(language: str) -> list[tuple[str, gc.POEntry]]:
    out = []
    for cat in CATALOGS:
        if cat.language != language:
            continue
        for entry in cat.entries:
            if not entry.is_header:
                out.append((cat.path, entry))
    return out


def _translation(path: str, msgid: str) -> str:
    for cat in CATALOGS:
        if cat.path != path:
            continue
        for entry in cat.entries:
            if entry.msgid == msgid and not entry.is_header:
                return entry.msgstr
    raise AssertionError(f"{path}: msgid {msgid!r} not found")


def _report() -> gc.Report:
    glossary = gc.load_glossary(GLOSSARY)
    paths = gc.discover_po_files(REPO_ROOT)
    return gc.scan_paths(paths, glossary, root=REPO_ROOT)


def _glossary_terms() -> dict[str, gc.Term]:
    return {term.id: term for term in gc.load_glossary(GLOSSARY).terms}


# ---------------------------------------------------------------------------
# Invariants: true on origin/main and after the proposal
# ---------------------------------------------------------------------------


def test_glossary_is_valid_and_has_the_cloud_and_folder_terms() -> None:
    terms = _glossary_terms()
    assert {"vilna_cloud", "vilna_os", "folder", "app", "account"} <= set(terms)
    assert terms["vilna_cloud"].kind == "do_not_translate"
    assert "Vilna Cloud" in terms["vilna_cloud"].forbidden_exact.get("*", ())
    assert "VilnaCloud" in terms["vilna_cloud"].forbidden.get("*", ())


def test_uk_interface_names_the_cloud_vilna_cloud_in_ukrainian() -> None:
    found = [
        (path, entry.msgstr)
        for path, entry in _entries("uk")
        if "Vilna cloud" in entry.msgid and entry.msgstr
    ]
    assert len(found) == 3
    for path, msgstr in found:
        assert "Вільна хмара" in msgstr, (path, msgstr)


def test_uk_interface_never_declines_the_name_vilna() -> None:
    bad = [
        (path, text)
        for path, entry in _entries("uk")
        for text in entry.translations()
        if DECLINED_VILNA_RE.search(text)
    ]
    assert bad == []


def test_uk_cloud_name_stays_in_the_nominative() -> None:
    declined = ("Вільної хмари", "Вільній хмарі", "Вільну хмару", "хмара Vilna")
    bad = [
        (path, form)
        for path, entry in _entries("uk")
        for text in entry.translations()
        for form in declined
        if form in text
    ]
    assert bad == []


def test_english_source_strings_spell_vilna_cloud_with_lowercase_c() -> None:
    ids = {entry.msgid for _, entry in _entries("uk")}
    cloud = sorted(m for m in ids if "vilna cloud" in m.lower())
    assert cloud == [
        "The Vilna cloud is not open yet in this preview. Choose another place.",
        "Vilna cloud",
        "Vilna cloud (EU)",
    ]


def test_no_catalogue_writes_vilnacloud_as_one_word() -> None:
    bad = [
        (cat.path, text)
        for cat in CATALOGS
        for entry in cat.entries
        for text in entry.translations()
        if "VilnaCloud" in text
    ]
    assert bad == []


def test_every_translation_keeps_the_placeholders_of_its_source() -> None:
    bad = []
    for cat in CATALOGS:
        for entry in cat.entries:
            if entry.is_header or not entry.msgstr:
                continue
            want = sorted(PLACEHOLDER_RE.findall(entry.msgid))
            got = sorted(PLACEHOLDER_RE.findall(entry.msgstr))
            if want != got:
                bad.append((cat.path, entry.line))
    assert bad == []


def test_download_button_and_download_size_label_are_different_contexts() -> None:
    # gloxi "Download" is a dialog button (verb); sandro "Download" is a preview
    # label whose value is a size such as "120.0 MB" (noun).
    assert _translation("gloxi/po/uk.po", "Download") == "Завантажити"
    assert _translation("sandro/src/sandro/locale/uk.po", "Download") == "Завантаження"


def test_remove_means_uninstall_in_debapps_and_drop_partition_in_installer() -> None:
    assert _translation("debapps/src/vilna_deb/locale/uk.po", "Remove") == "Видалити"
    assert _translation("installer/src/vilna_installer/locale/uk.po", "Remove") == "Прибрати"


def test_connected_feminine_agreement_with_vpn_in_spanish_and_italian() -> None:
    assert _translation("gloxi/po/es.po", "Connected") == "Conectada"
    assert _translation("gloxi/po/it.po", "Connected") == "Connessa"


def test_report_has_no_finding_outside_the_known_kinds() -> None:
    report = _report()
    assert report.files_scanned == 99
    assert {f.kind for f in report.findings} <= {"forbidden", "missing_preferred", "inconsistent"}


# ---------------------------------------------------------------------------
# Proposed fixes: xfail(strict=True) until the D242 proposal is applied
# ---------------------------------------------------------------------------


@pytest.mark.xfail(strict=True, reason=FIX)
def test_glossary_accepts_the_uk_interface_cloud_name() -> None:
    term = _glossary_terms()["vilna_cloud"]
    forbidden = term.forbidden.get("uk", ())
    assert "Вільна хмара" not in forbidden
    assert any("Вільна хмара".lower().startswith(p.lower()) for p in term.preferred["uk"])


@pytest.mark.xfail(strict=True, reason=FIX)
def test_glossary_still_forbids_declined_uk_cloud_name() -> None:
    term = _glossary_terms()["vilna_cloud"]
    forbidden = set(term.forbidden.get("uk", ()))
    assert {"Вільної хмари", "Вільній хмарі", "Вільну хмару", "хмара Vilna"} <= forbidden
    assert not any(p.lower().startswith("vilna хмар") for p in term.preferred["uk"])


@pytest.mark.xfail(strict=True, reason=FIX)
def test_glossary_lists_instrumental_plural_of_forbidden_folder_word() -> None:
    term = _glossary_terms()["folder"]
    assert "папками" in term.forbidden.get("uk", ())


@pytest.mark.xfail(strict=True, reason=FIX)
def test_no_forbidden_glossary_variant_in_any_catalogue() -> None:
    bad = [f for f in _report().findings if f.kind == "forbidden"]
    assert bad == [], [(f.language, f.path, f.line, f.term_id) for f in bad]


@pytest.mark.xfail(strict=True, reason=FIX)
def test_no_missing_preferred_term_in_default_report() -> None:
    bad = [f for f in _report().findings if f.kind == "missing_preferred"]
    assert bad == [], [(f.language, f.path, f.line, f.term_id) for f in bad]


@pytest.mark.xfail(strict=True, reason=FIX)
def test_uk_folder_is_always_teka() -> None:
    bad = [
        (path, text)
        for path, entry in _entries("uk")
        for text in entry.translations()
        if re.search(r"\bпапк", text, re.IGNORECASE)
    ]
    assert bad == []


@pytest.mark.xfail(strict=True, reason=FIX)
def test_uk_app_is_always_prohrama() -> None:
    bad = [
        (path, text)
        for path, entry in _entries("uk")
        for text in entry.translations()
        if re.search(r"\bзастосун", text, re.IGNORECASE)
    ]
    assert bad == []


@pytest.mark.xfail(strict=True, reason=FIX)
def test_uk_account_is_always_oblikovyi_zapys() -> None:
    bad = [
        (path, text)
        for path, entry in _entries("uk")
        for text in entry.translations()
        if re.search(r"\bакк?аунт", text, re.IGNORECASE)
    ]
    assert bad == []


@pytest.mark.xfail(strict=True, reason=FIX)
def test_german_catalogues_use_vilna_cloud_lowercase() -> None:
    bad = [
        (path, text)
        for path, entry in _entries("de")
        for text in entry.translations()
        if "Vilna Cloud" in text
    ]
    assert bad == []


@pytest.mark.xfail(strict=True, reason=FIX)
@pytest.mark.parametrize("language", sorted(FORMAL_YOU_SAID_NO))
def test_you_said_no_uses_the_same_register_everywhere(language: str) -> None:
    variants = {
        entry.msgstr
        for _, entry in _entries(language)
        if entry.msgid == "You said no" and entry.msgstr
    }
    assert variants == {FORMAL_YOU_SAID_NO[language]}


@pytest.mark.xfail(strict=True, reason=FIX)
@pytest.mark.parametrize(("msgid", "expected"), sorted(ROMANIAN_INSTALLER_BUTTONS.items()))
def test_romanian_installer_buttons_match_other_catalogues(msgid: str, expected: str) -> None:
    assert _translation("installer/src/vilna_installer/locale/ro.po", msgid) == expected


@pytest.mark.xfail(strict=True, reason=FIX)
def test_uk_connected_uses_one_verb() -> None:
    variants = {
        entry.msgstr for _, entry in _entries("uk") if entry.msgid == "Connected" and entry.msgstr
    }
    assert variants == {"Підключено"}


@pytest.mark.xfail(strict=True, reason=FIX)
def test_french_apostrophe_is_typographic_in_both_mullvad_strings() -> None:
    msgid = "I have a Mullvad account number or code"
    a = _translation("gloxi/po/fr.po", msgid)
    b = _translation("installer/src/vilna_installer/locale/fr.po", msgid)
    assert a == b
    assert "’" in b


@pytest.mark.xfail(strict=True, reason=FIX)
def test_romanian_synonyms_are_unified() -> None:
    assert _translation("sandro/src/sandro/locale/ro.po", "not given") == "neprecizat"
    assert (
        _translation("reports/feedback/src/vilna_feedback/locale/ro.po", "Conversation with Gloxi")
        == "Conversație cu Gloxi"
    )


@pytest.mark.xfail(strict=True, reason=FIX)
def test_remaining_inconsistencies_are_only_the_documented_contextual_ones() -> None:
    found = {(f.language, f.msgid) for f in _report().findings if f.kind == "inconsistent"}
    assert found == set(REMAINING_CONTEXTUAL)


@pytest.mark.xfail(strict=True, reason=FIX)
def test_default_report_total_is_at_most_28() -> None:
    assert len(_report().findings) <= 28
