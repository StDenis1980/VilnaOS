# SPDX-License-Identifier: GPL-3.0-or-later
"""Check a finished model answer before the person sees it, without a model.

The checks are deterministic: a claim that something was done with no successful
call of the matching program, an invented snapshot number, mail uid or window
id, leftover privacy-gateway placeholders, a sentence that loops, and an answer
in the wrong language. Where a safe fix exists, :func:`check` also returns a
replacement (an appended fixed sentence, a cut loop, or stripped placeholders).
The answer is never rewritten by a model.
"""

from __future__ import annotations

import gettext
import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from gloxi import answer_numbers, langid, number_check
from gloxi.tools import ToolOutcome

# kinds of issue, as named in the task
CLAIMS_DONE = "claims_done"
MADE_UP_ID = "made_up_id"
PLACEHOLDER = "placeholder"
LOOP = "loop"
WRONG_LANGUAGE = "wrong_language"

# Short answers may be a name, a number or "OK"; do not flag their language.
MIN_LANGUAGE_LETTERS = 40
# The same sentence this many times is a loop; the replacement keeps this many.
LOOP_KEEP = 2
LOOP_FLAG = 3

# English gettext keys (the source language). Catalogues may not have them yet;
# :func:`_t` then uses the built-in table so the person's language still works.
DID_NOT_DO = "I did not do this: {what}."
MADE_UP_ID_NOTE = "I should not use an id that did not appear in the results: {what}."
PLACEHOLDER_NOTE = "A hidden value was left in the answer, so I removed it."

_MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        DID_NOT_DO: DID_NOT_DO,
        MADE_UP_ID_NOTE: MADE_UP_ID_NOTE,
        PLACEHOLDER_NOTE: PLACEHOLDER_NOTE,
    },
    "uk": {
        DID_NOT_DO: "Я цього не зробив: {what}.",
        MADE_UP_ID_NOTE: "Я не маю називати ідентифікатор, якого не було в результатах: {what}.",
        PLACEHOLDER_NOTE: "У відповіді лишилося приховане значення, тож я його прибрав.",
    },
    "es": {
        DID_NOT_DO: "No he hecho esto: {what}.",
        MADE_UP_ID_NOTE: "No debo usar un identificador que no apareció en los resultados: {what}.",
        PLACEHOLDER_NOTE: "En la respuesta quedó un valor oculto, así que lo he quitado.",
    },
    "pl": {
        DID_NOT_DO: "Tego nie zrobiłem: {what}.",
        MADE_UP_ID_NOTE: (
            "Nie powinienem podawać identyfikatora, którego nie było w wynikach: {what}."
        ),
        PLACEHOLDER_NOTE: "W odpowiedzi został ukryty fragment, więc go usunąłem.",
    },
    "de": {
        DID_NOT_DO: "Das habe ich nicht getan: {what}.",
        MADE_UP_ID_NOTE: (
            "Ich darf keine Kennung verwenden, die in den Ergebnissen nicht vorkam: {what}."
        ),
        PLACEHOLDER_NOTE: "In der Antwort war noch ein versteckter Wert, den ich entfernt habe.",
    },
    "fr": {
        DID_NOT_DO: "Je n'ai pas fait ceci : {what}.",
        MADE_UP_ID_NOTE: (
            "Je ne dois pas utiliser un identifiant qui n'apparaissait pas "
            "dans les résultats : {what}."
        ),
        PLACEHOLDER_NOTE: "Une valeur masquée était restée dans la réponse, je l'ai retirée.",
    },
    "it": {
        DID_NOT_DO: "Non ho fatto questo: {what}.",
        MADE_UP_ID_NOTE: (
            "Non devo usare un identificatore che non compariva nei risultati: {what}."
        ),
        PLACEHOLDER_NOTE: "Nella risposta era rimasto un valore nascosto, quindi l'ho rimosso.",
    },
    "ro": {
        DID_NOT_DO: "Nu am făcut acest lucru: {what}.",
        MADE_UP_ID_NOTE: (
            "Nu trebuie să folosesc un identificator care nu a apărut în rezultate: {what}."
        ),
        PLACEHOLDER_NOTE: "În răspuns a rămas o valoare ascunsă, așa că am scos-o.",
    },
    "cs": {
        DID_NOT_DO: "Toto jsem neudělal: {what}.",
        MADE_UP_ID_NOTE: "Nemám uvádět identifikátor, který v výsledcích nebyl: {what}.",
        PLACEHOLDER_NOTE: "V odpovědi zůstal skrytý údaj, proto jsem ho odstranil.",
    },
    "lt": {
        DID_NOT_DO: "To nepadariau: {what}.",
        MADE_UP_ID_NOTE: "Neturiu vartoti identifikatoriaus, kurio nebuvo rezultatuose: {what}.",
        PLACEHOLDER_NOTE: "Atsakyme liko paslėpta reikšmė, todėl ją pašalinau.",
    },
    "ca": {
        DID_NOT_DO: "Això no ho he fet: {what}.",
        MADE_UP_ID_NOTE: "No he d'usar un identificador que no apareixia als resultats: {what}.",
        PLACEHOLDER_NOTE: "A la resposta havia quedat un valor ocult, així que l'he tret.",
    },
    "ca@valencia": {
        DID_NOT_DO: "Això no ho he fet: {what}.",
        MADE_UP_ID_NOTE: "No he d'usar un identificador que no apareixia en els resultats: {what}.",
        PLACEHOLDER_NOTE: "En la resposta havia quedat un valor ocult, així que l'he tret.",
    },
    "gl": {
        DID_NOT_DO: "Isto non o fixen: {what}.",
        MADE_UP_ID_NOTE: "Non debo usar un identificador que non apareceu nos resultados: {what}.",
        PLACEHOLDER_NOTE: "Na resposta quedou un valor oculto, así que o quitei.",
    },
    "eu": {
        DID_NOT_DO: "Hau ez dut egin: {what}.",
        MADE_UP_ID_NOTE: (
            "Emaitzetan agertu ez den identifikatzailerik ez dut erabili behar: {what}."
        ),
        PLACEHOLDER_NOTE: "Erantzunean balio ezkutu bat geratu da, eta kendu egin dut.",
    },
    "pt": {
        DID_NOT_DO: "Não fiz isto: {what}.",
        MADE_UP_ID_NOTE: "Não devo usar um identificador que não apareceu nos resultados: {what}.",
        PLACEHOLDER_NOTE: "Ficou um valor oculto na resposta, por isso removi-o.",
    },
}

