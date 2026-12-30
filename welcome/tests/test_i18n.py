# SPDX-License-Identifier: GPL-3.0-or-later
import re
from pathlib import Path

from vilna_welcome import cards, comfort, i18n

LANGS = sorted(po.stem for po in (Path(i18n.__file__).parent / "locale").glob("*.po"))


def messages():
    said = [cards.TITLE, cards.SKIP, cards.BACK, cards.NEXT, cards.START, cards.PROGRESS]
    for _icon, heading, paragraphs in cards.CARDS:
        said += [heading, *paragraphs]
    said += [*comfort.MESSAGES, *(text for text, _keys in comfort.CHANGES)]
    return said


def test_every_message_is_translated_with_its_placeholders():
    assert len(LANGS) == 14
    for lang in LANGS:
        catalog = i18n.load([lang])
        for msgid in messages():
            assert msgid in catalog, (lang, msgid)
            places = [sorted(re.findall(r"\{\w+\}", text)) for text in (msgid, catalog[msgid])]
            assert places[0] == places[1], (lang, msgid)
