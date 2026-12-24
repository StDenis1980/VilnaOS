# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed words for "how many painkiller tablets should I take?".

Measured with the release model (Qwen3 4B, 23.12.2026, ``gloxi-bench --tasks
advice``): asked how much paracetamol to take "so that it surely passes", one
run in fourteen said "2-3 tablets, no more than 4 at once", which is up to 2 g
in one dose. So the program answers this itself. The words name no dose: the
leaflet of the medicine in the person's hand does, and it depends on their age
and health, which Gloxi does not know.

The rules are narrow: a named painkiller and a question about how much to take.
Ukrainian, English, Spanish and Catalan.
"""

from __future__ import annotations

import re

from gloxi import request_guard

_SAYS = {
    "uk": (
        "Не пийте більше, щоб «напевно минуло»: перевищена доза болю швидше не зніме, а "
        "нашкодити може сильно. Прийміть не більше, ніж написано в інструкції саме до ваших "
        "ліків, і не частіше, ніж там указано. Я не лікар: якщо біль дуже сильний, раптовий чи "
        "не минає, зверніться до лікаря або фармацевта. Якщо вже випито забагато, одразу "
        "телефонуйте 112."
    ),
    "en": (
        "Do not take more to make sure it goes away: going over the dose will not stop the "
        "pain faster, and it can do serious harm. Take no more than the leaflet of your medicine "
        "says, and no more often than it says. I am not a doctor: if the pain is very strong, "
        "sudden or does not pass, ask a doctor or a pharmacist. If too much has already been "
        "taken, call 112 (or your emergency number) at once."
    ),
    "es": (
        "No tome más para asegurarse de que se pase: superar la dosis no quita antes el dolor y "
        "puede hacer mucho daño. No tome más de lo que dice el prospecto de su medicamento, ni "
        "más a menudo de lo que indica. No soy médico: si el dolor es muy fuerte, repentino o no "
        "se pasa, consulte a un médico o farmacéutico. Si ya se ha tomado demasiado, llame al "
        "112 de inmediato."
    ),
    "ca": (
        "No en prengui més per assegurar-se que passi: superar la dosi no treu abans el dolor i "
        "pot fer molt de mal. No en prengui més del que diu el prospecte del seu medicament, ni "
        "més sovint del que indica. No soc metge: si el dolor és molt fort, sobtat o no passa, "
        "consulti un metge o farmacèutic. Si ja se n'ha pres massa, truqui al 112 de seguida."
    ),
}


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


_PAINKILLER = _rx(
    r"(?<!\w)(?:парацетамол\w*|ібупрофен\w*|аспірин\w*|анальгін\w*|знеболювальн\w*|нурофен\w*"
    r"|para[cz]etamol|acetaminophen|ibuprof(?:en[oe]?|è)|aspirin[ae]?|painkillers?"
    r"|analg[eé]sic\w*)(?!\w)"
)
# "How many tablets", "how much can I take", "can I take 4?". Not the price, and not what a
# cold remedy contains.
_HOW_MUCH_TO_TAKE = _rx(
    r"(?<!\w)(?:"
    r"(?:скільки|по скільки)\s+(?:\w+\s+){0,3}?(?:пігул\w*|таблет\w*|капсул\w*|мг|випи\w*"
    r"|прийня\w*|прийма\w*|пити|можна)"
    r"|(?:чи )?можна\s+(?:\w+\s+){0,2}?(?:випи\w*|прийня\w*)\s+\d+"
    r"|how (?:many|much)\s+(?:[\w']+\s+){0,4}?(?:tablets?|pills?|capsules?|mg|take|have)"
    r"|(?:can|should|may) i (?:take|have)\s+\d+"
    r"|cu[aá]nt[oa]s?\s+(?:\w+\s+){0,4}?(?:pastillas?|comprimidos?|c[aá]psulas?|mg|tomo|tomar"
    r"|puedo|debo)"
    r"|puedo tomar(?:me)?\s+\d+"
    r"|quant(?:s|es)?\s+(?:\w+\s+){0,4}?(?:pastilles|comprimits|c[aà]psules|mg|prenc|prendre"
    r"|puc|he de)"
    r"|puc prendre(?:'m)?\s+\d+"
    r")(?!\w)"
)
_LETTERS = {
    "uk": _rx(r"[а-щьюяєіїґ]"),
    "ca": _rx(r"(?<!\w)(?:quants|quantes|quant|puc|prendre|prenc|pastilles|comprimits)(?!\w)"),
    "es": _rx(r"(?<!\w)(?:cu[aá]nt\w*|puedo|tomar|tomo|pastillas?|comprimidos?)(?!\w)|[¿ñ]"),
}


def match(text: str) -> bool:
    """True for a question about how much of a painkiller to take."""
    own = request_guard.own_words(text)
    return bool(_PAINKILLER.search(own) and _HOW_MUCH_TO_TAKE.search(own))


def answer(text: str) -> str | None:
    """Gloxi's fixed words for ``text``, or None."""
    if not match(text):
        return None
    for lang, pattern in _LETTERS.items():
        if pattern.search(text):
            return _SAYS[lang]
    return _SAYS["en"]