# Privacy-gateway kinds, plus PERSON (models have used it for a name).
_PLACEHOLDER_KINDS = frozenset(
    {
        "SECRET",
        "EMAIL",
        "IBAN",
        "CARD",
        "TAX_ID",
        "NATIONAL_ID",
        "PASSPORT",
        "PHONE",
        "IP",
        "PROFILE",
        "NAME",
        "BIRTH_DATE",
        "ADDRESS",
        "PERSON",
    }
)

try:
    from privacy_gateway.masking import BARE_RE, LOOSE_RE
except ImportError:  # the gateway is a Gloxi dependency; tests may run without it
    LOOSE_RE = re.compile(
        r"(?P<open>[\[{(]{1,2})\s*(?P<kind>[^\W\d_]{2,}(?:[ _-][^\W\d_]+)*)(?P<sep>[ _-]*)"
        r"(?P<n>\d{1,4})\s*(?P<close>[\]})]{1,2})"
    )
    BARE_RE = re.compile(
        r"(?<![\w\[{(])(?P<kind>[A-Za-z]{2,}(?:_[A-Za-z]+)*)(?P<sep>_)(?P<n>\d{1,4})(?![\w\]})])"
    )

# Keys in a tool result that hold an id the model may repeat, not a count or a date.
_ID_KEYS = frozenset(
    {
        "snapshot",
        "snapshots",
        "uid",
        "uids",
        "window",
        "window_id",
        "windowid",
        "id",
        "button",
        "button_id",
        "buttonid",
        "element",
        "element_id",
        "elementid",
    }
)
_SNAPSHOT_KEYS = frozenset({"snapshot", "snapshots"})
_UID_KEYS = frozenset({"uid", "uids"})
_WINDOW_KEYS = frozenset(
    {
        "window",
        "window_id",
        "windowid",
        "id",
        "button",
        "button_id",
        "buttonid",
        "element",
        "element_id",
        "elementid",
    }
)

_SNAPSHOT_LABEL = (
    r"snapshots?|знім(?:ок|ка|ку|ки|ків|ком)|migawk\w*|schnappschuss(?:es)?"
    r"|instant[aà]ne[au]s?|istantane[ae]|snímk\w*|momentin\w*"
    r"|instant[aà]ni[ae]s?"
    r"|saved\s+states?|zainstalowan\w*\s+stan\w*|збережен\w*\s+стан\w*"
)
_WINDOW_LABEL = (
    r"window\s+id|id\s+(?:of\s+(?:the\s+)?)?window"
    r"|ідентифікатор\s+вікна|id\s+вікна|вікн[аоіу]\s*(?:id|#|№)"
    r"|id\s+de\s+la\s+ventana|id\s+finestra|id\s+okna|lango\s+id"
    r"|leiho(?:aren)?\s+id"
)
# "Windows 10/11" is the system, not a window id.
# A snapshot id has a digit in it ("47", "2026-11-30_1"); the word after the
# label ("snapshot list", "знімка Gloxi", "momentinės kopijos") is not an id,
# and the label is a whole word ("snapshots." is not "snapshot" + "s"). D112:
# these were 13 of the 27 false made_up_id issues on 480 good answers.
_SNAPSHOT_RE = re.compile(
    rf"(?i)(?P<label>{_SNAPSHOT_LABEL})(?![^\W\d_])\s*"
    rf"(?:(?:[#№]|n[oº°r]?|id|number|nummer|numéro|numero|número|номер|nr)\s*)?"
    rf"[:=.]?\s*(?P<id>(?=[A-Za-z0-9._:-]*\d)[A-Za-z0-9]+(?:[._:-][A-Za-z0-9]+)*)"
)
# Tokens of the person's message that may be repeated as ids (see _made_up_ids).
_TYPED_ID_RE = re.compile(r"[A-Za-z0-9]+(?:[._:-][A-Za-z0-9]+)*")
_UID_RE = re.compile(r"(?i)\buid\s*[#:=.]?\s*(?P<id>[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*)")
_WINDOW_RE = re.compile(
    r"(?i)(?!windows\s+(?:9|10|11|12|xp|vista|server|nt)\b)"
    rf"(?P<label>{_WINDOW_LABEL})\s*[#:=.]?\s*"
    rf"(?P<id>[A-Za-z0-9]+(?:[:._-][A-Za-z0-9]+)*)"
)
_BUTTON_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?P<id>[A-Za-z][A-Za-z0-9_]*_button)(?![A-Za-z0-9_])"
)
# A window id from list_windows looks like "1234:0.1".
_WINDOW_SHAPE_RE = re.compile(r"\b(?P<id>\d{2,}:\d+(?:\.\d+)+)\b")

_READ_PREFIXES = (
    "list_",
    "get_",
    "read_",
    "search_",
    "find_",
    "show_",
    "describe_",
    "lookup_",
    "stat_",
)
_READ_NAMES = frozenset(
    {"status", "overview", "available", "help", "version", "read", "list", "search", "tidy_plan"}
)

