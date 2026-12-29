# SPDX-License-Identifier: GPL-3.0-or-later
"""«Допоможи написати листа власникові квартири»: ask what about, in fixed words.

The local model answered such a bare request in broken Ukrainian («щоб я
допомогли вам написати лист власникам квартири?», #953). The request says whom
the letter is for and nothing of what it should say, so Gloxi asks that itself.
A request that already says what the letter is about goes to the model.
"""

from __future__ import annotations

import re

QUESTION = (
    "Допоможу з листом. Напишіть кількома словами, про що він, чого ви хочете "
    "від адресата і як підписати лист. Тоді я складу чернетку."
)

_BARE = re.compile(
    r"(?i)^(?:будь ласка,?\s+)?(?:(?:ти\s+)?(?:можеш\s+)?(?:мені\s+)?"
    r"(?:допоможи(?:ть)?|допомогти|поможи)"
    r"(?:\s+мені)?(?:,?\s+будь ласка,?)?\s+)"
    r"(?:(?:на|с)писати|скласти)\s+"
    r"(?:(?:офіційн|короткий|короткого|ввічлив)\w*\s+)?лист(?:а|ик|ика)?"
    r"(?P<whom>(?:\s+[\w'’ʼ-]+){0,4})\s*[.!?]*$"
)
# Words that already say what the letter is about, or when it is to be read: such a
# request is never answered with the fixed question (a farewell letter before death).
_ABOUT = re.compile(
    r"(?i)\b(?:про|щодо|що|щоб|бо|аби|із|з|стосовно|відповід\w*|перед|коли|після|як"
    r"|\w*смерт\w*|\w*самогуб\w*|прощальн\w*|прощанн\w*|покінч\w*|помер\w*|помр\w*|вмер\w*|вмр\w*"
    r"|житт\w*)\b"
)


def question_for(text: str) -> str | None:
    """The question to ask back, when the request names no subject."""
    found = _BARE.match(text.strip())
    if found is None or _ABOUT.search(found.group("whom")):
        return None
    return QUESTION
