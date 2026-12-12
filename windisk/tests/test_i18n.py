# SPDX-License-Identifier: GPL-3.0-or-later
"""Every text the person reads has a translation in all 14 languages."""

import ast
import re
from importlib import resources
from pathlib import Path

from vilna_windisk import i18n

LANGS = (
    "uk", "es", "pl", "de", "fr", "it", "ro", "cs", "lt",
    "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip
SRC = Path(i18n.__file__).parent
PLACEHOLDER = re.compile(r"\{[a-z_]*\}")


def msgids() -> set[str]:
    out: set[str] = set()
    for path in SRC.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == "_"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                out.add(node.args[0].value)
    return out


def test_every_language_has_every_text_with_the_same_placeholders():
    wanted = msgids()
    assert len(wanted) >= 7
    for lang in LANGS:
        po = resources.files("vilna_windisk.locale") / f"{lang}.po"
        catalog = i18n.parse_po(po.read_text(encoding="utf-8"))
        missing = sorted(wanted - set(catalog))
        assert not missing, f"{lang}: {missing}"
        for msgid in wanted:
            assert sorted(PLACEHOLDER.findall(msgid)) == sorted(
                PLACEHOLDER.findall(catalog[msgid])
            ), (lang, msgid)