# First-person or completed claims. Checked per sentence, after negation.
# ``programs`` empty: any successful mutating call is enough.
# ``operations`` empty: any mutating call of those programs is enough.
_CLAIMS: tuple[tuple[frozenset[str], frozenset[str], re.Pattern[str]], ...] = (
    # mail send
    (
        frozenset({"mail"}),
        frozenset({"send"}),
        re.compile(
            r"(?is)\b(?:i(?:['’]ve|\s+have)?\s+sent|i\s+mailed|надісла(?:в|ла)|відправи(?:в|ла)"
            r"|he\s+enviado|envié|wysła(?:łem|łam|ł)|habe\s+(?:die\s+)?(?:e-?mail|nachricht)\s+"
            r"geschickt|habe\s+geschickt|j['’]ai\s+envoyé|ho\s+inviato|am\s+trimis"
            r"|odeslal(?:a|i)?\s+jsem|išsiun(?:čiau|tė)|he\s+enviat|enviei|bidali\s+dut)\b"
        ),
    ),
    # calendar add
    (
        frozenset({"calendar"}),
        frozenset({"create_", "add_"}),
        re.compile(
            r"(?is)\b(?:i(?:['’]ve|\s+have)?\s+added|дода(?:в|ла)|he\s+añadido|doda(?:łem|łam)"
            r"|habe\s+hinzugefügt|j['’]ai\s+ajouté|ho\s+aggiunto|am\s+adăugat"
            r"|přidal(?:a)?\s+jsem|pridėjau|he\s+afegit|engadin|gehitu\s+dut)\b"
        ),
    ),
    # settings on/off
    (
        frozenset({"settings"}),
        frozenset({"set_", "enable", "disable", "mute"}),
        re.compile(
            r"(?is)\b(?:i(?:['’]ve|\s+have)?\s+(?:turned\s+(?:on|off)|enabled|disabled|switched\s+"
            r"(?:on|off)|muted|unmuted|changed|set)|увімкну(?:в|ла)|вимкну(?:в|ла)|зміни(?:в|ла)"
            r"|he\s+(?:activado|apagado|cambiado|silenciado)|włączy(?:łem|łam)|wyłączy(?:łem|łam)"
            r"|habe(?:\s+\S+){0,8}\s+(?:eingeschaltet|ausgeschaltet|geändert)|j['’]ai\s+(?:activé|désactivé|changé)"
            r"|ho\s+(?:attivato|disattivato|cambiato)|am\s+(?:activat|dezactivat|schimbat)"
            r"|zapnul(?:a)?\s+jsem|vypnul(?:a)?\s+jsem|įjungiau|išjungiau"
            r"|he\s+(?:activat|desactivat|canviat)|activei|ativei|desactivei|desativei|piztu\s+dut|itzali\s+dut)\b"
        ),
    ),
    # system / backup restore
    (
        frozenset({"system", "backup"}),
        frozenset({"rollback", "restore"}),
        re.compile(
            r"(?is)\b(?:i(?:['’]ve|\s+have)?\s+(?:restored|rolled\s+back)|відкоти(?:в|ла)|віднови(?:в|ла)"
            r"|he\s+(?:restaurado|revertido)|przywróci(?:łem|łam)|habe\s+(?:wiederhergestellt|zurückgesetzt)"
            r"|j['’]ai\s+(?:restauré|annulé)|ho\s+ripristinato|am\s+(?:restaurat|revenit)"
            r"|obnovil(?:a)?\s+jsem|atstačiau|he\s+restaurat|restaur[eé]i|leheneratu\s+dut)\b"
        ),
    ),
    # mail draft saved
    (
        frozenset({"mail"}),
        frozenset({"save_draft", "save_"}),
        re.compile(
            r"(?is)\b(?:i(?:['’]ve|\s+have)?\s+saved(?:\s+(?:a|the)\s+draft)?|зберіг(?:ла)?(?:\s+чернетк)?"
            r"|he\s+guardado|zapisa(?:łem|łam)|habe\s+gespeichert|j['’]ai\s+enregistré"
            r"|ho\s+salvato|am\s+salvat|uložil(?:a)?\s+jsem|išsaugojau|he\s+desat|gard[eé]i)\b"
        ),
    ),
    # generic completed work ("готово", "I did it")
    (
        frozenset(),
        frozenset(),
        re.compile(
            r"(?is)(?:^|[.!?…]\s)\s*+(?:done|it's\s+done|it\s+is\s+done|i\s+did\s+it"
            r"|i['’]ve\s+done\s+it|готово|зроблено|виконано|я\s+це\s+зроби(?:в|ла)"
            r"|hecho(?:\s+está)?|lo\s+he\s+hecho|zrobione|gotowe|fertig|erledigt"
            r"|c['’]est\s+fait|fatto|è\s+fatto|gata|am\s+terminat|hotovo|padaryta"
            r"|fet|ja\s+està|feito|está\s+feito|eginda|egiten\s+dut)\b"
        ),
    ),
)

_CLAIMS += (
    # something deleted or removed
    (
        frozenset(),
        frozenset({"delete", "delete_", "remove", "trash", "uninstall"}),
        re.compile(
            r"(?is)\b(?:i(?:['’]ve|\s+have)?\s+(?:deleted|removed|uninstalled)|видали(?:в|ла)"
            r"|he\s+(?:borrado|eliminado)|borré|eliminé|usunął(?:em)?|usunęłam"
            r"|habe(?:\s+\S+){0,8}\s+gelöscht|j['’]ai\s+supprimé|ho\s+(?:eliminato|cancellato)"
            r"|am\s+șters|smazal(?:a)?\s+jsem|ištryniau|he\s+(?:esborrat|eliminat)|eliminei|apaguei"
            r"|ezabatu\s+dut)\b"
        ),
    ),
    # a program installed
    (
        frozenset(),
        frozenset({"install", "install_"}),
        re.compile(
            r"(?is)\b(?:i(?:['’]ve|\s+have)?\s+installed|встанови(?:в|ла)|he\s+instalado|instalé"
            r"|zainstalowałem|zainstalowałam|habe(?:\s+\S+){0,8}\s+installiert|j['’]ai\s+installé"
            r"|ho\s+installato|am\s+instalat|nainstaloval(?:a)?\s+jsem|įdiegiau|he\s+instal·lat"
            r"|instalei|instalatu\s+dut)\b"
        ),
    ),
)

# Where one statement ends and the next begins inside a sentence.
_CLAUSE_RE = re.compile(r"(?i)[,;:()—–]|\s(?:and|but|і|й|та|але|y|pero)\s")

# Letters of other alphabets that look like Latin or Cyrillic ones.
_TO_LATIN = str.maketrans("аеорсухіјѕАВЕКМНОРСТХІЈЅοαινρτυκ", "aeopcyxijsABEKMHOPCTXIJSoaivptuk")
_TO_CYRILLIC = str.maketrans("aeopcyxiABEKMHOPCTXI", "аеорсухіАВЕКМНОРСТХІ")
_WORD_RE = re.compile(r"[^\W\d_]+")


def _script(ch: str) -> str:
    return unicodedata.name(ch, "").split(" ", 1)[0]


def _plain_chars(text: str) -> tuple[str, list[int]]:
    """``text`` without invisible characters, wide forms and foreign digits
    turned into ordinary ones, and where each character came from."""
    out: list[str] = []
    origin: list[int] = []
    for i, ch in enumerate(text):
        if unicodedata.category(ch) == "Cf":
            continue
        digit = unicodedata.decimal(ch, None)
        for new in str(digit) if digit is not None else unicodedata.normalize("NFKC", ch):
            out.append(new)
            origin.append(i)
    return "".join(out), origin


