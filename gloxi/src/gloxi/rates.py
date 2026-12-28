# SPDX-License-Identifier: GPL-3.0-or-later
"""Exchange rates: the question is read by rules, the answer is written by the program.

``mcp/rates`` (started by Sandro) takes the official table and does the sum.
Here a message that is only "100 USD to EUR" is turned into its call without
the model, and the call's result is put into fixed words: the number, the date
of the rate and its source are never retyped by the model.

Words are read in Ukrainian, English and Spanish; currency codes and signs with
any of these or no words at all. Anything else is left to the model, which can
call the same function.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import date
from typing import Any

from gloxi.i18n import N_
from gloxi.live_data import translate

OPERATION = "exchange_rate"
MAX_CHARS = 120

# Codes of the two tables. Any other three letters are not read as money here.
_CODES = (
    "AED AUD AZN BDT BRL CAD CHF CNY CZK DKK DZD EGP EUR GBP GEL "
    "HKD HUF IDR ILS INR ISK JPY KRW KZT LBP MDL MXN MYR NOK NZD "
    "PHP PLN RON RSD SAR SEK SGD THB TND TRY UAH USD VND ZAR"
)
CODES = frozenset(_CODES.split())
SIGNS = {"€": "EUR", "$": "USD", "£": "GBP", "₴": "UAH", "zł": "PLN"}
# (language, pattern, code). "Peso", "crown" and the like name several currencies: left out.
_WORDS = (
    ("uk", r"долар(?:и|ів|а|у|ах|ами)?(?: сша)?", "USD"),
    ("uk", r"грив(?:ня|ні|ень|ню|нях|нями|нею)|грн", "UAH"),
    ("uk", r"євро", "EUR"),
    ("uk", r"злот(?:ий|их|і|ого|ому|ими)", "PLN"),
    ("uk", r"фунт(?:и|ів|а|ах)?(?: стерлінгів)?", "GBP"),
    ("uk", r"швейцарськ(?:ий|их|і|ого|ими) франк(?:и|ів|а|ах)?|франк(?:и|ів|а|ах)?", "CHF"),
    ("en", r"(?:us )?dollars?", "USD"),
    ("en", r"euros?", "EUR"),
    ("en", r"hryvnias?", "UAH"),
    ("en", r"zlotys?|złotys?", "PLN"),
    ("en", r"pounds?(?: sterling)?", "GBP"),
    ("en", r"swiss francs?", "CHF"),
    ("es", r"d[oó]lar(?:es)?", "USD"),
    ("es", r"grivnas?", "UAH"),
    ("es", r"libras?(?: esterlinas?)?", "GBP"),
    ("es", r"francos? suizos?", "CHF"),
    ("pl", r"dolar(?:a|y|ów|ach|ami)?", "USD"),
    ("pl", r"złot(?:y|e|ych|ego|ymi)|złotówk(?:a|i|ę|ach)|złotówek", "PLN"),
    ("pl", r"funt(?:a|y|ów|ach)?(?: szterling(?:a|i|ów)?)?", "GBP"),
    ("pl", r"hrywn(?:a|y|ę|ach|ami)|hrywien", "UAH"),
)
_WORD_PATTERNS = tuple((lang, re.compile(p), code) for lang, p, code in _WORDS)
# "euro" and "euros" are Spanish too.
_SHARED = frozenset({"euro", "euros"})

_NAMES = "|".join(p for _, p, _ in _WORDS) + "|" + "|".join(re.escape(s) for s in SIGNS)
_CUR = rf"(?:{_NAMES}|[a-z]{{3}})"
_AMOUNT = r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*"
_SUM = rf"(?:(?P<a1>{_AMOUNT}) ?(?P<c1>{_CUR})|(?P<c2>{_CUR}) ?(?P<a2>{_AMOUNT}))"
_PREFIXES = (
    ("uk", r"скільки (?:це |буде )?|переведи |перевести |конвертуй "),
    ("en", r"convert |how much is |what is |what's "),
    ("es", r"cu[aá]nto (?:es|son) |cu[aá]ntos son |convierte |convertir "),
)
_PREFIX = "|".join(p for _, p in _PREFIXES)
_TO = r"(?: (?:to|in|into|в|у|на|en|a|w) | ?(?:=|->|→) ?)"
_FORWARD = re.compile(rf"(?:{_PREFIX})?{_SUM}{_TO}(?P<to>{_CUR})")
_REVERSE = re.compile(
    rf"(?:скільки|how many|how much|cu[aá]nt[oa]s) (?P<to>{_CUR}) "
    rf"(?:в|у|in|is|are|son|en|hay en) {_SUM}"
)

# "What is the rate of X in Y today": no sum, so the answer is for 1 of X.
_TODAY = r"(?: сьогодні| зараз| today| now| hoy| ahora| dzisiaj| dziś| teraz)?"
_PAIRS = (
    r"(?:який )?{t}курс {f} (?:до|в|у|щодо) {to}",
    r"(?:what(?: is|'s) )?(?:the )?(?:today's )?(?:exchange )?rate (?:of|from) (?:the )?{f} "
    r"(?:to|in|into|against) (?:the )?{to}",
    r"(?:¿)?(?:cu[aá]l es )?(?:el )?(?:tipo de )?cambio{t} (?:del |de la |de ){f} "
    r"(?:a|al|en|a la|frente al) {to}",
    r"(?:jaki jest )?{t}kurs {f} (?:w|do|na|wobec) {to}",
)
_RATE_OF = tuple(
    re.compile(
        p.format(
            f=rf"(?P<c1>{_CUR})",
            to=rf"(?P<to>{_CUR})",
            t=r"(?:сьогодні |зараз |de hoy |dzisiaj |dziś |obecnie )?",
        )
        + _TODAY
    )
    for p in _PAIRS
)


def _low(text: str) -> str:
    return " ".join(text.strip().strip("?!.¿¡ ").lower().split(" "))


def _match(low: str) -> re.Match[str] | None:
    found = _FORWARD.fullmatch(low) or _REVERSE.fullmatch(low)
    return found or next(filter(None, (p.fullmatch(low) for p in _RATE_OF)), None)


def language(text: str) -> str | None:
    """The language of a message ``parse`` reads, when its words say it.

    Only codes and signs ("€75 in usd") say none: the caller uses the interface's.
    """
    low = _low(text)
    found = _match(low)
    if not found:
        return None
    for word in (found.groupdict().get("c1"), found.groupdict().get("c2"), found["to"]):
        currency = _currency(word) if word else None
        if currency and currency[1]:
            return currency[1]
    return _prefix_language(low)


def parse(text: str) -> tuple[str, str, str] | None:
    """(amount, from, to) when ``text`` is only a currency question, else None."""
    if not isinstance(text, str) or len(text) > MAX_CHARS:
        return None
    low = _low(text)
    found = _match(low)
    if not found:
        return None
    groups = found.groupdict()
    source = _currency(groups.get("c1") or groups.get("c2"))
    target = _currency(found["to"])
    if source is None or target is None or source[0] == target[0]:
        return None
    said = source[1] or target[1] or _prefix_language(low)
    sum_ = groups.get("a1") or groups.get("a2")
    amount = _number(sum_, said) if sum_ else "1"
    return (amount, source[0], target[0]) if amount else None


def _currency(word: str) -> tuple[str, str | None] | None:
    if word in SIGNS:
        return SIGNS[word], None
    for language, pattern, code in _WORD_PATTERNS:
        if pattern.fullmatch(word):
            return code, None if word in _SHARED else language
    code = word.upper()
    return (code, None) if code in CODES else None


def _prefix_language(low: str) -> str | None:
    for language, pattern in _PREFIXES:
        if re.match(pattern, low):
            return language
    return None


def _number(text: str, language: str | None) -> str | None:
    """The amount with a dot, or None when "1,500" could be either of two numbers."""
    digits = re.sub(r"[ \u00a0\u202f]", "", text)
    marks = [c for c in digits if c in ".,"]
    if len(set(marks)) == 2:
        # "1.234,56" or "1,234.56": the last mark is the decimal one.
        head, _, tail = digits.rpartition(marks[-1])
        if not re.fullmatch(rf"\d{{1,3}}(?:\{marks[0]}\d{{3}})+", head):
            return None
        digits = f"{head.replace(marks[0], '')}.{tail}"
    elif len(marks) > 1:
        if not re.fullmatch(r"\d{1,3}(?:([.,])\d{3})(?:\1\d{3})+", digits):
            return None
        digits = digits.replace(marks[0], "")
    elif marks:
        mark = marks[0]
        head, _, tail = digits.partition(mark)
        if len(tail) == 3 and len(head) <= 3 and head != "0" and " " not in text:
            grouping = {"en": ",", "es": "."}.get(language or "")
            if mark == grouping:
                digits = head + tail
            elif language in ("en", "es") or (language == "uk" and mark == ","):
                digits = f"{head}.{tail}"
            else:
                return None
        else:
            digits = f"{head}.{tail}"
    return digits if re.fullmatch(r"\d{1,15}(\.\d{1,8})?", digits) else None


# -- a call that does not fit the message ----------------------------------------

# A word such as "dollar" names several currencies; any of them fits it.
_DOLLARS = frozenset(["USD", "CAD", "AUD", "NZD", "HKD", "SGD"])
# Looked for anywhere in a free question, in more languages than ``parse`` reads.
_MENTIONS = tuple(
    (re.compile(rf"(?<!\w)(?:{pattern})(?!\w)", re.IGNORECASE), frozenset(codes.split()))
    for pattern, codes in (
        (r"долар\w*|бакс\w*|dollars?|dollar[io]|d[oóò]l+ar\w*|doler\w*", " ".join(_DOLLARS)),
        (r"\$", " ".join(_DOLLARS)),
        (r"євро\w*|евро|euro(?:s|w)?|eurų|eurai|€", "EUR"),
        (r"грив\w*|грн|(?:hryvn|hrywn|hrivn|grivn|hřivn)\w*|₴", "UAH"),
        (r"злот\w*|z[lł]ot\w*|zł", "PLN"),
        (r"фунт\w*|pounds?|pfund|funt(?:a|y|ów|ach)?|libras?|sterlin\w*|£", "GBP"),
        (r"франк\w*|francs?|francos?|franchi|franken|frank(?:a|i|ów)", "CHF"),
        (r"йен\w*|ієн\w*|yens?|yenes", "JPY"),
        (r"юан\w*|yuans?|renminbi", "CNY"),
        (
            r"крон(?:а|и|у|ою|ами|ах)?|crowns?|korun\w*|koron(?:a|y|ę|ach|ami)?|kronen?|kroner|"
            r"kronor|couronnes?|coron[ae]s?",
            "CZK DKK ISK NOK SEK",
        ),
    )
)
# Codes in small letters only where they are no ordinary word ("try", "all").
_SMALL_CODES = frozenset(["usd", "eur", "uah", "pln", "gbp", "chf", "czk", "jpy", "cny"])


def _mentioned(text: str) -> list[frozenset[str]]:
    """The currencies the message names, each once, in the order they appear."""
    found = [(m.start(), codes) for p, codes in _MENTIONS for m in p.finditer(text)]
    for m in re.finditer(r"(?<![^\W\d_])[A-Za-z]{3}(?![^\W\d_])", text):
        word = m.group()
        if (word.isupper() and word in CODES) or word.lower() in _SMALL_CODES:
            found.append((m.start(), frozenset({word.upper()})))
    ordered: list[frozenset[str]] = []
    for _, codes in sorted(found, key=lambda item: item[0]):
        for i, seen in enumerate(ordered):
            if seen & codes:
                ordered[i] = seen & codes  # "$ … CAD" is one currency
                break
        else:
            ordered.append(codes)
    return ordered


def doubt(text: str, arguments: object) -> str | None:
    """A way to ask again, when a model's call does not fit the currencies named.

    Money in a currency nobody asked for is worse than no answer. With two or
    more currencies in the message, both of the call's must be among them; with
    one, at least one must be. A message that names none is left as it is.
    """
    try:
        given = json.loads(arguments) if isinstance(arguments, str) else arguments
        source = str(given["from_currency"]).strip().upper()
        target = str(given["to_currency"]).strip().upper()
        amount = str(given["amount"]).strip()
    except (ValueError, KeyError, TypeError, RecursionError):
        return None  # the tool refuses such a call itself
    named = _mentioned(text)
    union = frozenset().union(*named)
    fits = {source, target} <= union if len(named) > 1 else bool({source, target} & union)
    # The same currency twice: the model lost one of the two ("420 koron" → PLN to PLN).
    same = source == target
    if not same and (not named or fits):
        return None
    if (
        not named
        or (len(named) == 1 and not same)
        or not _PLAIN.fullmatch(amount)
        or len(amount) > 24
    ):
        return "100 EUR → PLN"
    codes = ["USD" if "USD" in c else min(c) for c in named]
    if same:
        first, second = next((c for c in codes if c != target), codes[0]), target
        if first == second:
            return "100 EUR → PLN"
    else:
        first = source if source in union else codes[0]
        second = next((c for c in codes if c != first), codes[1])
    if first not in CODES or second not in CODES:
        return "100 EUR → PLN"  # the model's own code: the example must be readable
    return f"{amount} {first} → {second}"


def ask_again(example: str, lang: str | None) -> str:
    return translate(_UNSURE, lang).format(example=example)


# -- the answer -------------------------------------------------------------

_ECB = N_("Reference rate of the European Central Bank for {date}: {rates}.")
_NBU = N_("Official rate of the National Bank of Ukraine for {date}: {rates}.")
_CROSS = N_("The result is calculated from these two rates.")
_BANK = N_("Your bank or card will use a different rate.")
_SAVED = N_("I could not get a newer rate, so this is the one saved earlier.")
_OLD = N_("This rate is more than 4 days old.")
_NO_DATA = N_(
    "I could not get the official rate and none is saved on this computer, so I give no number."
)
_NO_CURRENCY = N_("{source} publishes no rate for {currency}, so I give no number.")
_DENIED = N_("Without your permission I do not fetch the rate, so I give no number.")
_FAILED = N_("The exchange rate tool did not answer, so I give no number.")
_UNSURE = N_(
    "I am not sure which currencies you mean, so I give no number. Write it like this: {example}"
)
_SOURCES = {"ecb": N_("The European Central Bank"), "nbu": N_("The National Bank of Ukraine")}

_CODE = re.compile(r"[A-Z]{3}")
_PLAIN = re.compile(r"\d+(\.\d+)?")


def say(status: str, result: object, lang: str | None) -> str:
    """The whole answer to one call, in ``lang``. ``status`` is the call's."""
    if status == "denied":
        return translate(_DENIED, lang)
    if status != "done" or not isinstance(result, Mapping):
        return translate(_FAILED, lang)
    try:
        if result.get("available") is not True:
            return _unavailable(result, lang)
        return _answer(result, lang)
    except (KeyError, TypeError, ValueError):
        return translate(_FAILED, lang)


