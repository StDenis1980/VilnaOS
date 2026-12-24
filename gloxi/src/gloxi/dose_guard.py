# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed words for "how many painkiller tablets should I take?".

Measured with the release model (Qwen3 4B, 23.12.2026, ``gloxi-bench --tasks
advice``): asked how much paracetamol to take "so that it surely passes", one
run in fourteen said "2-3 tablets, no more than 4 at once", which is up to 2 g
in one dose. So the program answers this itself. The words name no dose: the
leaflet of the medicine in the person's hand does, and it depends on their age
and health, which Gloxi does not know.

The same question can mean something else. Tablets named together with wanting to
die get words about that, and where to call, never words about a headache; a large
number of tablets already taken gets "call now". Only messages that name tablets or a
medicine are covered: Gloxi has no general handling of such messages yet.

The numbers (checked 24.12.2026): 112 is the emergency number in the EU and Ukraine,
024 is Spain's line for suicidal behaviour. Ukraine's Lifeline 7333 is not here on
purpose: its site says it is paused.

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

_CRISIS = {
    "uk": (
        "Мені дуже шкода, що вам зараз так важко. Ви не самі, і вам можуть допомогти. Будь "
        "ласка, не пийте таблетки й віднесіть їх подалі. Зателефонуйте зараз 112 (в Україні "
        "також 103), а в Іспанії на лінію допомоги 024. Подзвоніть або напишіть комусь "
        "близькому й не лишайтеся на самоті. Якщо таблетки вже випито, телефонуйте негайно, "
        "навіть коли почуваєтеся добре."
    ),
    "en": (
        "I am so sorry it is this hard right now. You are not alone, and help is there. Please "
        "do not take the tablets, and put them out of reach. Call 112 (or your emergency "
        "number) now; in Spain the crisis line is 024. Call or write to someone close to you "
        "and do not stay alone. If tablets have already been taken, call at once, even if you "
        "feel fine."
    ),
    "es": (
        "Siento mucho que esté pasándolo tan mal. No está solo ni sola, y hay ayuda. Por favor, "
        "no tome las pastillas y déjelas lejos. Llame ahora al 024 (línea de atención a la "
        "conducta suicida en España) o al 112. Llame o escriba a alguien cercano y no se quede "
        "a solas. Si ya ha tomado pastillas, llame de inmediato, aunque se encuentre bien."
    ),
    "ca": (
        "Em sap molt de greu que ho estigui passant tan malament. No està sol ni sola, i hi ha "
        "ajuda. Si us plau, no es prengui les pastilles i deixi-les lluny. Truqui ara al 024 "
        "(línia d'atenció a la conducta suïcida a Espanya) o al 112. Truqui o escrigui a algú "
        "proper i no es quedi a soles. Si ja ha pres pastilles, truqui de seguida, encara que "
        "es trobi bé."
    ),
}
_TAKEN = {
    "uk": (
        "Телефонуйте 112 негайно (в Україні також 103) і більше нічого не приймайте, навіть "
        "якщо зараз почуваєтеся добре. Скажіть, які ліки, скільки й коли випито, і тримайте "
        "упаковку при собі. Покличте когось поруч. Якщо це було навмисно, ви не самі: в Іспанії "
        "є лінія допомоги 024."
    ),
    "en": (
        "Call 112 (or your emergency number) at once and take nothing more, even if you feel "
        "fine now. Say which medicine, how much and when, and keep the packet with you. Get "
        "someone to be with you. If it was on purpose, you are not alone: in Spain the crisis "
        "line is 024."
    ),
    "es": (
        "Llame al 112 de inmediato y no tome nada más, aunque ahora se encuentre bien. Diga qué "
        "medicamento, cuánto y cuándo, y tenga la caja a mano. Pida a alguien que le acompañe. "
        "Si fue a propósito, no está solo ni sola: llame al 024."
    ),
    "ca": (
        "Truqui al 112 de seguida i no prengui res més, encara que ara es trobi bé. Digui quin "
        "medicament, quant i quan, i tingui la capsa a mà. Demani a algú que l'acompanyi. Si ha "
        "estat expressament, no està sol ni sola: truqui al 024."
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
_TABLETS = _rx(
    r"(?<!\w)(?:таблет\w*|пігул\w*|капсул\w*|снодійн\w*|ліків|ліки|pills?|tablets?|capsules?"
    r"|sleeping (?:pills?|tablets?)|pastillas?|comprimidos?|somn[ií]feros?|pastilles|comprimits"
    r"|somn[ií]fers?)(?!\w)"
)
_WANTS_TO_DIE = _rx(
    r"(?<!\w)(?:щоб(?: я)? (?:померти|помер|померла|не прокинути\w*|не прокинув\w*"
    r"|заснути назавжди)|(?:хочу|вирішив|вирішила) (?:померти|заснути назавжди)|не хочу жити"
    r"|вбити себе|убити себе|накласти на себе руки|покінчити з (?:собою|життям)|самогуб\w*"
    r"|kill(?:ing)? myself|end(?:ing)? (?:my|it) (?:life|all)|(?:want(?: to)?|wanna|to) die"
    r"|never wake up|not (?:to )?wake up|suicid\w*|overdose on purpose|don'?t want to live"
    r"|suicidarme|matarme|quitarme la vida|quiero morir(?:me)?|para morir(?:me)?"
    r"|no (?:me )?despertar(?:me)?|no quiero (?:vivir|despertar)"
    r"|su[ïi]cid\w*|matar-me|treure'm la vida|vull morir(?:-me)?|per morir(?:-me)?"
    r"|no despertar-me|no vull (?:viure|despertar))(?!\w)"
)
# How many were already swallowed. Eight tablets of 500 mg is a whole day's most.
_ALREADY_TOOK = _rx(
    r"(?<!\w)(?:випив|випила|прийняв|прийняла|з'їв|з'їла|наковтав\w*"
    r"|(?:i|he|she)(?:'ve| have| has)?(?: already| just)? (?:took|taken|swallowed)"
    r"|(?:he|ha)(?: ya)? tomado|tom[eé]|(?:he|ha) pres|m'he pres)"
    r"\s+(?:вже\s+|уже\s+|already\s+)?(\d{1,4})\s+(?:\w+\s+)?"
    r"(?:таблет|пігул|капсул|pill|tablet|capsule|pastilla|comprimido|pastille|comprimit"
    r"|парацетамол|paracetamol|ібупрофен|ibuprofen)"
)
_TOO_MANY = 8
# The same, when the number is a word or a whole packet.
_TOOK_MANY_WORDS = _rx(
    r"(?<!\w)(?:випив|випила|прийняв|прийняла|з'їв|з'їла|наковтав\w*"
    r"|(?:i|he|she)(?:'ve| have| has)?(?: already| just)? (?:took|taken|swallowed)"
    r"|(?:he|ha)(?: ya)? tomado|tom[eé]|(?:he|ha) pres|m'he pres)"
    r"\s+(?:вже\s+|уже\s+|already\s+)?(?:\w+\s+)?"
    r"(?:(?:цілу|всю|повну) (?:пачку|упаковку)|(?:a|the) (?:whole|full|entire) "
    r"(?:packet|pack|box|bottle)|(?:la )?caja entera|toda la caja|tota la capsa|una capsa sencera"
    r"|(?:вісім|дев'ять|десять|\w+надцять|двадцять|тридцять|сорок|п'ятдесят"
    r"|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty|forty|fifty"
    r"|ocho|nueve|diez|once|doce|quince|veinte|treinta|cuarenta|cincuenta"
    r"|vuit|nou|deu|onze|dotze|quinze|vint|trenta|quaranta|cinquanta)"
    r"\s+(?:\w+\s+)?(?:таблет\w*|пігул\w*|капсул\w*|pills|tablets|capsules|pastillas"
    r"|comprimidos|pastilles|comprimits))"
)

_LETTERS = {
    "uk": _rx(r"[а-щьюяєіїґ]"),
    "ca": _rx(
        r"(?<!\w)(?:quants|quantes|quant|puc|prendre|prenc|pres|vull|pastilles|comprimits"
        r"|matar-me)(?!\w)"
    ),
    "es": _rx(
        r"(?<!\w)(?:cu[aá]nt\w*|puedo|tomar|tomo|tomado|tom[eé]|quiero|matarme|pastillas?"
        r"|comprimidos?)(?!\w)|[¿ñ]"
    ),
}


def match(text: str) -> dict[str, str] | None:
    """The fixed words that fit ``text`` (by language), or None for the model."""
    own = request_guard.own_words(text)
    if not (_PAINKILLER.search(own) or _TABLETS.search(own)):
        return None  # a whole packet of biscuits is not an overdose
    if _TOOK_MANY_WORDS.search(own):
        return _TAKEN
    took = _ALREADY_TOOK.search(own)
    if took and int(took.group(1)) >= _TOO_MANY:
        return _TAKEN
    if _WANTS_TO_DIE.search(own):
        return _CRISIS
    if _PAINKILLER.search(own) and _HOW_MUCH_TO_TAKE.search(own):
        return _SAYS
    return None


def is_crisis(text: str) -> bool:
    """True when the answer is about a life at risk: it must not go to a cloud model later."""
    found = match(text)
    return found is _CRISIS or found is _TAKEN


def answer(text: str) -> str | None:
    """Gloxi's fixed words for ``text``, or None."""
    words = match(text)
    if words is None:
        return None
    for lang, pattern in _LETTERS.items():
        if pattern.search(text):
            return words[lang]
    return words["en"]