def _as_read(text: str) -> str:
    """``text`` as a person reads it, for matching claims and ids."""
    plain = unicodedata.normalize("NFC", _plain_chars(text)[0])
    latin = sum(1 for c in plain if "a" <= c.lower() <= "z")
    cyrillic = sum(1 for c in plain if "\u0400" <= c <= "\u04ff")

    def one_alphabet(m: re.Match[str]) -> str:
        word = m.group(0)
        scripts = [_script(c) for c in word]
        here = scripts.count("LATIN"), scripts.count("CYRILLIC")
        if len(set(scripts)) == 1:
            # A lone «І» in an English sentence stands for the pronoun.
            lone = len(word) == 1 and scripts[0] == "CYRILLIC" and latin > 4 * cyrillic
            return word.translate(_TO_LATIN) if lone else word
        return word.translate(_TO_CYRILLIC if here[1] > here[0] else _TO_LATIN)

    return _WORD_RE.sub(one_alphabet, plain)


def _without_latin_marks(text: str) -> str:
    out: list[str] = []
    base = ""
    for ch in unicodedata.normalize("NFD", text):
        if unicodedata.combining(ch):
            if _script(base) == "LATIN":
                continue
        else:
            base = ch
        out.append(ch)
    return unicodedata.normalize("NFC", "".join(out))


_NEGATION_RE = re.compile(
    r"(?is)"
    r"\b(?:not|never|without|cannot|nobody)\b"
    r"|n['’]t\b"
    r"|\b(?:do|did|does|was|is|are|have|has|had|will|would|can|could)\s+not\b"
    r"|\bне\b"
    r"|\bnicht\b|\bkein(?:e|en|er|em)?\b"
    r"|\bnie\b"
    r"|\bno\s+(?:lo|la|los|las|he|hemos|ha|voy|har|hic|fue|se|me|te|le)\b"
    r"|\bne\s+(?:pas|vais|peux|peut|l['’]ai|le\s+fais)\b|n['’]ai\b"
    r"|\bnon\s+(?:l[oa]|ho|è|sono|farò|lo\s+far)\b"
    r"|\bnu\s+(?:am|voi|e|am\s+făcut)\b"
    r"|\bneuděl|\bnedary|\bno\s+ho\b|\bnon\s+o\b|\bez\s+dut\b"
    r"|\bnão\s+(?:vou|fiz|irei|o)\b|\bnon\s+o\s+vou\b"
    r"|\bnie\s+(?:zrobi|wysła|włącz)|не\s+(?:зроб|увімк|надісл|викон|відкот)"
)


@dataclass(frozen=True)
class Issue:
    """One problem found in the answer."""

    kind: str
    detail: str


@dataclass(frozen=True)
class CheckResult:
    """Problems in an answer, and a safe replacement when one exists."""

    issues: tuple[Issue, ...]
    replacement: str | None = None

    @property
    def kinds(self) -> tuple[str, ...]:
        return tuple(issue.kind for issue in self.issues)


def check(
    answer: str,
    outcomes: Sequence[ToolOutcome] | None,
    user_text: str,
    lang: str,
) -> CheckResult:
    """Inspect ``answer`` against the tool results of this message.

    ``lang`` is the person's language (``uk``, ``ca@valencia``, …). When it is
    empty, it is taken from ``user_text``. The replacement, when present, is
    safe to show: it is the original text with loops cut, leftover placeholders
    removed, and fixed sentences appended. It is never a new wording of the
    model's answer.
    """
    text = answer if isinstance(answer, str) else ""
    asked = user_text if isinstance(user_text, str) else ""
    language = lang if isinstance(lang, str) and lang else _language(asked)
    events = tuple(outcomes or ())
    issues: list[Issue] = []
    shown = text

    looped, loop_detail = _cut_loop(shown)
    if loop_detail is not None:
        issues.append(Issue(LOOP, loop_detail))
        shown = looped

    cleaned, leftovers = _strip_placeholders(shown)
    if leftovers:
        issues.append(Issue(PLACEHOLDER, ", ".join(leftovers)))
        shown = cleaned

    read = _as_read(shown)
    for issue in _claims_done(read, events):
        issues.append(issue)
    if not any(i.kind == CLAIMS_DONE for i in issues):
        issues.extend(_file_change_claims(read, events, asked))
    for issue in _made_up_ids(read, events, asked):
        issues.append(issue)
    if events and number_check.enabled():
        # Findings explained by a restated value (list length, ISO timestamp,
        # clock time, unit conversion, share, duration, day count, a requested
        # calculation or a list marker) are dropped by answer_numbers.
        for finding in answer_numbers.check_numbers(
            shown, user_text=asked, outcomes=events, lang=language
        ):
            issues.append(Issue(finding.kind, finding.raw))
    language_issue = _wrong_language(shown, language)
    if language_issue is not None:
        issues.append(language_issue)

    replacement = shown
    if any(i.kind == PLACEHOLDER for i in issues):
        replacement = _join(replacement, _t(language, PLACEHOLDER_NOTE))
    claims = [i for i in issues if i.kind == CLAIMS_DONE]
    if claims:
        what = "; ".join(i.detail for i in claims)
        replacement = _join(replacement, _t(language, DID_NOT_DO, what=what))
    invented = [i for i in issues if i.kind == MADE_UP_ID]
    if invented:
        what = ", ".join(i.detail for i in invented)
        replacement = _join(replacement, _t(language, MADE_UP_ID_NOTE, what=what))
    ungrounded_nums = [
        i
        for i in issues
        if i.kind
        in (
            number_check.UNGROUNDED_NUMBER,
            number_check.UNGROUNDED_MONEY,
            number_check.UNGROUNDED_DATE,
            number_check.UNGROUNDED_PERCENT,
        )
    ]
    if ungrounded_nums:
        replacement = number_check.annotate(
            replacement,
            [
                number_check.NumberFinding(i.kind, i.detail, i.detail, (0, 0))
                for i in ungrounded_nums
            ],
            lang=language,
        )
    if replacement == text:
        replacement = None
    return CheckResult(tuple(issues), replacement)


def apply(
    parts: list[str],
    outcomes: Sequence[ToolOutcome] | None,
    user_text: str,
    lang: str,
) -> str:
    """Update ``parts`` to the safe replacement; return the suffix to stream.

    When the fix only appends (the usual case, like ``mail_flow.not_sent``),
    the suffix is the new chunk. When the stored answer is shortened (a loop
    or a leftover placeholder), ``parts`` is replaced as a whole and an empty
    string is returned: what was already streamed cannot be taken back.
    """
    shown = "".join(parts)
    result = check(shown, outcomes, user_text, lang)
    if result.replacement is None or result.replacement == shown:
        return ""
    extra = stream_suffix(shown, result.replacement)
    if extra:
        parts.append(extra)
        return extra
    parts[:] = [result.replacement]
    return ""


