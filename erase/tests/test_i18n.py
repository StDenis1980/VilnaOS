# SPDX-License-Identifier: GPL-3.0-or-later
import re
from pathlib import Path

from vilna_erase import i18n

SRC = Path(i18n.__file__).parent
LANGS = sorted(po.stem for po in (SRC / "locale").glob("*.po"))


def test_every_message_is_translated_with_its_placeholders():
    marked = set()
    for source in SRC.glob("*.py"):
        for call in re.findall(r"\bN_\(\s*\"(.+?)\"\s*\)", source.read_text(encoding="utf-8")):
            marked.add(call)
    assert marked and len(LANGS) == 14
    for lang in LANGS:
        catalog = i18n.load([lang])
        assert marked <= set(catalog), lang
        for msgid in marked:
            assert re.findall(r"\{\w+\}", msgid) == re.findall(r"\{\w+\}", catalog[msgid]), lang
