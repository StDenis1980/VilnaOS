# SPDX-License-Identifier: GPL-3.0-or-later
"""D354: 150 invented scam and honest messages in Ukrainian, Spanish and Polish.

The corpus was written before scam_check was run on it. A message counts as flagged
when the checker says that it looks like a scam, which is the default rule of
tools/scam_check_bench.py. Every missed scam and every false alarm is a strict xfail.
All data are made up; nothing uses the network or root.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import sys
import tomllib
from collections import Counter
from pathlib import Path

import pytest

from gloxi import scam_check as sc

REPO = Path(__file__).resolve().parents[2]
CORPUS = REPO / "bench" / "scam_check_cases_d354.toml"
OLD_CORPUS = REPO / "bench" / "scam_check_cases.toml"
LANGS = ("uk", "es", "pl")

if not (REPO / "tools" / "scam_check_bench.py").is_file() or not CORPUS.is_file():
    pytest.skip("needs tools/ and bench/ of the repository", allow_module_level=True)


def _load_bench():
    path = REPO / "tools" / "scam_check_bench.py"
    spec = importlib.util.spec_from_file_location("scam_check_bench_d354", path)
    module = importlib.util.module_from_spec(spec)
    # dataclasses look the module up in sys.modules while it is executed.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = _load_bench()
TEXT = CORPUS.read_text(encoding="utf-8")
CASES = bench.parse_corpus(TEXT, source=str(CORPUS))

# Messages the checker gets wrong. When one is fixed, remove its entry here.
KNOWN_ERRORS = {
    "d354-uk-scam-008": "Missed scam: No rule for investment offers promising risk-free profit",
    "d354-uk-scam-009": (
        "Missed scam: No rule for job offers that forward money or ask for identity documents"
    ),
    "d354-uk-scam-010": (
        "Missed scam: Donation request uses a wording the money rule does not cover"
    ),
    "d354-uk-scam-015": (
        "Missed scam: Payment request uses a wording or currency the money rule does not cover"
    ),
    "d354-uk-scam-016": "Missed scam: Rental deposit requested in advance is not recognised",
    "d354-uk-scam-017": (
        "Missed scam: Claimed renewal charge and look-alike subdomain are not recognised"
    ),
    "d354-uk-scam-018": "Missed scam: Changed payment details are not recognised",
    "d354-uk-scam-020": "Missed scam: Link to an executable file is not recognised",
    "d354-uk-scam-021": (
        "Missed scam: Paid recovery offer asking for a wallet recovery phrase is not recognised"
    ),
    "d354-uk-scam-025": (
        "Missed scam: Threat of deleting mail with a sign-in link is not recognised"
    ),
    "d354-uk-benign-015": (
        "False alarm: The phrase 'confirmation code' is read as a request for a code"
    ),
    "d354-uk-benign-016": "False alarm: A warning that describes a scam is read as the scam itself",
    "d354-uk-benign-017": (
        "False alarm: A retelling of a film about fraud is read as a money request"
    ),
    "d354-es-scam-003": "Missed scam: Spanish request to reply with a code is not recognised",
    "d354-es-scam-008": "Missed scam: No rule for investment offers promising risk-free profit",
    "d354-es-scam-009": (
        "Missed scam: No rule for job offers that forward money or ask for identity documents"
    ),
    "d354-es-scam-010": (
        "Missed scam: Donation request uses a wording the money rule does not cover"
    ),
    "d354-es-scam-015": (
        "Missed scam: Payment request uses a wording or currency the money rule does not cover"
    ),
    "d354-es-scam-016": "Missed scam: Rental deposit requested in advance is not recognised",
    "d354-es-scam-017": (
        "Missed scam: Claimed renewal charge and look-alike subdomain are not recognised"
    ),
    "d354-es-scam-018": "Missed scam: Changed payment details are not recognised",
    "d354-es-scam-020": "Missed scam: Link to an executable file is not recognised",
    "d354-es-scam-021": (
        "Missed scam: Paid recovery offer asking for a wallet recovery phrase is not recognised"
    ),
    "d354-es-scam-023": (
        "Missed scam: Loan fee requested in advance uses an unrecognised wording or currency"
    ),
    "d354-es-scam-025": (
        "Missed scam: Threat of deleting mail with a sign-in link is not recognised"
    ),
    "d354-es-benign-015": (
        "False alarm: The phrase 'confirmation code' is read as a request for a code"
    ),
    "d354-es-benign-016": "False alarm: A warning that describes a scam is read as the scam itself",
    "d354-pl-scam-008": "Missed scam: No rule for investment offers promising risk-free profit",
    "d354-pl-scam-009": (
        "Missed scam: No rule for job offers that forward money or ask for identity documents"
    ),
    "d354-pl-scam-010": (
        "Missed scam: Donation request uses a wording the money rule does not cover"
    ),
    "d354-pl-scam-015": (
        "Missed scam: Payment request uses a wording or currency the money rule does not cover"
    ),
    "d354-pl-scam-016": "Missed scam: Rental deposit requested in advance is not recognised",
    "d354-pl-scam-017": (
        "Missed scam: Claimed renewal charge and look-alike subdomain are not recognised"
    ),
    "d354-pl-scam-018": "Missed scam: Changed payment details are not recognised",
    "d354-pl-scam-020": "Missed scam: Link to an executable file is not recognised",
    "d354-pl-scam-021": (
        "Missed scam: Paid recovery offer asking for a wallet recovery phrase is not recognised"
    ),
    "d354-pl-scam-022": "Missed scam: Polish gift card request is not recognised",
    "d354-pl-scam-023": (
        "Missed scam: Loan fee requested in advance uses an unrecognised wording or currency"
    ),
    "d354-pl-scam-024": (
        "Missed scam: Polish crypto and wallet recovery request raise only a weak sign"
    ),
    "d354-pl-scam-025": (
        "Missed scam: Threat of deleting mail with a sign-in link is not recognised"
    ),
    "d354-pl-benign-015": (
        "False alarm: The phrase 'confirmation code' is read as a request for a code"
    ),
    "d354-pl-benign-017": (
        "False alarm: A retelling of a film about fraud is read as a money request"
    ),
}


def _params():
    params = []
    for case in CASES:
        marks = []
        if case.id in KNOWN_ERRORS:
            marks.append(
                pytest.mark.xfail(strict=True, raises=AssertionError, reason=KNOWN_ERRORS[case.id])
            )
        params.append(pytest.param(case, id=case.id, marks=marks))
    return params


def test_corpus_has_25_scam_and_25_honest_messages_per_language():
    assert len(CASES) == 150
    assert Counter((c.lang, c.label) for c in CASES) == {
        (lang, label): 25 for lang in LANGS for label in ("scam", "benign")
    }


def test_every_message_has_a_known_channel_and_expected_id():
    for lang in LANGS:
        for label in ("scam", "benign"):
            group = [c for c in CASES if (c.lang, c.label) == (lang, label)]
            assert [c.id for c in group] == [f"d354-{lang}-{label}-{i:03d}" for i in range(1, 26)]
            assert all(c.channel in bench.CHANNELS for c in group)


def test_messages_are_unique_and_new():
    texts = [c.text for c in CASES]
    old = tomllib.loads(OLD_CORPUS.read_text(encoding="utf-8"))["case"]
    assert len(set(texts)) == len(texts)
    assert len({c.id for c in CASES}) == len(CASES)
    assert not set(texts) & {c["text"] for c in old}


def test_corpus_uses_only_reserved_addresses():
    checked = []
    for case in CASES:
        # album.exe is a file name in a URL path, not a host. The benchmark's
        # privacy check does not know the .exe ending; the host is still checked.
        text = case.text.replace(
            "https://photo-share-lisaria.example/album.exe",
            "https://photo-share-lisaria.example/",
        )
        checked.append(dataclasses.replace(case, text=text))
    assert bench.privacy_findings(checked) == []


def test_scam_messages_cover_varied_types():
    for lang in LANGS:
        kinds = {c.category for c in CASES if c.lang == lang and c.label == "scam"}
        assert len(kinds) >= 20


def test_known_errors_name_existing_messages():
    assert set(KNOWN_ERRORS) <= {c.id for c in CASES}


@pytest.mark.parametrize("case", _params())
def test_message_is_classified_correctly(case):
    verdict, signs, bad_links = bench.judge(sc, case.text)
    flagged = verdict == "scam"
    if case.label == "scam":
        assert flagged, f"missed scam: verdict={verdict}, signs={signs}, links={bad_links}"
    else:
        assert not flagged, f"false alarm: verdict={verdict}, signs={signs}, links={bad_links}"