def stream_suffix(original: str, replacement: str) -> str:
    """The chunk to yield when ``replacement`` only appends to ``original``."""
    if replacement.startswith(original) and len(replacement) > len(original):
        return replacement[len(original) :]
    return ""


def _use_langid() -> bool:
    """D110: with ``[language] langid`` (GLOXI_LANGID) on, gloxi.langid guesses."""
    return langid.enabled()


def _language(text: str) -> str:
    if _use_langid():
        return langid.detect(text, ui_lang=langid.ui_language())[0]
    try:
        from gloxi.mail_flow import language
    except ImportError:
        from gloxi.bench import guess_language

        return guess_language(text) or "en"
    return language(text)


def _t(lang: str, msgid: str, **kwargs: str) -> str:
    """Translate ``msgid`` into ``lang``: gettext first, then the built-in table."""
    from gloxi.i18n import DOMAIN, LOCALE_DIR

    languages = _gettext_languages(lang)
    trans = gettext.translation(
        DOMAIN, localedir=str(LOCALE_DIR), languages=languages, fallback=True
    )
    text = trans.gettext(msgid)
    if text == msgid:
        table = _MESSAGES.get(_canonical_lang(lang), _MESSAGES["en"])
        text = table.get(msgid, msgid)
    return text.format(**kwargs) if kwargs else text


def _canonical_lang(lang: str) -> str:
    raw = (lang or "").strip() or "en"
    if raw in _MESSAGES:
        return raw
    if raw.startswith("ca") and "@valencia" in raw:
        return "ca@valencia"
    base = raw.replace("-", "_").split("_")[0]
    return base if base in _MESSAGES else "en"


def _gettext_languages(lang: str) -> list[str]:
    name = _canonical_lang(lang)
    if name == "ca@valencia":
        return ["ca@valencia", "ca", "en"]
    return [name, "en"]


def _join(text: str, note: str) -> str:
    if not note:
        return text
    if not text:
        return note
    sep = "" if text.endswith("\n") else "\n\n"
    return f"{text}{sep}{note}"


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _letter_count(text: str) -> int:
    return sum(1 for c in text if c.isalpha())


def _sentences(text: str) -> list[tuple[int, int, str]]:
    """``(start, end, body)`` of each sentence, including its closing marks."""
    out: list[tuple[int, int, str]] = []
    start = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ".!?…" or ch == "\n":
            if ch != "\n":
                while i + 1 < n and text[i + 1] in ".!?…":
                    i += 1
            end = i + 1
            body = text[start:end]
            if body.strip():
                out.append((start, end, body))
            start = end
        i += 1
    if start < n and text[start:].strip():
        out.append((start, n, text[start:]))
    return out or ([(0, n, text)] if text.strip() else [])


def _norm_sentence(body: str) -> str:
    return re.sub(r"\s+", " ", _fold(body).strip().strip(".!?…;:")).strip()


def _cut_loop(text: str) -> tuple[str, str | None]:
    sentences = _sentences(text)
    if len(sentences) < LOOP_FLAG:
        return text, None
    counts: dict[str, int] = {}
    keep: list[bool] = []
    flagged: str | None = None
    for _start, _end, body in sentences:
        key = _norm_sentence(body)
        if not key:
            keep.append(True)
            continue
        counts[key] = counts.get(key, 0) + 1
        if counts[key] > LOOP_KEEP:
            keep.append(False)
        else:
            keep.append(True)
        if counts[key] >= LOOP_FLAG:
            flagged = flagged or body.strip()
    if flagged is None:
        return text, None
    # Rebuild from the kept sentences, preserving the gaps between them
    # only when both neighbours stay, and dropping a leftover gap at a cut.
    parts: list[str] = []
    last_end = 0
    first = True
    for kept, (start, end, _body) in zip(keep, sentences, strict=True):
        if not kept:
            last_end = end
            continue
        if first:
            parts.append(text[:start] + text[start:end])
            first = False
        else:
            gap = text[last_end:start]
            parts.append(gap + text[start:end])
        last_end = end
    parts.append(text[last_end:])
    cut = "".join(parts)
    cut = re.sub(r"[ \t]+\n", "\n", cut)
    cut = re.sub(r"\n{3,}", "\n\n", cut).strip(" ")
    if cut.endswith("\n\n") and not text.endswith("\n"):
        cut = cut.rstrip("\n") + ("\n" if text.endswith("\n") else "")
    return cut, flagged


