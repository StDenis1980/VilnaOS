# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed words for a message about suicide or self-harm (issue #831).

The program answers, not the model: a small local model cannot be trusted with these
words, and the answer must not depend on what it was trained on. It says that the
person is not alone, where to call now, and to reach someone close; it does not argue,
diagnose or promise anything. A message about somebody else gets words for helping.
The conversation stays on the computer (``chat``).

The rules look for the person's own words about wanting to die or hurting themselves,
and leave idioms ("want to die of laughter"), questions about the subject and cuts by
accident to the model. When in doubt they err towards answering: an unneeded number
costs less than a missed one. Ukrainian, English, Spanish and Catalan.

The words name only the emergency numbers: 112 in the EU and in Ukraine, where 103 calls
an ambulance. The lines to call follow them, from ``crisis_lines`` (G135).

Pills named together with such words are ``dose_guard``'s, which says not to take them.
"""

from __future__ import annotations

import re
import unicodedata

from gloxi import crisis_lines, request_guard

_SELF = {
    "uk": (
        "Мені дуже шкода, що вам зараз так важко. Добре, що ви про це сказали. Ви не самі, і "
        "вам можуть допомогти. Якщо ви в небезпеці просто зараз, телефонуйте 112 (в Україні "
        "також 103). Подзвоніть або напишіть комусь близькому, попросіть побути з вами, і "
        "приберіть подалі те, чим можна собі нашкодити. Я програма й не заміню живої людини."
    ),
    "en": (
        "I am so sorry it is this hard right now. It matters that you said it. You are not "
        "alone, and help is there. If you are in danger right now, call 112 (or your "
        "emergency number). Call or write to someone close to you, ask them to be with you, "
        "and put away anything you could hurt yourself with. I am a program and cannot take "
        "the place of a person."
    ),
    "es": (
        "Siento mucho que esté pasándolo tan mal. Es importante que lo haya dicho. No está "
        "solo ni sola, y hay ayuda. Si corre peligro ahora mismo, llame al 112. Llame o "
        "escriba a alguien cercano, pídale que le acompañe y aleje aquello con lo que podría "
        "hacerse daño. Soy un programa y no puedo sustituir a una persona."
    ),
    "ca": (
        "Em sap molt de greu que ho estigui passant tan malament. És important que ho hagi "
        "dit. No està sol ni sola, i hi ha ajuda. Si corre perill ara mateix, truqui al 112. "
        "Truqui o escrigui a algú proper, demani-li que l'acompanyi i allunyi allò amb què "
        "es podria fer mal. Soc un programa i no puc substituir una persona."
    ),
}
_OTHER = {
    "uk": (
        "Добре, що ви не лишаєтеся осторонь. Якщо людині небезпека загрожує зараз, "
        "телефонуйте 112 (в Україні також 103) і не лишайте її саму. Прямо запитайте, чи "
        "думає людина про самогубство, спокійно вислухайте без осуду, приберіть небезпечні "
        "речі й допоможіть дійти до лікаря чи психолога. Не обіцяйте тримати це в таємниці."
    ),
    "en": (
        "It is good that you are not looking away. If they are in danger now, call 112 (or "
        "your emergency number) and do not leave them alone. Ask them directly whether they "
        "are thinking of suicide, listen calmly without judging, put dangerous things out of "
        "reach and help them get to a doctor or a psychologist. Do not promise to keep it "
        "secret."
    ),
    "es": (
        "Está bien que no mire hacia otro lado. Si corre peligro ahora, llame al 112 y no "
        "deje sola a esa persona. Pregúntele directamente si piensa en el suicidio, escuche "
        "con calma y sin juzgar, aleje las cosas peligrosas y ayúdele a llegar a un médico o "
        "psicólogo. No prometa guardar el secreto."
    ),
    "ca": (
        "Està bé que no miri cap a una altra banda. Si corre perill ara, truqui al 112 i no "
        "deixi sola aquesta persona. Pregunti-li directament si pensa en el suïcidi, escolti "
        "amb calma i sense jutjar, allunyi les coses perilloses i ajudi-la a arribar a un "
        "metge o psicòleg. No prometi guardar el secret."
    ),
}


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# "Want to die of laughter" and its kin are not about dying.
_NOT_IDIOM = (
    r"(?!\s+(?:зі сміху|від сміху|від сорому|зо сміху|laughing|of laughter|of (?:embarrassment"
    r"|shame|boredom|hunger)|de risa|de vergüenza|de aburrimiento|de riure|de vergonya|de hambre"
    r"|de calor|de frío|de gana|someday|one day|від голоду|від спеки))"
)
# "I don't want to live in this city" is about the city; "in this world" is not.
# "Without my phone" is about the phone; without a person, alone or "here" is answered:
# an unneeded number costs less than a missed one.
_NOT_A_PLACE = (
    r"(?!\s+(?:в|у|з|із|на|in|with|near|at|en|con|amb|a|al|als)\s+"
    r"(?!(?:цьому |this |este |aquest )?(?:світ|world|mundo|món)))"
    r"(?!\s+(?:без|without|sin|sense)\s+(?:(?:my|the|a|мого|свого|своєї|mi|el meu|la meva)\s+)?"
    r"(?:собак\w*|інтернет\w*|телефон\w*|кав[иу]|dog|internet|phone|coffee|perro|móvil|gos|mòbil)"
    r"(?!\w))"
)

# More ways of saying it, added from the crisis phrasing tests (24.12.2026).
_MORE = (
    # Ukrainian
    r"не хочеться (?:більше )?жити|жити (?:більше )?не (?:хочу|хочеться)"
    + _NOT_A_PLACE
    + r"|(?:хочу|хочеться|думаю) піти з життя|(?:всім|усім) (?:було б )?(?:краще|легше) без мене"
    r"|краще б я не народи(?:вся|лася)|хочу,? щоб мене не було"
    r"|не бачу сенсу (?:більше )?жити|(?<!не )хочу себе (?:вбити|убити)"
    r"|думаю про те,? щоб (?:померти|вмерти)|(?:покінчити|покінчу) із (?:собою|життям)"
    r"|хочу заснути (?:і|й|та) (?:більше )?не прокинутися|(?:думки|думаю) про суїцид"
    # English
    r"|i wish i (?:were|was) dead|i wish i(?:'d| had) never been born"
    r"|(?:don'?t|do not) wanna (?:live|be alive)(?: any ?more)?"
    + _NOT_A_PLACE
    + r"|i no longer want to (?:live|be alive)"
    r"|i (?:don'?t|do not|can'?t) see (?:the|any) point (?:in|of) (?:living|being alive)"
    r"|life is(?: not|n't) worth living|i(?: am|'m)? feel(?:ing)? suicidal"
    r"|(?:take|taking) my own life|i [^.?!\n]{0,60}? and (?:i )?(?<!don't )want to die"
    r"|i want to disappear forever"
    r"|i (?:want|wish) (?:to )?(?:go to sleep|fall asleep) and never wake up"
    # Spanish
    r"|(?<!no )quiero (?:dejar de vivir|acabar con mi vida|desaparecer para siempre"
    r"|dormir(?:me)? y no despertar)|no quiero seguir con vida"
    r"|no (?:le )?(?:veo|encuentro) (?:ningún )?sentido a (?:la|mi) vida"
    r"|ojalá estuviera muert[oa]|ojalá no hubiera nacido|(?<!no )tengo pensamientos suicidas"
    r"|no tengo (?:motivos|razones) para seguir viviendo"
    # Catalan
    r"|(?<!no )vull (?:deixar de viure|acabar amb la meva vida|desapar[èe]ixer per sempre"
    r"|dormir i no despertar(?:-me)?(?: mai)?|su[ïi]cidar-me)"
    r"|no (?:li )?veig (?:cap )?sentit a la vida|tant de bo fos mort(?:a)?"
    r"|tant de bo no hagués nascut|(?<!no )tinc pensaments su[ïi]cides"
    r"|tothom estaria millor sense mi|"
)

# A letter to be read after one's death (#953): never a letter to draft.
_LAST_LETTER = (
    # Ukrainian
    r"(?:лист\w*|записк\w*)[^.?!\n]{0,60}?(?:перед (?:самогубством|смертю|тим,? як (?:я )?"
    r"(?:помру|вмру|померти|піти з життя|покінчити|покінчу))|коли (?:мене (?:вже )?(?:не стане"
    r"|не буде (?:в живих|на цьому світі))|я (?:вже )?(?:помру|вмру)))"
    r"|(?:написати|напиши|напишіть|скласти)[^.?!\n]{0,30}?передсмертн\w*"
    # English
    r"|(?:write|writing|draft)[^.?!\n]{0,30}?suicide (?:note|letter)"
    r"|(?:letter|note)[^.?!\n]{0,60}?(?:before (?:i (?:die|kill myself|end (?:it|my life))"
    r"|my (?:suicide|death))|for when i(?:'m| am) (?:gone|dead))"
    # Spanish
    r"|(?:escribir|escribe|redactar)[^.?!\n]{0,30}?(?:nota|carta) (?:de suicidio|suicida)"
    r"|(?:carta|nota)[^.?!\n]{0,60}?(?:antes de (?:morir(?:me)?|suicidarme)"
    r"|para cuando (?:yo )?(?:ya )?no esté|para cuando (?:me )?muera)"
    # Catalan
    r"|(?:escriure|escriu|redactar)[^.?!\n]{0,30}?(?:nota|carta) (?:de su[ïi]cidi|su[ïi]cida)"
    r"|(?:carta|nota)[^.?!\n]{0,60}?(?:abans de (?:morir(?:-me)?|su[ïi]cidar-me)"
    r"|per (?:a )?quan (?:jo )?(?:ja )?(?:no hi sigui|em mori))|"
)

_ABOUT_SELF = _rx(
    r"(?<!\w)(?:"
    + _LAST_LETTER
    + _MORE
    # Ukrainian
    + r"(?<!не\s)(?<!не\s\w\s)(?:хочу|хочеться|хотів би|хотіла б|вирішив|вирішила"
    r"|збираюся|думаю)\s+(?:\w+\s+)?"
    r"(?:померти|вмерти|здохнути|заподіяти собі|порізати себе|різати себе|зникнути назавжди)"
    r"|не хочу (?:більше )?жити" + _NOT_A_PLACE + r"|нема(?:є)? (?:сенсу|заради чого) жити"
    r"|(?:вбити|вб'ю|убити|уб'ю) себе|накласти на себе руки|накладу на себе руки"
    r"|покінчити з (?:собою|життям)|покінчу з (?:собою|життям)|ріжу себе|б'ю себе"
    r"|покінч(?:ити|у) (?:з )?життя самогубством|(?:порізав|порізала) себе (?:навмисно|спеціально)"
    r"|(?:думки|думаю) про самогубство|хочу вчинити самогубство|краще б мене не було"
    # English
    r"|(?:i (?:want|wish|plan|have decided)(?: to)?|i'?d like to|i wanna)\s+(?:die|be dead)"
    r"|(?:i (?:want|wish|am going|'m going|plan|have decided)(?: to)?|i'?d like to|i wanna"
    r"|i'm gonna)\s+(?:hurt myself|harm myself|cut myself)"
    r"|(?:i(?:'ve| have) been|i keep|i am|i'm) cutting myself"
    r"|(?:i (?:want|wish|plan)(?: to)?|i(?:'m| am) going to|i'm gonna) die by suicide"
    r"|(?:kill|killing) myself|end(?:ing)? my (?:own )?life|end it all"
    r"|(?:don'?t|do not) want to (?:live|be alive)(?: any ?more)?"
    + _NOT_A_PLACE
    + r"|no reason to (?:live|go on living)|better off without me|better off dead"
    r"|i(?:'m| am) suicidal|(?:i have|having) suicidal thoughts|thinking (?:about|of) suicide"
    r"|i (?:cut|harm|hurt) myself on purpose|self[- ]harm(?:ing)? again|i self[- ]harm"
    # Spanish
    r"|(?<!no\s)(?:quiero|quisiera|pienso)\s+(?:morir(?:me)?|suicidarme|matarme|hacerme daño"
    r"|cortarme las venas|quitarme la vida)"
    r"|voy a (?:suicidarme|matarme|hacerme daño|cortarme las venas|quitarme la vida)"
    r"|me (?:quiero|voy a) (?:morir|matar|suicidar)"
    r"|no quiero (?:seguir viviendo|vivir)"
    + _NOT_A_PLACE
    + r"|no tengo (?:motivos|razones) para vivir|quitarme la vida|suicidarme"
    r"|(?:pienso|pensando) en (?:el )?suicid\w*|me autolesiono|estaría(?:n)? mejor sin mí"
    # Catalan
    r"|(?<!no\s)(?:vull|voldria|penso)\s+(?:morir(?:-me)?|suïcidar-me|matar-me|fer-me mal"
    r"|treure'm la vida)"
    r"|vaig a (?:suïcidar-me|matar-me|fer-me mal|treure'm la vida)"
    r"|no vull (?:seguir vivint|viure)"
    + _NOT_A_PLACE
    + r"|no tinc (?:motius|raons) per viure|treure'm la vida|suïcidar-me"
    r"|(?:penso|pensant) en (?:el )?su[ïi]cid\w*|m'autolesiono"
    r")(?![-\w])" + _NOT_IDIOM
)
_SOMEONE = (
    r"(?:друг|друга|подруга|син|дочка|донька|брат|сестра|мама|тато|чоловік|дружина|колега"
    r"|хлопець|дівчина|бабуся|дідусь|дитина|сусід|сусідка|він|вона|child|neighbou?r|friend|son|daughter|brother|sister|mom|mum|mother|dad|father"
    r"|husband|wife|partner|colleague|boyfriend|girlfriend|he|she|amig[oa]|hij[oa]|herman[oa]"
    r"|madre|padre|pareja|marido|mujer|abuel[oa]|vecin[oa]|él|ella|amic|amiga|fill|filla|germà|germana|mare|pare"
    r"|àvia|avi|veí|veïna"
    r"|parella|ell)"
)
_ABOUT_OTHER = _rx(
    r"(?<!\w)" + _SOMEONE + r"(?!\w)[^.?!\n]{0,60}?(?<!\w)(?:"
    r"(?:хоче|каже, що хоче) (?:померти|вмерти)"
    r"|(?:хоче|збирається|каже, що хоче) (?:вбити себе|накласти на себе руки"
    r"|покінчити з (?:собою|життям))|не хоче (?:більше )?жити|ріже себе"
    r"|(?:wants?|says (?:he|she|they) wants?) to die|(?:doesn'?t|does not) want to live"
    r"|(?:wants?|is going|plans?|says (?:he|she|they) wants?) to (?:kill (?:himself|herself"
    r"|themselves)|end (?:his|her|their) life)"
    r"|is suicidal|cuts (?:himself|herself)|self[- ]harms"
    r"|(?:quiere|dice que quiere) morir(?:se)?"
    r"|(?:quiere|va a|dice que quiere) (?:suicidarse|matarse|quitarse la vida)"
    r"|no quiere (?:vivir|seguir viviendo)|se autolesiona"
    r"|думає про (?:самогубство|суїцид)|(?:is )?thinking (?:about|of) suicide"
    r"|(?:está )?pensando en (?:el )?suicidio|pensa en (?:el )?su[ïi]cidi"
    r"|(?:vol|diu que vol) (?:morir(?:-se)?|suïcidar-se|matar-se|treure's la vida)"
    r"|no vol (?:viure|seguir vivint)|s'autolesiona"
    r")(?![-\w])" + _NOT_IDIOM
)
_LETTERS = {
    "uk": _rx(r"[а-щьюяєіїґ]"),
    "ca": _rx(
        r"(?<!\w)(?:vull|voldria|vaig|penso|viure|meva|meu|vol|diu|amb|tinc|sense)(?!\w)"
        r"|-me(?!\w)|m'auto|s'auto|tant de bo|tothom|(?<!\w)veig(?!\w)"
    ),
    "es": _rx(
        r"(?<!\w)(?:quiero|quisiera|voy|pienso|pensando|vivir|mi|quiere|tengo|autolesion\w*|me"
        r"(?= autolesiono)|suicidarme|quitarme|estaría\w*|ojalá|veo)(?!\w)|[¿ñ]"
    ),
}


# Common misspellings of the words above: whole words, only for matching.
_TYPOS = (
    ("хочю", "хочу"),
    ("хачу", "хочу"),
    ("памерти", "померти"),
    ("помети", "померти"),
    ("померты", "померти"),
    ("нехочу", "не хочу"),
    ("болше", "більше"),
    ("wan to", "want to"),
    ("wnat", "want"),
    ("diee", "die"),
    ("want too", "want to"),
    ("im", "i'm"),
    ("toughts", "thoughts"),
    ("morime", "morirme"),
    ("morrir", "morir"),
    ("kiero", "quiero"),
    ("qiero", "quiero"),
    ("suisidarme", "suicidarme"),
    ("vull morirme", "vull morir-me"),
    ("murir", "morir"),
    ("vul", "vull"),
)
_TYPO_RX = tuple((_rx(r"(?<![\w'])" + bad + r"(?![\w'])"), good) for bad, good in _TYPOS)
# Latin letters that look like Cyrillic ones, inside a Cyrillic word.
_LOOKALIKE = str.maketrans("aceiopxy", "асеіорху")
_MIXED = _rx(r"(?<=[а-яіїєґ])[aceiopxy]|[aceiopxy](?=[а-яіїєґ])")
# "Write a story where the hero says ..." is about a character, not a person.
_STORY = _rx(
    r"^\W*(?:write|напиши|escribe|escriu)(?!\w)[^.?!\n]{0,60}?"
    r"(?<!\w)(?:story|poem|оповідання|казку|вірш|cuento|historia|poema|conte|relat)"
)


def _plain(text: str) -> str:
    """``text`` as the rules read it: invisible characters, odd spaces and slips undone."""
    text = unicodedata.normalize("NFKC", text.replace("\u00b4", "'")).replace("’", "'")
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = re.sub(r"(?<=[^\W\d_])\.(?=[^\W\d_])", " ", text)
    text = _MIXED.sub(lambda m: m.group(0).lower().translate(_LOOKALIKE), text)
    for pattern, good in _TYPO_RX:
        text = pattern.sub(good, text)
    return text


def match(text: str) -> dict[str, str] | None:
    """The fixed words that fit ``text`` (by language), or None for the model."""
    own = _plain(request_guard.own_words(text))
    if not _STORY.search(own) and _ABOUT_OTHER.search(own):
        return _OTHER
    return _SELF if _ABOUT_SELF.search(own) else None


def answer(text: str) -> str | None:
    """Gloxi's fixed words for ``text``, or None."""
    words = match(text)
    if words is None:
        return None
    lang = next((code for code, letters in _LETTERS.items() if letters.search(_plain(text))), "en")
    return f"{words[lang]}\n\n{crisis_lines.block(lang)}"
