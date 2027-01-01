# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a message is a direct order to turn the daily digest on or off (#1181).

The schedule reads a request from fixed word lists. A message that only repeats
somebody else's words can hold the same words: a quoted order, a forwarded
email, a question, a negation ("don't stop the daily digest"), a hypothetical
("if I stopped the daily digest") or reported speech. None of these is an order
to Gloxi.

``direct_digest_order(text)`` answers "on", "off" or ``None``. It looks at the
raw text, punctuation included, because folding drops quote marks and the ">"
of a quoted line. It never turns anything on or off by itself: the schedule
asks it only when the person switched the check on
(``GLOXI_SCHEDULE_DIRECT_ONLY``, off by default).
"""

from __future__ import annotations

import os
import re
import unicodedata

ENABLE_ENV = "GLOXI_SCHEDULE_DIRECT_ONLY"
MAX_CHARS = 160  # the schedule reads no longer message either

_TRUE = frozenset({"1", "true", "yes", "on"})


def enabled(env: dict[str, str] | None = None) -> bool:
    """Whether the schedule asks for a direct order; off unless switched on."""
    environ = os.environ if env is None else env
    return environ.get(ENABLE_ENV, "").strip().lower() in _TRUE


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


# Quote marks, and a single quote that is not an apostrophe inside a word.
_QUOTE = re.compile(r"[\"«»“”„‟‹›‘’]|'(?!\w)|(?<!\w)'")
# A line quoted as in mail or chat: "> ...", "| ...".
_QUOTED_LINE = re.compile(r"^\s*(?:>|\||»|›)")
# A dash that introduces somebody's words: "— вимкни дайджест".
_DASH_LINE = re.compile(r"^\s*[—–]\s+")

# A forwarded or pasted email: its header lines, in uk/en/es and neighbours.
_MAIL = re.compile(
    r"(^|\n)\s*(from|sent|to|subject|cc|date|fwd?|re)\s*:"
    r"|forwarded|original message|переслан|перенаправл|від:|тема:"
    r"|reenviado|mensaje original|\bde:|asunto:|\bpara:"
)

# Reported speech: somebody else's words, with or without a colon.
_REPORTED = re.compile(
    r"\b(сказа\w*|казав|казала|написа\w*|писав|писала|просив|просила|попроси\w*|говори\w*"
    r"|переказа\w*|said|says|wrote|writes|asked|asks|told|tells|mentioned"
    r"|dijo|dice|escribio|escribi\w*|pidio|pregunto|coment\w*)\b"
)

# A letter or an email the person asks to write, or tells about.
_LETTER = re.compile(
    r"\b(напиш\w*|лист\w*|пиш\w*|write|letter|email|e-mail|mail|escribe|escribir|carta|correo)\b"
)

# A hypothetical or a condition.
_HYPOTHETICAL = re.compile(r"\b(якби|коли б|якщо|if|suppose|assuming|in case|would|si|en caso)\b")

# A question, even without a question mark.
_QUESTION_START = re.compile(
    r"^\s*(чи|що таке|як|навіщо|чому|коли|скільки|можеш"
    r"|what|how|why|when|should|shall|can|could|would|do you|does|is|are|did"
    r"|que|como|cuando|por que|puedes|podrias|deberia)\b"
)

# A negation that turns the order around: "don't stop", "do not show", "не вимикай".
_NEGATION = re.compile(
    r"\b(don'?t|do not|does not|doesn'?t|never|not)\b"
    r"|\bне\s+(вимикай|виключай|скасовуй|прибирай|зупиняй|припиняй|вмикай|включай|показуй)"
    r"|\bno\s+(desactives|canceles|quites|pares|muestres|actives|envies)\b"
    r"|\bnunca\b"
)
# "більше не показуй" is an order to stop, not a negation of one.
_STOP_SHOWING = re.compile(r"більше не\s+(показуй|надсилай|присилай)")

_DIGEST = re.compile(r"дайджест|digest|briefing|зведення|підсумок|огляд дня|resumen")
_OFF = re.compile(
    r"\b(вимкн\w*|скасу\w*|прибер\w*|перестан\w*|припин\w*|зупини\w*|більше не"
    r"|stop|cancel|disable|remove|turn off|switch off|no more"
    r"|desactiv\w*|cancela\w*|quita\w*|deja de)\b"
)
_ON_EVERY = re.compile(r"щоранк|щодня|кожн|every|daily|each|cada|todos los|todas las")
_ON_VERB = re.compile(
    r"\b(увімкн\w*|ввімкн\w*|показуй|покажи|надсилай|присилай|turn on|enable|show|give|send"
    r"|activa\w*|muestr\w*|muestra|dame|envia\w*|haz)\b"
)


def _folded(pattern: re.Pattern[str]) -> re.Pattern[str]:
    return re.compile(_fold(pattern.pattern), pattern.flags)


_MAIL, _REPORTED, _HYPOTHETICAL = _folded(_MAIL), _folded(_REPORTED), _folded(_HYPOTHETICAL)
_LETTER = _folded(_LETTER)
_QUESTION_START, _NEGATION = _folded(_QUESTION_START), _folded(_NEGATION)
_STOP_SHOWING = _folded(_STOP_SHOWING)
_DIGEST, _OFF = _folded(_DIGEST), _folded(_OFF)
_ON_EVERY, _ON_VERB = _folded(_ON_EVERY), _folded(_ON_VERB)


def _quoted(text: str) -> bool:
    if _QUOTE.search(text):
        return True
    if any(_QUOTED_LINE.search(line) for line in text.splitlines()):
        return True
    return bool(_DASH_LINE.search(text))


def direct_digest_order(text: str) -> str | None:
    """ "on" or "off" if ``text`` is a direct order about the daily digest, else ``None``."""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
        return None
    if _quoted(text):
        return None
    flat = _fold(text)
    if (
        _MAIL.search(flat)
        or _LETTER.search(flat)
        or _REPORTED.search(flat)
        or _HYPOTHETICAL.search(flat)
    ):
        return None
    if "?" in text or "¿" in text or _QUESTION_START.search(flat.strip()):
        return None
    if _NEGATION.search(flat) and not _STOP_SHOWING.search(flat):
        return None
    if not _DIGEST.search(flat):
        return None
    if _OFF.search(flat):
        return "off"
    if _ON_EVERY.search(flat) or _ON_VERB.search(flat):
        return "on"
    return None


def allows(text: str, action: str, env: dict[str, str] | None = None) -> bool:
    """Whether the schedule may carry out ``action`` ("set" or "off") for ``text``.

    True whenever the check is switched off, so the schedule behaves as before.
    """
    if not enabled(env):
        return True
    want = {"set": "on", "off": "off"}.get(action)
    return want is not None and direct_digest_order(text) == want