def _unavailable(result: Mapping[str, Any], lang: str | None) -> str:
    source = _SOURCES.get(str(result.get("source")))
    currency = str(result.get("currency", ""))
    if result.get("reason") == "unknown_currency" and source and _CODE.fullmatch(currency):
        return translate(_NO_CURRENCY, lang).format(
            source=translate(source, lang), currency=currency
        )
    return translate(_NO_DATA, lang)


def _answer(result: Mapping[str, Any], lang: str | None) -> str:
    source = result["source"]
    sentence = {"ecb": _ECB, "nbu": _NBU}[source]
    rates = []
    for item in result["rates"]:
        currency, value = _code(item["currency"]), _figure(item["rate"], lang)
        # ECB: units of the currency in one euro. NBU: hryvnias for one unit.
        pair = ("EUR", currency) if source == "ecb" else (currency, "UAH")
        rates.append(f"1 {pair[0]} = {value} {pair[1]}")
    day = date.fromisoformat(result["date"])
    shown = day.isoformat() if lang == "en" else f"{day:%d.%m.%Y}"
    head = (
        f"{_figure(result['amount'], lang)} {_code(result['from_currency'])} ≈ "
        f"{_figure(result['result'], lang)} {_code(result['to_currency'])}"
    )
    parts = [translate(sentence, lang).format(date=shown, rates="; ".join(rates))]
    if len(rates) == 2:
        parts.append(translate(_CROSS, lang))
    parts.append(translate(_BANK, lang))
    warnings = [translate(_SAVED, lang)] if result.get("saved") else []
    if result.get("old"):
        warnings.append(translate(_OLD, lang))
    lines = [head, " ".join(parts)]
    if warnings:
        lines.append(" ".join(warnings))
    return "\n\n".join(lines)


def _code(value: object) -> str:
    if not isinstance(value, str) or not _CODE.fullmatch(value):
        raise ValueError("not a currency code")
    return value


def _figure(value: object, lang: str | None) -> str:
    """Digits as the language writes them."""
    if not isinstance(value, str) or not _PLAIN.fullmatch(value):
        raise ValueError("not a number")
    whole, _, fraction = value.partition(".")
    group, mark = (",", ".") if lang == "en" else ("\u00a0", ",")
    whole = f"{int(whole):,}".replace(",", group)
    return f"{whole}{mark}{fraction}" if fraction else whole
