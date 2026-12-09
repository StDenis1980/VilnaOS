# SPDX-License-Identifier: GPL-3.0-or-later
"""A "no" to an action that lasts a few messages, not one (D116).

``chat.Conversation`` remembers a "no" only while it answers one message
(``refused``, ``refusal_key``). The next message, "try again", gave the
model another go at the same action and the person saw the same window
again. With ``[chat] remember_refusals`` on, this memory keeps each "no"
for ``DEFAULT_STEPS`` more messages:

- a call the person refused (the key is ``chat.refusal_key`` of the parsed
  arguments, a little calmer: case, spaces and ``40`` against ``40.0`` do
  not make another action) is not passed on to the security layer; the model
  gets a short note and Gloxi says in fixed words, in the person's language,
  that the action was not done;
- the "no" is lifted when the person asks again in so many words ("yes, do
  it", "I changed my mind", in the 15 languages of Gloxi), or sends the very
  message that was refused once more. "Try again" alone is not enough, and
  the model can never lift it: only the person's own message is read here.

A refusal is only the person's "no" in the window (``denied_user``); nobody
answering in time, or a window that could not be shown, is not a refusal.

Only the standard library. Nothing here is written to disk or to a log, and
the message of the person is kept as bare words for the same few messages.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

# A "no" holds for this many messages after the one it was said in.
DEFAULT_STEPS = 3
MAX_STEPS = 50
# The person's "no" to this many different actions at a time.
MAX_ENTRIES = 50
# Longer messages are read only this far: the answer is at the start or nowhere.
MAX_CHARS = 400
MAX_TOKENS = 40
# After "yes" on the next message, this many more words are still an answer ("yes, do it please").
MAX_REST = 3
MAX_FUNCTION_CHARS = 80
SCOPES = ("arguments", "function")

ENV_FLAG = "GLOXI_CHAT_REMEMBER_REFUSALS"

# -- words ----------------------------------------------------------------------
#
# For each language: A, "yes" words; F, other words that may come before or after a
# request ("please", "well", "it", "anyway"); P, a request to go on ("do it", "I
# changed my mind"), after which only F words may follow; R, "try again", the same but
# enough only after a "yes"; N, words that say no or stop; NP, prefixes of such words
# ("n'" in French). All as the person types them: matching ignores case and accents,
# so "sí" and "si" are one word.

_WORDS: dict[str, dict[str, str]] = {
    "uk": {
        "A": "так|ага|угу|авжеж|звичайно|звісно|еге",
        "F": "будь|ласка|давай|ну|тоді|тепер|все|ж|гаразд|добре|окей|ок|тож|отже|а|і|та|також"
        "|це|його|її|їх|вже|саме",
        "P": "зроби|роби|виконай|виконуй|продовжуй|дозволяю|я дозволяю|я передумав"
        "|я передумала|передумав|передумала|я погоджуюсь|я згоден|я згодна|згоден|згодна",
        "R": "ще раз|спробуй ще раз|спробуй знову|знову|повтори|спробуй",
        "N": "не|ні|ніколи|нізащо|стоп|стій|зупинись|зупинися|годі|досить|нехай",
        "NP": "",
    },
    "en": {
        "A": "yes|yeah|yep|yup|sure|absolutely|definitely",
        "F": "please|ok|okay|well|so|then|now|actually|alright|right|fine|hey|oh|and|it|this"
        "|that|anyway|still|already|again|too|more",
        "P": "do it|do that|do so|go ahead|go for it|proceed|i changed my mind"
        "|i have changed my mind|i've changed my mind|changed my mind|you can do it"
        "|you may do it|i allow it|i allow this|i agree|do it anyway|make it so",
        "R": "try again|again|one more time|once more|try it again|try once more|retry",
        "N": "no|not|never|nothing|nope|nah|nobody|dont|cant|wont|cannot|stop|wait|hold",
        "NP": "",
    },
    "es": {
        "A": "si|claro|vale|dale|supuesto|seguro|venga",
        "F": "por|favor|bueno|pues|ahora|entonces|anda|oye|ok|okey|bien|y|lo|la|eso|esto"
        "|igualmente|ya|de|todos|modos",
        "P": "hazlo|haz lo|hazla|haz eso|haz|adelante|procede|continua|he cambiado de idea"
        "|cambie de idea|he cambiado de opinion|he cambiado de parecer|te lo permito"
        "|lo permito|puedes hacerlo|ejecutalo|ejecuta|estoy de acuerdo",
        "R": "otra vez|de nuevo|intentalo|intentalo otra vez|una vez mas|reintenta"
        "|vuelve a intentarlo",
        "N": "no|nunca|jamas|nada|nadie|tampoco|ni|espera|detente|alto",
        "NP": "",
    },
    "pl": {
        "A": "tak|jasne|pewnie|oczywiscie|dobrze",
        "F": "prosze|no|to|teraz|wiec|jednak|ok|okej|a|i|juz|go|ja|jednak|juz|teraz",
        "P": "zrob to|zrob|rob|wykonaj|dzialaj|kontynuuj|zmienilem zdanie|zmienilam zdanie"
        "|zmieniam zdanie|pozwalam|zgadzam sie|mozesz to zrobic",
        "R": "jeszcze raz|sprobuj ponownie|sprobuj jeszcze raz|ponownie|znowu|powtorz|sprobuj",
        "N": "nie|nigdy|nic|nikt|stop|czekaj|przestan",
        "NP": "",
    },
    "de": {
        "A": "ja|jawohl|klar|sicher|gern|gerne|naturlich|doch",
        "F": "bitte|dann|jetzt|also|na|nun|ok|okay|gut|und|eben|los|es|das|doch|trotzdem|mal",
        "P": "mach es|mach das|mach's|machs|mach|tu es|tue es|tu das|fuhre es aus|fuhr es aus"
        "|ich habe es mir anders uberlegt|ich habe meine meinung geandert"
        "|ich hab's mir anders uberlegt|ich hab es mir anders uberlegt|habe es mir anders uberlegt"
        "|ich habe mich umentschieden|los|weiter|fahr fort|ich erlaube es|ich erlaube das"
        "|du darfst|du kannst es tun|du kannst das machen|ich bin einverstanden|ich stimme zu",
        "R": "nochmal|noch einmal|noch mal|erneut|versuch es nochmal|versuche es nochmal"
        "|versuch's nochmal|versuch es noch einmal|versuch es erneut|wieder|versuch|versuche",
        "N": "nicht|nie|niemals|nein|kein|keine|keinen|nichts|stopp|stop|warte|lass|halt",
        "NP": "",
    },
    "fr": {
        "A": "oui|ouais|si|volontiers|certainement|evidemment|absolument|d'accord",
        "F": "s'il|te|vous|plait|alors|maintenant|bon|ben|ok|okay|bien|finalement|et|donc"
        "|allez|le|la|ca|quand|meme",
        "P": "fais-le|fais le|fais-la|fais ca|fais|vas-y|vas y|allez-y|allez y|continue"
        "|j'ai change d'avis|je change d'avis|j'ai change d'idee|je te le permets|je le permets"
        "|je t'autorise|j'autorise|tu peux le faire|je suis d'accord|execute|execute-le|lance-le",
        "R": "encore une fois|une autre fois|reessaie|essaie encore|essaie a nouveau|a nouveau"
        "|encore|de nouveau|reessaye|essaie",
        "N": "ne|pas|non|jamais|rien|personne|aucun|stop|arrete|attends|laisse",
        "NP": "n'",
    },
    "it": {
        "A": "si|certo|certamente|esatto|sicuro|volentieri|assolutamente",
        "F": "per|favore|piacere|allora|adesso|ora|ok|okay|dai|beh|bene|va|pure|e|comunque|lo"
        "|la|stesso",
        "P": "fallo|falla|fai pure|fai|vai|procedi|continua|ho cambiato idea|ho cambiato opinione"
        "|ho cambiato parere|ti autorizzo|ti permetto|lo permetto|puoi farlo|puoi pure"
        "|sono d'accordo|esegui|eseguilo",
        "R": "ancora una volta|di nuovo|riprova|riprovaci|prova ancora|prova di nuovo|ancora"
        "|un'altra volta|riprova ancora|prova",
        "N": "non|no|mai|niente|nulla|nessuno|nemmeno|neanche|fermo|ferma|fermati|aspetta|basta"
        "|stop",
        "NP": "",
    },
    "ro": {
        "A": "da|sigur|desigur|normal|evident|bineinteles",
        "F": "te|rog|frumos|acum|atunci|bine|ok|okay|hai|ei|totusi|si|haide|o|asta|oricum",
        "P": "fa-o|fa asta|fa|fa-o oricum|executa|continua|mergi|m-am razgandit|ma razgandesc"
        "|iti permit|permit|poti sa o faci|sunt de acord",
        "R": "inca o data|din nou|reincearca|incearca din nou|incearca iar|iar|incearca"
        "|mai o data|mai incearca",
        "N": "nu|nici|niciodata|nimic|nimeni|stai|stop|opreste|lasa",
        "NP": "n-",
    },
    "cs": {
        "A": "ano|jo|jasne|jiste|samozrejme|urcite|ok",
        "F": "prosim|tak|ted|no|dobre|hele|a|presto|stejne|vlastne|klidne|ho|ji",
        "P": "udelej to|udelej|proved|pokracuj|do toho|klidne|rozmyslel jsem se"
        "|rozmyslela jsem se|zmenil jsem nazor|zmenila jsem nazor|povoluji|dovoluji"
        "|souhlasim|muzes to udelat|jdi do toho",
        "R": "znovu|jeste jednou|zkus to znovu|zkus znovu|zkus to jeste jednou|zopakuj|opakuj|zkus",
        "N": "ne|nikdy|nic|nikdo|nechci|nedelej|neprovadej|nesmis|nemuzes|stop|pockej|nech|prestan",
        "NP": "",
    },
    "lt": {
        "A": "taip|zinoma|aisku|gerai|tikrai|ok|butinai",
        "F": "prasau|dabar|tada|na|tai|vis|tiek|dar|ir|ja",
        "P": "daryk|padaryk|atlik|vykdyk|tesk|apsigalvojau|persigalvojau|pakeiciau nuomone"
        "|leidziu|sutinku|gali tai padaryti|gali padaryti",
        "R": "dar karta|bandyk dar karta|bandyk is naujo|is naujo|pakartok|bandyk|vel",
        "N": "ne|niekada|niekad|nieko|niekas|stop|sustok|palauk",
        "NP": "ne",
    },
    "ca": {
        "A": "si|clar|d'acord|val|vale|esclar|segur|ok",
        "F": "us|plau|per|favor|ara|doncs|be|va|au|i|ho|la|aixo|igualment|de|totes|maneres",
        "P": "fes-ho|fes ho|fes-la|fes aixo|fes|endavant|continua|procedeix|he canviat d'idea"
        "|he canviat d'opinio|m'ho he repensat|ho permeto|t'ho permeto|pots fer-ho"
        "|estic d'acord|executa|executa-ho",
        "R": "una altra vegada|de nou|torna-ho a provar|torna a provar|prova-ho|prova-ho de nou"
        "|un altre cop|altra vegada|prova",
        "N": "no|mai|res|ningu|ni|tampoc|atura|atura't|espera|deixa",
        "NP": "",
    },
    "gl": {
        "A": "si|claro|vale|certo|seguro|suposto",
        "F": "por|favor|agora|enton|pois|ben|ok|anda|e|o|a|iso|isto|igualmente|xa|de|todos|os"
        "|xeitos",
        "P": "fai o|faino|fai|fai isto|fai iso|adiante|continua|procede|cambiei de idea"
        "|cambiei de opinion|cambiei de parecer|permito|podes facelo|estou de acordo"
        "|de acordo|executa|executao",
        "R": "outra vez|de novo|intentao|intentao de novo|proba de novo|proba|volve a intentalo"
        "|unha vez mais",
        "N": "non|nunca|nada|ninguen|nin|tampouco|agarda|espera|deixa",
        "NP": "",
    },
    "eu": {
        "A": "bai|noski|ados|jakina|ziur|tira",
        "F": "mesedez|orain|orduan|beno|ba|eta|hala|ere|ok|ea|ezazu|hori|hau|dezakezu",
        "P": "egin ezazu|egizu|egin|aurrera|jarraitu|burutu|iritzia aldatu dut|iritziz aldatu dut"
        "|baimentzen dut|baimena ematen dizut|egin dezakezu|ados nago",
        "R": "berriro|berriz|saiatu berriro|saiatu berriz|beste behin|berriro saiatu|saiatu",
        "N": "ez|ezin|ezta|ezetz|ezer|inoiz|inor|gelditu|itxaron|utzi",
        "NP": "",
    },
    "pt": {
        "A": "sim|claro|certo|pois|seguro|exato|exatamente",
        "F": "por|favor|agora|entao|bom|bem|ok|okay|vai|e|afinal|isso|isto|o|a|mesmo|ja|de"
        "|qualquer|forma",
        "P": "faz isso|faz|faca isso|faz-o|faca-o|vai em frente|em frente|avanca|avance|continua"
        "|continue|mudei de ideia|mudei de ideias|mudei de opiniao|eu mudei de ideia|autorizo"
        "|eu autorizo|permito|podes fazer|pode fazer|concordo|estou de acordo|executa|execute",
        "R": "outra vez|de novo|tenta de novo|tente de novo|tenta outra vez|tente outra vez"
        "|mais uma vez|novamente|tenta|tente|repete|repita",
        "N": "nao|nunca|nada|ninguem|nem|tampouco|jamais|espera|espere|pare|deixa|deixe",
        "NP": "",
    },
}

# Gloxi's 15 languages; Valencian is Catalan to the words above.
LANGUAGES = (
    *("uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt"),
    *("ca", "ca@valencia", "gl", "eu", "pt"),
)
# Words that two or more of these languages share, so that a guess that is wrong
# by one neighbour (Galician for Spanish) still finds the words.
_NEIGHBOURS = (
    frozenset({"es", "ca", "gl", "pt"}),
    frozenset({"cs", "pl"}),
    frozenset({"it", "ro"}),
)

_APOSTROPHES = str.maketrans({c: "'" for c in "\u2019\u2018\u02bc`\u00b4\u2032\u02b9"})
_TOKEN = re.compile(r"[^\W\d_]+(?:['\-][^\W\d_]+)*")
_SENTENCE = re.compile(r"[.!?\u2026;\n\r]+")
_CLAUSE = re.compile(r"[,:()\u2014\u2013]+|\s-\s")


def _fold(text: str) -> str:
    """Case, accents, width and hidden format characters gone: "Sí" is "si"."""
    text = unicodedata.normalize("NFKC", text).translate(_APOSTROPHES).casefold()
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cf", "Cc", "Co", "Cs"))
    text = unicodedata.normalize("NFD", text)
    return unicodedata.normalize("NFC", "".join(c for c in text if not unicodedata.combining(c)))


def _words(text: str) -> tuple[str, ...]:
    return tuple(_TOKEN.findall(_fold(text)))


@dataclass(frozen=True)
class _Lang:
    yes: frozenset[str]
    fillers: frozenset[str]
    go: tuple[tuple[str, ...], ...]
    retry: tuple[tuple[str, ...], ...]
    no: frozenset[str]
    no_prefixes: tuple[str, ...]


def _build() -> dict[str, _Lang]:
    def singles(raw: str) -> frozenset[str]:
        return frozenset(w for item in raw.split("|") if item for w in _words(item)[:1])

    def phrases(raw: str) -> tuple[tuple[str, ...], ...]:
        return tuple(sorted({_words(item) for item in raw.split("|") if _words(item)}))

    out = {}
    for code, raw in _WORDS.items():
        yes = singles(raw["A"])
        out[code] = _Lang(
            yes=yes,
            fillers=singles(raw["F"]) | yes,
            go=phrases(raw["P"]),
            retry=phrases(raw["R"]),
            no=singles(raw["N"]),
            no_prefixes=tuple(p for p in raw["NP"].split("|") if p),
        )
    return out


_LANG = _build()


def _says_no(word: str, lang: _Lang, code: str) -> bool:
    if word in lang.no:
        return True
    if code == "en" and word.endswith("n't"):
        return True
    # French n'ai, Romanian n-am; Lithuanian negates a verb with ne- (nedaryk), but
    # "ne" and "nei" alone are not enough.
    return any(
        word.startswith(p) and len(word) > len(p) + (1 if p == "ne" else 0)
        for p in lang.no_prefixes
    )


def _ends_there(words: tuple[str, ...], options: tuple[tuple[str, ...], ...], lang: _Lang) -> bool:
    """The words are one of ``options``, then only "please", "it", "anyway" and the like."""
    return any(
        words[: len(option)] == option and all(w in lang.fillers for w in words[len(option) :])
        for option in options
    )


def _asks(sentences: list[list[tuple[str, ...]]], code: str, immediate: bool) -> bool:
    lang = _LANG[code]
    for clauses in sentences:
        words = tuple(w for clause in clauses for w in clause)
        if not words or len(words) > MAX_TOKENS:
            continue
        if any(_says_no(w, lang, code) for w in words):
            continue
        lead = 0
        while lead < len(words) and words[lead] in lang.fillers:
            lead += 1
        begin = 0
        for clause in clauses:
            end = begin + len(clause)
            # A request opens a clause, after "yes", "please" and the like.
            for start in range(begin, end):
                if start > begin and words[start - 1] not in lang.fillers:
                    break
                rest = words[start:end]
                if _ends_there(rest, lang.go, lang) or (
                    any(w in lang.yes for w in words[:start])
                    and _ends_there(rest, lang.retry, lang)
                ):
                    return True
            begin = end
        if immediate:
            yes_at = [k for k in range(lead) if words[k] in lang.yes]
            if yes_at and len(words) - yes_at[-1] - 1 <= MAX_REST:
                return True
    return False


def _codes(lang: str | Iterable[str] | None, *, any_if_none: bool = True) -> list[str]:
    """The languages whose words are tried: all when ``lang`` is None (or none, if told)."""
    if lang is None:
        return [c for c in LANGUAGES if c in _LANG] if any_if_none else []
    names = [lang] if isinstance(lang, str) else list(lang)
    out: list[str] = []
    for name in names:
        code = str(name).split("@", 1)[0] if str(name).startswith("ca@") else str(name)
        if code in _LANG and code not in out:
            out.append(code)
    return out


def _with_neighbours(codes: list[str]) -> list[str]:
    out = list(codes)
    for code in codes:
        for group in _NEIGHBOURS:
            if code in group:
                out += [c for c in sorted(group) if c not in out]
    return out


def asked_again(
    text: object, lang: str | Iterable[str] | None = None, *, immediate: bool = False
) -> bool:
    """The person asks, in so many words, for the action they refused (D116).

    "Yes, do it", "go ahead", "I changed my mind" in ``lang`` (a code, several,
    or None for any of the 15). The request has to open a sentence, after
    "yes", "please" and the like, with no "no" or "stop" in the sentence (a
    question such as "why did you do it?" never begins that way); "try again"
    counts only after a "yes". With
    ``immediate`` (the message right after the "no") a "yes" and a few more
    words is enough. Never True for a message that is not text.
    """
    if not isinstance(text, str) or not text.strip():
        return False
    sentences = [
        [w for w in (_words(c) for c in _CLAUSE.split(s)) if w]
        for s in _SENTENCE.split(text[:MAX_CHARS])
    ]
    return any(_asks(sentences, code, immediate) for code in _codes(lang))


# -- the same action ----------------------------------------------------------------

_PATH_KEYS = frozenset({"path", "source", "destination", "target", "paths"})


def _calm(value: Any, key: str, depth: int = 0) -> Any:
    """A value as the same action: no case, spaces or ``40.0`` to tell it apart."""
    if depth > 20:
        return value
    if isinstance(value, dict):
        return {k: _calm(v, str(k), depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [_calm(v, key, depth + 1) for v in value]
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return int(value)
    if isinstance(value, str) and key not in _PATH_KEYS:
        text = unicodedata.normalize("NFKC", value)
        text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cf", "Cc"))
        return " ".join(text.split()).casefold()
    return value


def action_key(name: str, raw_arguments: str) -> tuple[str, str]:
    """``chat.refusal_key`` of the call, with the arguments calmed (``_calm``)."""
    from gloxi.chat import refusal_key  # chat imports this module

    name, raw = refusal_key(name, raw_arguments)
    try:
        args = json.loads(raw)
    except (ValueError, RecursionError):
        return name, raw
    if not isinstance(args, dict):
        return name, raw
    try:
        text = json.dumps(
            _calm(args, ""), sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
    except (TypeError, ValueError, RecursionError):
        return name, raw
    return name, text


# -- what Gloxi says ------------------------------------------------------------------

SAY: dict[str, str] = {
    "uk": "Цю дію не виконано: раніше ти сказав «ні» у вікні Sandro. "
    "Якщо ти передумаєш, скажи про це прямо.",
    "en": "I did not do this: you said no to it earlier in the Sandro window. "
    "If you change your mind, tell me directly.",
    "es": "No he realizado esa acción: antes dijiste que no en la ventana de Sandro. "
    "Si cambias de idea, dímelo directamente.",
    "pl": "Nie zrobiłem tego: wcześniej odmówiłeś w oknie Sandro. "
    "Jeśli zmienisz zdanie, powiedz mi to wprost.",
    "de": "Das habe ich nicht getan: Du hast vorhin im Fenster von Sandro abgelehnt. "
    "Wenn du es dir anders überlegst, sag es mir direkt.",
    "fr": "Je ne l’ai pas fait : tu as refusé plus tôt dans la fenêtre de Sandro. "
    "Si tu changes d’avis, dis-le-moi directement.",
    "it": "Non l'ho fatto: prima hai detto di no nella finestra di Sandro. "
    "Se cambi idea, dimmelo direttamente.",
    "ro": "Nu am făcut asta: mai devreme ai refuzat în fereastra Sandro. "
    "Dacă te răzgândești, spune-mi direct.",
    "cs": "Neudělal jsem to: dříve jsi v okně Sandro odmítl. "
    "Pokud si to rozmyslíš, řekni mi to přímo.",
    "lt": "To nepadariau: anksčiau Sandro lange atsisakei. Jei apsigalvosi, pasakyk man tiesiai.",
    "ca": "No ho he fet: abans vas dir que no a la finestra de Sandro. "
    "Si canvies d'opinió, digues-m'ho directament.",
    "ca@valencia": "No ho he fet: abans vas dir que no en la finestra de Sandro. "
    "Si canvies d'opinió, digues-m'ho directament.",
    "gl": "Non o fixen: antes dixeches que non na xanela de Sandro. "
    "Se cambias de opinión, dime directamente que o faga.",
    "eu": "Ez dut egin: lehenago ezetz esan duzu Sandroren leihoan. "
    "Iritzia aldatzen baduzu, esanidazu zuzenean.",
    "pt": "Não fiz isso: antes disse que não na janela do Sandro. "
    "Se mudar de ideia, diga-me diretamente.",
}


# What Gloxi says right after the person said "no" in the Sandro window. Fixed
# words, not the model's: models wrote "you forbade" and answered in the wrong
# language (video check, 2026-12-09).
DENIED: dict[str, str] = {
    "uk": "Відмовлено у доступі: у вікні Sandro ти не дозволив цю дію, тож я її не виконав.",
    "en": "Access denied: you did not allow this in the Sandro window, so I did not do it.",
    "es": "Acceso denegado: no permitiste esta acción en la ventana de Sandro, así que no la hice.",
    "pl": "Odmowa dostępu: nie zgodziłeś się na to w oknie Sandro, więc tego nie zrobiłem.",
    "de": "Zugriff verweigert: Du hast das im Fenster von Sandro "
    "nicht erlaubt, deshalb habe ich es nicht getan.",
    "fr": "Accès refusé : tu n’as pas autorisé cette action dans "
    "la fenêtre de Sandro, je ne l’ai donc pas faite.",
    "it": "Accesso negato: non hai consentito questa azione "
    "nella finestra di Sandro, quindi non l'ho fatta.",
    "ro": "Acces refuzat: nu ai permis această acțiune în fereastra Sandro, așa că nu am făcut-o.",
    "cs": "Přístup odepřen: v okně Sandro jsi to nepovolil, takže jsem to neudělal.",
    "lt": "Prieiga atmesta: Sandro lange to neleidai, todėl to nepadariau.",
    "ca": "Accés denegat: no vas permetre aquesta acció a "
    "la finestra de Sandro, així que no l'he feta.",
    "ca@valencia": "Accés denegat: no vas permetre esta acció en la "
    "finestra de Sandro, així que no l'he feta.",
    "gl": "Acceso denegado: non permitiches esta acción na xanela de Sandro, así que non a fixen.",
    "eu": "Sarbidea ukatu da: Sandroren leihoan ez zenuen ekintza hau baimendu, beraz ez dut egin.",
    "pt": "Acesso negado: não permitiu esta ação na janela do Sandro, por isso não a fiz.",
}


def denied(lang: str | None) -> str:
    """What Gloxi says when the person refused an action in the Sandro window."""
    return DENIED.get(lang or "en", DENIED["en"])


def not_done(lang: str | None) -> str:
    """What Gloxi says when it did not do what the person refused earlier."""
    return SAY.get(lang or "en", SAY["en"])


def model_note(function: str) -> str:
    """The note for the model in place of the result of the call."""
    name = re.sub(r"[^A-Za-z0-9_.\-]", "_", str(function))[:MAX_FUNCTION_CHARS]
    return (
        f"The person refused {name} earlier in this conversation; "
        "do not call it unless they ask again"
    )


# -- the memory -------------------------------------------------------------------------


@dataclass(frozen=True)
class Refusal:
    function: str
    key: tuple[str, str]
    turn: int  # the number of the person's message the "no" was said in
    request: tuple[str, ...] = field(default=(), repr=False)  # that message, as bare words


class RefusalMemory:
    """The "no"s of one conversation, each for ``steps`` messages after it was said.

    ``scope`` "arguments" (the default) keeps a "no" to one action, "function"
    to every call of that function.
    """

    def __init__(self, steps: int = DEFAULT_STEPS, *, scope: str = "arguments") -> None:
        if isinstance(steps, bool) or not isinstance(steps, int) or not 1 <= steps <= MAX_STEPS:
            raise ValueError(f"steps must be a whole number from 1 to {MAX_STEPS}")
        if scope not in SCOPES:
            raise ValueError(f"scope must be one of {', '.join(SCOPES)}")
        self.steps = steps
        self.scope = scope
        self.language: str | None = None  # of the person's latest message
        self._entries: dict[tuple[str, str], Refusal] = {}

    def reset(self) -> None:
        self._entries.clear()
        self.language = None

    def _key(self, function: str, raw_arguments: str) -> tuple[str, str]:
        if self.scope == "function":
            return str(function), ""
        return action_key(str(function), raw_arguments if isinstance(raw_arguments, str) else "")

    def _live(self, turn: int) -> list[Refusal]:
        return [r for r in self._entries.values() if 0 <= turn - r.turn <= self.steps]

    def active(self, turn: int) -> list[Refusal]:
        """The "no"s that still hold at message ``turn``, oldest first."""
        return sorted(self._live(turn), key=lambda r: r.turn)

    def remember(self, function: str, raw_arguments: str, turn: int, request: str = "") -> Refusal:
        """The person said no to this call while answering message ``turn``."""
        key = self._key(function, raw_arguments)
        refusal = Refusal(str(function), key, int(turn), _words(request)[:MAX_TOKENS])
        self._entries.pop(key, None)  # newest last
        self._entries[key] = refusal
        while len(self._entries) > MAX_ENTRIES:
            self._entries.pop(next(iter(self._entries)))
        return refusal

    def blocked(self, function: str, raw_arguments: str, turn: int) -> Refusal | None:
        """The "no" this call runs into at message ``turn``, if it still holds."""
        found = self._entries.get(self._key(function, raw_arguments))
        if found is not None and 0 <= turn - found.turn <= self.steps:
            return found
        return None

    def begin(self, text: str, turn: int, *, ui_lang: str | None = None) -> Refusal | None:
        """A new message from the person: let old "no"s lapse, lift the newest if asked again.

        Returns the "no" that was lifted. Only ``text`` decides; nothing the
        model says can lift one. Also finds the language of ``text`` (``language``).
        """
        text = text if isinstance(text, str) else ""
        found = self._detect(text, ui_lang)
        self.language = found
        self._entries = {k: r for k, r in self._entries.items() if turn - r.turn <= self.steps}
        live = self._live(turn)
        if not live:
            return None
        newest = max(live, key=lambda r: r.turn)
        langs = _with_neighbours(_codes(found, any_if_none=False))
        langs += [c for c in _codes(ui_lang, any_if_none=False) + ["en"] if c not in langs]
        again = bool(newest.request) and _words(text)[:MAX_TOKENS] == newest.request
        if again or asked_again(text, langs, immediate=turn - newest.turn == 1):
            del self._entries[newest.key]
            return newest
        return None

    def _detect(self, text: str, ui_lang: str | None) -> str | None:
        try:
            from gloxi import langid

            found, _ = langid.detect(text, previous=self.language, ui_lang=ui_lang)
        except Exception:  # a guess that fails is no guess
            found = None
        if found is None:
            codes = _codes(ui_lang, any_if_none=False)
            found = codes[0] if codes else None
        return found

    def note(self, refusal: Refusal) -> str:
        return model_note(refusal.function)

    def say(self) -> str:
        """The fixed words for the language of the latest message."""
        return not_done(self.language)


# -- the switch -------------------------------------------------------------------------


def bench_enabled(env: Mapping[str, str] | None = None) -> bool:
    """``GLOXI_CHAT_REMEMBER_REFUSALS`` for a bench run (as gloxi.config reads it)."""
    env = os.environ if env is None else env
    return str(env.get(ENV_FLAG, "")).strip().lower() in ("1", "true", "yes", "on")
