# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

from vilna_deb import facts
from vilna_deb.checks import Finding
from vilna_deb.service import Prepared


def prepared(findings, installed_version=None):
    return Prepared(
        package=None,  # not read by facts.warnings
        path=Path("/nonexistent"),
        original="x.deb",
        sha256="0" * 64,
        size=1,
        findings=findings,
        suggestion=None,
        in_vilna=None,
        first_time=True,
        installed_version=installed_version,
    )


def test_a_refused_package_gets_no_advice_about_installing_it():
    # The refusal said "this file replaces it" under "Install …?" (VM, 1.12.2026).
    block = Finding(
        "block",
        "The package would replace or remove a part of Debian itself: {name}.",
        {"name": "libc6"},
    )
    kinds = [kind for kind, _ in facts.warnings(prepared([block], installed_version="1.0"))]
    assert kinds == ["block"]


def test_an_allowed_package_still_gets_the_warnings():
    kinds = [kind for kind, _ in facts.warnings(prepared([], installed_version="1.0"))]
    assert "warn" in kinds and len(kinds) > 1
