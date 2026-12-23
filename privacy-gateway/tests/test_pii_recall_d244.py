# SPDX-License-Identifier: Apache-2.0
"""Offline recall-lift and precision-guard tests for D244 (privacy-gateway).

All data in these tests is synthetic: specimen checksum-valid IDs, RFC 3849
documentation IPv6 addresses (2001:db8::/32), link-local fe80::, and invented
names/labels. Cases that depend on the proposed D244 diff to
privacy_gateway/detectors.py are marked with strict xfail so they document
the exact baseline gaps on origin/main and turn into XPASS once the proposed
diff is applied.
"""

from __future__ import annotations

import time
from pathlib import Path

import pii_bench
import pytest

from privacy_gateway import Kind, Masker, detect
from privacy_gateway import detectors as det

CORPUS_D244 = (
    Path(__file__).resolve().parents[1] / "bench" / "pg_bench" / "data" / "pii_cases_d244.toml"
)
DIFF_REASON = "Requires proposed D244 diff to privacy_gateway/detectors.py"

# Negative cases in pii_cases_d244.toml that currently false-positive as PHONE on origin/main.
_BASELINE_FP_IDS = frozenset(
    {
        "d244-neg-uk-bad-rnokpp",
        "d244-neg-pl-bad-pesel",
        "d244-neg-de-bad-steuer",
        "d244-neg-lt-bad-kodas",
        "d244-neg-ro-bad-cnp",
        "d244-neg-fr-bad-nir",
        "d244-neg-pl-unlabelled-nip",
        "d244-neg-uk-bad-unzr-month",
        "d244-neg-uk-bad-unzr-year",
        "d244-neg-uk-version-1",
        "d244-neg-en-version-2",
    }
)

_CASES = pii_bench.load_corpus(CORPUS_D244)
_POS_CASES = [c for c in _CASES if c.expected]
_NEG_CASES = [c for c in _CASES if not c.expected]


def _case_param(case: pii_bench.BenchCase, *, expect_fail: bool):
    marks = [pytest.mark.xfail(strict=True, reason=DIFF_REASON)] if expect_fail else []
    return pytest.param(case, id=case.id, marks=marks)


# --- 1. Corpus structure and synthetic-data guarantees ------------------------


def test_d244_corpus_loads_and_has_expected_shape():
    assert len(_CASES) == 95
    assert len(_POS_CASES) == 71
    assert len(_NEG_CASES) == 24
    ids = [c.id for c in _CASES]
    assert len(ids) == len(set(ids))
    langs = {c.lang for c in _CASES}
    assert {"uk", "es", "ca", "pt", "pl", "de", "fr", "it", "ro", "cs", "lt", "en", "eu"} <= langs
    kinds = {e.kind for c in _POS_CASES for e in c.expected}
    assert {
        Kind.PHONE,
        Kind.NATIONAL_ID,
        Kind.IBAN,
        Kind.BIRTH_DATE,
        Kind.PASSPORT,
        Kind.SECRET,
        Kind.NAME,
        Kind.TAX_ID,
        Kind.IP,
    } <= kinds


def test_d244_corpus_ipv6_values_are_documentation_or_link_local():
    for case in _POS_CASES:
        for ent in case.expected:
            if ent.kind is Kind.IP:
                assert ent.value.startswith(("2001:db8:", "2001:0db8:", "fe80::")), ent.value


# --- 2. Positive recall-lift cases (71 cases across 9 types and 13 languages) -


@pytest.mark.parametrize("case", [_case_param(c, expect_fail=True) for c in _POS_CASES])
def test_d244_positive_recall_case(case: pii_bench.BenchCase):
    result = pii_bench.evaluate_case(case, strict=False)
    assert result.fn == 0, f"missed {case.expected} in {case.text!r}; got {result.misses}"
    assert result.fp == 0, f"unexpected FP in {case.text!r}: {result.misses}"
    assert result.masked_leaks == 0, f"unmasked leak in {case.text!r}"


# --- 3. Hard negative controls (24 precision-guard cases) ---------------------


@pytest.mark.parametrize(
    "case",
    [_case_param(c, expect_fail=(c.id in _BASELINE_FP_IDS)) for c in _NEG_CASES],
)
def test_d244_negative_precision_guard(case: pii_bench.BenchCase):
    findings = detect(case.text, strict=False)
    assert findings == [], f"false positive on {case.id}: {findings}"


# --- 4. Benchmark summary gates (built-in + D244 corpora) ---------------------