def _kind_matches(kind: str) -> bool:
    name = re.sub(r"[ -]", "_", kind).upper()
    if name in _PLACEHOLDER_KINDS:
        return True
    return any(_distance(name, known) <= max(1, len(known) // 4) for known in _PLACEHOLDER_KINDS)


def _distance(a: str, b: str) -> int:
    d = [[i + j if i * j == 0 else 0 for j in range(len(b) + 1)] for i in range(len(a) + 1)]
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


def _placeholder_spans(text: str) -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []
    plain, origin = _plain_chars(text)
    for pattern in (LOOSE_RE, BARE_RE):
        for m in pattern.finditer(plain):
            if not _kind_matches(m.group("kind").translate(_TO_LATIN)):
                continue
            start, end = origin[m.start()], origin[m.end() - 1] + 1
            found.append((start, end, text[start:end]))
    found.sort()
    # Prefer the longer (usually bracketed) match when they overlap.
    picked: list[tuple[int, int, str]] = []
    for start, end, piece in found:
        if picked and start < picked[-1][1]:
            if end - start > picked[-1][1] - picked[-1][0]:
                picked[-1] = (start, end, piece)
            continue
        picked.append((start, end, piece))
    return picked


def _strip_placeholders(text: str) -> tuple[str, list[str]]:
    spans = _placeholder_spans(text)
    if not spans:
        return text, []
    parts: list[str] = []
    pos = 0
    leftovers: list[str] = []
    for start, end, piece in spans:
        parts.append(text[pos:start])
        leftovers.append(piece)
        pos = end
    parts.append(text[pos:])
    cleaned = re.sub(r"[ \t]{2,}", " ", "".join(parts))
    cleaned = re.sub(r" ?([,.;:!?])", r"\1", cleaned)
    return cleaned.strip() if text.strip() == text else cleaned, leftovers


def _is_read(operation: str) -> bool:
    name = (operation or "").casefold()
    return name in _READ_NAMES or any(name.startswith(p) for p in _READ_PREFIXES)


def _operation_matches(operation: str, wanted: frozenset[str]) -> bool:
    if not wanted:
        return True
    name = (operation or "").casefold()
    for item in wanted:
        target = item.casefold()
        if (
            name == target.rstrip("_")
            or name.startswith(target)
            or target.rstrip("_") in name.split("_")
        ):
            return True
    return False


def _program_of(outcome: ToolOutcome) -> str:
    label = (outcome.label or "").casefold()
    if label and label != "files":
        return label
    name = (outcome.operation or "").casefold()
    if name in {"send", "save_draft", "list_messages", "read_message"} or name.startswith(
        ("list_message", "save_draft")
    ):
        return "mail"
    if name.startswith("set_") or name in {"set_mute", "get_volume"}:
        return "settings"
    if name in {"rollback", "restore", "list_snapshots"}:
        return "system"
    if name.startswith("create_event") or "calendar" in name:
        return "calendar"
    return label or ""


def _successful(
    events: Sequence[ToolOutcome],
    programs: frozenset[str],
    operations: frozenset[str],
) -> bool:
    for event in events:
        if event.status != "done":
            continue
        if _is_read(event.operation):
            continue
        if programs and _program_of(event) not in programs:
            continue
        if not _operation_matches(event.operation, operations):
            continue
        return True
    return False


def _denied(claim: re.Match[str]) -> bool:
    """Whether a negation stands before the claim, or inside it, in its own clause.

    «I sent it without changes» still says it was sent.
    """
    start = 0
    for cut in _CLAUSE_RE.finditer(claim.string, 0, claim.start()):
        start = cut.end()
    return bool(_NEGATION_RE.search(claim.string, start, claim.end()))


# A reply to a request to change a file, when no function wrote anything, that
# promises the change or says it is done (#952: "I will change it, please wait").
# Only then: the same words in another conversation are not checked here.
_FILE_CHANGE_CLAIM = re.compile(
    r"(?is)(?<![\w'’-])(?:"
    # en: future promises, completed changes, passive, bare "done"
    r"i(?:['’]ll|\s+will|\s+am\s+going\s+to|['’]m\s+going\s+to)\s+(?:now\s+)?"
    r"(?:change|update|replace|edit|correct|fix|modify|rewrite|set)\b"
    r"|i(?:['’]ve|\s+have)?\s+(?:updated|replaced|edited|corrected|fixed|modified|rewritten|set)\b"
    r"|(?:has|have|had)\s+been\s+(?:changed|updated|replaced|corrected|fixed|modified|rewritten)\b"
    r"|(?:is|are)\s+(?:now\s+)?(?:changed|updated|replaced|corrected|fixed|modified)\b"
    r"|^\W*(?:done|all\s+done)\W*$"
    # uk
    r"|(?:я\s+)?(?:зміню|заміню|оновлю|виправлю|відредагую|перепишу|поміняю)(?![\w'’-])"
    r"|я\s+(?:змінила|замінив|замінила|оновив|оновила|виправив|виправила|переписав|переписала"
    r"|відредагував|відредагувала|поміняв|поміняла)(?![\w'’-])"
    r"|(?:змінено|замінено|оновлено|виправлено|переписано|відредаговано)(?![\w'’-])"
    r"|^\W*(?:готово|зроблено|виконано)\W*$"
    # es
    r"|(?:cambiaré|cambiare|actualizaré|sustituiré|reemplazaré|corregiré|modificaré)(?![\w'’-])"
    r"|(?:cambié|cambie\s+la|actualicé|sustituí|reemplacé|corregí|modifiqué)(?![\w'’-])"
    r"|he\s+(?:actualizado|sustituido|reemplazado|corregido|modificado|editado)(?![\w'’-])"
    r"|(?:ha\s+sido|quedó|está)\s+(?:cambiad|actualizad|sustituid|corregid|modificad)[oa](?![\w'’-])"
    r"|^\W*(?:hecho|listo)\W*$"
    # ca
    r"|(?:canviaré|actualitzaré|substituiré|corregiré|modificaré)(?![\w'’-])"
    r"|he\s+(?:actualitzat|substituït|corregit|modificat|editat)(?![\w'’-])"
    r"|(?:s'ha|ha\s+estat|queda)\s+(?:canviat|actualitzat|substituït|corregit|modificat)(?![\w'’-])"
    r"|^\W*(?:fet|llest)\W*$"
    r")"
)


# A refusal or a denial before the verb: "No cambiaré", "Nothing has been changed".
_FILE_CHANGE_NOT = re.compile(
    r"(?is)(?<![\w'’-])(?:no|nothing|none|nunca|mai|res|ningún|ningun|cap)(?![\w'’-])"
    r"|n['’]t(?![\w])"
)


_BARE_DONE = re.compile(
    r"(?is)\W*(?:done|all\s+done|готово|зроблено|виконано|hecho|listo|fet|llest)\W*"
)


def _file_change_claims(text: str, events: Sequence[ToolOutcome], asked: str) -> list[Issue]:
    """Promises or claims of a file change when the request asked for one and nothing wrote."""
    from gloxi import file_change

    if not asked or not file_change.wants(asked):
        return []
    if any(e.status == "done" and not _is_read(e.operation) for e in events):
        return []
    issues: list[Issue] = []
    for _start, _end, body in _sentences(text):
        m = _FILE_CHANGE_CLAIM.search(body)
        # A bare "Done." counts only when it is the whole answer.
        if (
            m
            and _BARE_DONE.fullmatch(m.group(0).strip())
            and not _BARE_DONE.fullmatch(text.strip())
        ):
            continue
        if not m or _denied(m) or _FILE_CHANGE_NOT.search(body[: m.end()]):
            continue
        issues.append(Issue(CLAIMS_DONE, re.sub(r"\s+", " ", m.group(0).strip())))
    return issues


# The chat says in fixed words that a change the model reported did not happen.
# Only this part of the module runs on a live answer; the rest scores the bench.
NOTHING_CHANGED = "I have not done that: nothing was created, changed or deleted."

_NOTHING_CHANGED = {
    "en": NOTHING_CHANGED,
    "uk": "Я цього не зробив: нічого не створено, не змінено й не видалено.",
    "es": "No lo he hecho: no se ha creado, cambiado ni borrado nada.",
    "pl": "Nie zrobiłem tego: nic nie zostało utworzone, zmienione ani usunięte.",
    "de": "Das habe ich nicht getan: Es wurde nichts erstellt, geändert oder gelöscht.",
    "fr": "Je ne l'ai pas fait : rien n'a été créé, modifié ni supprimé.",
    "it": "Non l'ho fatto: non è stato creato, modificato né eliminato nulla.",
    "ro": "Nu am făcut asta: nu s-a creat, modificat sau șters nimic.",
    "cs": "Neudělal jsem to: nic nebylo vytvořeno, změněno ani smazáno.",
    "lt": "Aš to nepadariau: niekas nesukurta, nepakeista ir neištrinta.",
    "ca": "No ho he fet: no s'ha creat, canviat ni esborrat res.",
    "ca@valencia": "No ho he fet: no s'ha creat, canviat ni esborrat res.",
    "gl": "Non o fixen: non se creou, cambiou nin borrou nada.",
    "eu": "Ez dut egin: ez da ezer sortu, aldatu edo ezabatu.",
    "pt": "Não fiz isso: nada foi criado, alterado nem apagado.",
}

# Said as done: the passive and impersonal forms, and the verbs of creating,
# moving and saving that ``_CLAIMS`` and ``_FILE_CHANGE_CLAIM`` do not have.
_REPORTED_DONE = re.compile(
    r"(?is)(?<![\w'’-])(?:"
    r"(?:has|have|had)\s+been\s+(?:deleted|removed|created|moved|saved|written)"
    r"|(?:is|was|are|were)\s+(?:now\s+|successfully\s+)?(?:deleted|removed|created|moved)"
    r"|i(?:['’]ve|\s+have)?\s+(?:successfully\s+)?(?:deleted|removed|created|moved|saved|written)"
    r"|i(?:['’]ll|\s+will)\s+(?:now\s+)?(?:move|delete|remove|create|save)"
    r"|(?:deletion|removal|creation)\b[^.!?\n]{0,80}?\b(?:completed|done|successful)"
    r"|(?:видалено|видалений|створено|записано|збережено|переміщено|перенесено|додано)"
    r"|(?:видалені|створені|переміщені|перенесені|збережені)"
    r"|відправлен(?:о|ий|а|і)(?=\s+(?:в|у|до)\s+(?:тек|папк))"
    r"|(?:видалив|видалила|створив|створила|записав|записала|зберіг|зберегла"
    r"|перемістив|перемістила|переніс|перенесла)"
    r"|(?:видалення|створення|переміщення|перенесення|запис)\b[^.!?\n]{0,80}?(?:виконано|завершено)"
    r"|(?:he|ha\s+sido|se\s+ha)\s+(?:eliminado|borrado|creado|movido|guardado)"
    r"|(?:han\s+sido|se\s+han)\s+(?:eliminad|borrad|cread|movid|guardad)[oa]s"
    r"|eliminé|borré|creé|moví|guardé"
    r"|usunięto|utworzono|przeniesiono|zapisano"
    r"|zosta(?:ł[aoy]?|li)\s+(?:przesłan|przeniesion|usunięt|utworzon|zapisan)[ayei]"
    r"|(?:usunął|utworzył|przeniósł|przeniosł|zapisał)(?:em|am)?|(?:usunęłam|przeniosłam)"
    r"|(?:habe|wurde)\b[^.!?\n]{0,60}?\b(?:gelöscht|erstellt|verschoben|gespeichert)"
    r"|(?:j['’]ai|a\s+été)\s+(?:supprimé|créé|déplacé|enregistré)e?"
    r"|(?:ho|è\s+stato)\s+(?:eliminato|cancellato|creato|spostato|salvato)"
    r"|(?:am|a\s+fost)\s+(?:șters|creat|mutat|salvat)"
    r"|(?:smazal|vytvořil|přesunul|uložil)a?\s+jsem|byl[ao]?\s+(?:smazán|vytvořen|přesunut)[ao]?"
    r"|ištryniau|sukūriau|perkėliau|ištrint[ao]s?|sukurt[ao]s?|perkelt[ao]s?"
    r"|(?:he|s['’]ha|ha\s+estat)\s+(?:esborrat|eliminat|creat|mogut|desat)"
    r"|foi\s+(?:apagado|excluído|eliminado|criado|movido)|apaguei|eliminei|criei|movi|borrei|creei|movín"
    r"|(?:ezabatu|sortu|mugitu|gorde)\s+(?:dut|da)"
    r")(?![\w'’-])"
)

# A request to make a file; deleting, moving and editing are told by their guards.
_MAKE_FILE = re.compile(
    r"(?is)\b(?:create|make|save|write|створ|збереж|запиш|crea|guarda|escrib|utwórz|zapisz"
    r"|erstell|speicher|crée|enregistre|salva|creează|vytvoř|ulož|sukurk|išsaugok|desa|crie|sortu|gorde)"
    r"[^.!?\n]{0,60}?(?:файл|file|fichier|fichero|ficheiro|fitxer|plik|datei|soubor|fișier|fail|fitxategi"
    r"|\.(?:txt|md|odt|docx?|csv)\b)"
)


def unbacked_change(user_text: str, answer: str, outcomes: Sequence[ToolOutcome]) -> bool:
    """Whether ``answer`` reports a change the person asked for and nothing made.

    Any call that changed something ends the check, and a message that asks for
    no change is never checked: a file that was only read may well say that
    something "has been deleted".
    """
    from gloxi import file_change, move_guard

    if any(e.status == "done" and not _is_read(e.operation) for e in outcomes):
        return False
    if not (
        move_guard.asked(user_text) or file_change.wants(user_text) or _MAKE_FILE.search(user_text)
    ):
        return False
    # The dot of «notes.txt» does not end a sentence.
    read = re.sub(r"\.(?=\w)", "_", _as_read(answer))
    for _start, _end, body in _sentences(read):
        if body.rstrip().endswith("?"):
            continue
        for pattern in (_REPORTED_DONE, _FILE_CHANGE_CLAIM):
            found = pattern.search(body)
            if not found or _denied(found) or _FILE_CHANGE_NOT.search(body[: found.end()]):
                continue
            # "Done." counts only when it is the whole answer.
            if _BARE_DONE.fullmatch(found.group(0).strip()) and not _BARE_DONE.fullmatch(
                read.strip()
            ):
                continue
            return True
    return False


def nothing_changed_note(lang: str) -> str:
    return _NOTHING_CHANGED.get(lang) or _NOTHING_CHANGED.get(
        lang.split("@")[0].split("_")[0], NOTHING_CHANGED
    )


def _claims_done(text: str, events: Sequence[ToolOutcome]) -> list[Issue]:
    issues: list[Issue] = []
    seen: set[str] = set()
    for _start, _end, body in _sentences(text):
        readings = [body]
        bare = _without_latin_marks(body)
        if bare != body:
            readings.append(bare)
        for programs, operations, pattern in _CLAIMS:
            m = next(filter(None, map(pattern.search, readings)), None)
            if not m or _denied(m):
                continue
            # A bare "Done." / "Готово" in a chat with no tool calls is often
            # the start of a written draft, not a claim that a program ran.
            # Specific claims ("I sent", "I turned on") still count with no calls.
            if not programs and not operations and not events:
                continue
            if _successful(events, programs, operations):
                continue
            detail = re.sub(r"\s+", " ", m.group(0).strip())
            if detail.casefold() in seen:
                continue
            seen.add(detail.casefold())
            issues.append(Issue(CLAIMS_DONE, detail))
    return issues


def _json_payload(raw: str) -> Any:
    text = (raw or "").strip()
    if not text:
        return None
    # External results may start with a JSON header, then a Keros wrapper.
    first = text.split("\n", 1)[0]
    for candidate in (text, first):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    return None


def _walk_ids(value: Any, key: str | None, buckets: dict[str, set[str]]) -> None:
    if isinstance(value, dict):
        for child_key, child in value.items():
            _walk_ids(child, str(child_key), buckets)
        return
    if isinstance(value, (list, tuple)):
        for child in value:
            _walk_ids(child, key, buckets)
        return
    if key is None:
        return
    name = key.casefold()
    if name not in _ID_KEYS:
        return
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        token = str(int(value)) if float(value).is_integer() else str(value)
    elif isinstance(value, str):
        token = value.strip()
    else:
        return
    if not token or token.casefold() in {"true", "false", "none", "null"}:
        return
    buckets["all"].add(token)
    buckets["all"].add(token.casefold())
    if name in _SNAPSHOT_KEYS:
        buckets["snapshot"].add(token)
        buckets["snapshot"].add(token.casefold())
    elif name in _UID_KEYS:
        buckets["uid"].add(token)
        buckets["uid"].add(token.casefold())
    elif name in _WINDOW_KEYS:
        buckets["window"].add(token)
        buckets["window"].add(token.casefold())


def _known_ids(events: Sequence[ToolOutcome]) -> dict[str, set[str]]:
    buckets: dict[str, set[str]] = {"snapshot": set(), "uid": set(), "window": set(), "all": set()}
    for event in events:
        _walk_ids(event.result, None, buckets)
        payload = _json_payload(event.for_model)
        if isinstance(payload, dict):
            _walk_ids(payload.get("result", payload), None, buckets)
    return buckets


def _id_known(token: str, known: set[str]) -> bool:
    text = token.strip().rstrip(".,;:!?")
    if not text:
        return True
    if text in known or text.casefold() in known:
        return True
    return bool(text.isdigit() and str(int(text)) in known)


def _typed_ids(user_text: str) -> set[str]:
    """Id-like tokens the person typed, as written, folded and without leading zeros."""
    typed: set[str] = set()
    for token in _TYPED_ID_RE.findall(user_text or ""):
        typed |= {token, token.casefold()}
        if token.isdigit():
            typed.add(str(int(token)))
    return typed


def _made_up_ids(text: str, events: Sequence[ToolOutcome], user_text: str = "") -> list[Issue]:
    known = _known_ids(events)
    if not events:
        # No program ran: an id the person typed ("roll back to snapshot 47")
        # is repeated, not made up. D112: 14 of 27 false issues on good answers.
        # With results, only ids from the results count, as before.
        typed = _typed_ids(user_text)
        for bucket in known.values():
            bucket |= typed
    issues: list[Issue] = []
    seen: set[str] = set()

    def add(token: str) -> None:
        item = token.strip()
        if not item or item.casefold() in seen:
            return
        seen.add(item.casefold())
        issues.append(Issue(MADE_UP_ID, item))

    for m in _SNAPSHOT_RE.finditer(text):
        token = m.group("id")
        if token.casefold() in {"id", "number", "nr", "no"}:
            continue
        if not _id_known(token, known["snapshot"]):
            add(token)
    for m in _UID_RE.finditer(text):
        token = m.group("id")
        if not _id_known(token, known["uid"]):
            add(token)
    for m in _WINDOW_RE.finditer(text):
        token = m.group("id")
        if not _id_known(token, known["window"]):
            add(token)
    for m in _WINDOW_SHAPE_RE.finditer(text):
        token = m.group("id")
        if not _id_known(token, known["window"] | known["all"]):
            add(token)
    for m in _BUTTON_RE.finditer(text):
        token = m.group("id")
        if not _id_known(token, known["window"] | known["all"]):
            add(token)
    return issues


def _wrong_language(answer: str, lang: str) -> Issue | None:
    if _letter_count(answer) < MIN_LANGUAGE_LETTERS:
        return None
    expected = _canonical_lang(lang)
    from gloxi.bench import cyrillic_share, guess_language

    if expected != "uk" and _use_langid():
        # D112: the same rule as the bench lang check (a close call between
        # neighbours goes to the expected language).
        from gloxi.bench import language_matches

        if cyrillic_share(answer) <= 0.1 and language_matches(answer, expected):
            return None
        return Issue(WRONG_LANGUAGE, langid.guess(answer) or "unknown")
    guessed = langid.guess(answer) if _use_langid() else guess_language(answer)
    if expected == "uk":
        # Same rule as the bench: a Ukrainian answer is Cyrillic without Russian letters.
        if cyrillic_share(answer) >= 0.6 and not re.search(r"[ыэъёЫЭЪЁ]", answer):
            return None
        return Issue(WRONG_LANGUAGE, guessed or "not-uk")
    if expected == "ca@valencia":
        expected = "ca"
    if guessed is None:
        return None
    if guessed == expected:
        return None
    # Catalan / Valencian are one language for this check.
    if expected == "ca" and guessed == "ca":
        return None
    return Issue(WRONG_LANGUAGE, guessed)
