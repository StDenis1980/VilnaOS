# SPDX-License-Identifier: GPL-3.0-or-later
"""Every text the person reads has a translation in all 14 languages."""

import ast
import re
from importlib import resources
from pathlib import Path

from vilna_deb import i18n

LANGS = (
    "uk",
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
)
SRC = Path(i18n.__file__).parent
PLACEHOLDER = re.compile(r"\{[a-z_]*\}")


def msgids() -> set[str]:
    """Literal arguments of _() and N_(), the facts.tr() steps, and module-level texts
    that are shown through _()."""
    out: set[str] = set()
    for path in SRC.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name | ast.Attribute)
                and getattr(node.func, "id", getattr(node.func, "attr", ""))
                in ("_", "N_", "tr", "OpError")
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                out.add(node.args[0].value)
    from vilna_deb import window

    out.add(window.NOT_REAL)
    return out


def test_every_language_has_every_text_with_the_same_placeholders():
    wanted = msgids()
    assert len(wanted) > 40
    for lang in LANGS:
        po = resources.files("vilna_deb.locale") / f"{lang}.po"
        catalog = i18n.parse_po(po.read_text(encoding="utf-8"))
        missing = sorted(wanted - set(catalog))
        assert not missing, f"{lang}: {missing}"
        for msgid in wanted:
            assert sorted(PLACEHOLDER.findall(msgid)) == sorted(
                PLACEHOLDER.findall(catalog[msgid])
            ), (lang, msgid)