@pytest.mark.xfail(strict=True, reason=DIFF_REASON)
def test_builtin_corpus_reaches_full_precision_and_recall():
    report = pii_bench.evaluate_corpus(pii_bench.load_corpus(), strict=False)
    assert report.overall.fn == 0
    assert report.overall.fp == 0
    assert report.overall.masked_leaks == 0
    assert report.overall.precision == 1.0
    assert report.overall.recall == 1.0


@pytest.mark.xfail(strict=True, reason=DIFF_REASON)
def test_d244_corpus_reaches_full_precision_and_recall():
    report = pii_bench.evaluate_corpus(_CASES, strict=False)
    assert report.overall.fn == 0
    assert report.overall.fp == 0
    assert report.overall.masked_leaks == 0
    assert report.overall.precision == 1.0
    assert report.overall.recall == 1.0


# --- 5. Masker round-trip and placeholder hiding ------------------------------


_ROUNDTRIP_SAMPLES = [
    ("pt-phone", "O meu telemóvel é 912 345 678.", "912 345 678", "[PHONE_1]"),
    ("es-nie-homoglyph", "NIE \u04251234567L confirmado.", "\u04251234567L", "[NATIONAL_ID_1]"),
    ("es-birth", "Fecha de nacimiento: 14/05/1990", "14/05/1990", "[BIRTH_DATE_1]"),
    ("pl-passport", "Paszport: EC1234567", "EC1234567", "[PASSPORT_1]"),
    ("de-secret", "Passwort: winter-sonne", "winter-sonne", "[SECRET_1]"),
    ("pt-nif", "Fatura NIF: 200000012.", "200000012", "[TAX_ID_1]"),
    ("es-cif", "Proveedor CIF: B12345674.", "B12345674", "[TAX_ID_1]"),
    ("uk-unzr", "УНЗР: 19900512-00123.", "19900512-00123", "[NATIONAL_ID_1]"),
    ("en-ipv6", "Host 2001:db8:85a3::8a2e:370:7334 up.", "2001:db8:85a3::8a2e:370:7334", "[IP_1]"),
]


@pytest.mark.parametrize(("label", "text", "value", "placeholder"), _ROUNDTRIP_SAMPLES)
def test_masker_roundtrip_preserves_text(label: str, text: str, value: str, placeholder: str):
    masker = Masker()
    masked = masker.mask(text)
    assert masker.unmask(masked) == text, label


@pytest.mark.xfail(strict=True, reason=DIFF_REASON)
@pytest.mark.parametrize(("label", "text", "value", "placeholder"), _ROUNDTRIP_SAMPLES)
def test_masker_hides_new_pii_types(label: str, text: str, value: str, placeholder: str):
    masker = Masker()
    masked = masker.mask(text)
    assert value not in masked, (label, masked)
    assert placeholder in masked, (label, masked)
    assert masker.unmask(masked) == text, label


# --- 6. Direct checksum / validator unit tests (available after diff) ---------


@pytest.mark.xfail(strict=True, reason=DIFF_REASON)
def test_new_validators_accept_valid_and_reject_invalid():
    assert hasattr(det, "pt_nif_ok")
    assert hasattr(det, "es_cif_ok")
    assert hasattr(det, "ipv6_ok")

    assert det.pt_nif_ok("200000012")
    assert det.pt_nif_ok("214 567 893")
    assert det.pt_nif_ok("501234560")
    assert not det.pt_nif_ok("200000013")
    assert not det.pt_nif_ok("000000000")
    assert not det.pt_nif_ok("12345678")

    assert det.es_cif_ok("B12345674")
    assert det.es_cif_ok("A-58818501")
    assert det.es_cif_ok("P2800001F")
    assert det.es_cif_ok("G8000001A")
    assert not det.es_cif_ok("B12345675")
    assert not det.es_cif_ok("P28000016")
    assert not det.es_cif_ok("B1234567D")

    assert det.ipv6_ok("2001:db8::1")
    assert det.ipv6_ok("2001:db8:85a3::8a2e:370:7334")
    assert det.ipv6_ok("fe80::1ff:fe23:4567:890a")
    assert not det.ipv6_ok("12:30:45")
    assert not det.ipv6_ok("::1")
    assert not det.ipv6_ok("2001:db8:::1")


# --- 7. Performance / ReDoS guard on hostile repetitive inputs ----------------


@pytest.mark.parametrize(
    "payload",
    [
        "a:" * 50_000,
        "\u0425" * 50_000,
        "1." * 40_000 + "2",
        "912 345 678 " * 8_000,
        "19900512-00123 " * 6_000,
    ],
)
def test_linear_time_on_hostile_d244_inputs(payload: str):
    started = time.perf_counter()
    detect(payload)
    elapsed = time.perf_counter() - started
    assert elapsed < 3.0, f"detect() took {elapsed:.2f}s on {len(payload)} chars"
