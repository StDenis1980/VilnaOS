# SPDX-License-Identifier: GPL-3.0-or-later
"""The total and the due date of a bill come from the program, not from the model.

KLX, 22.12.2026 (#780): Qwen3 4B named the total and the date of a scanned bill
right, but its explanation invented facts around them and took up to 103 s. When
``files_read`` returns a document, Gloxi reads the amount to pay and the due date
from the lines that say so, shows them after the answer as written in the
document, and asks the model only for a short explanation.

Nothing is guessed: a value is shown only when a line with such words has it,
and when two such lines disagree it is not shown. Nothing here talks to a model
or the network.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# What files.read returns for a document; a plain text file has no format.
DOCUMENT_FORMATS = frozenset({"pdf", "image", "docx", "odt"})

# Words of "to pay" and of "pay by", folded to lower case, in the 15 languages.
_TOTAL = (
    "до сплати", "сума до оплати", "до оплати", "total a pagar", "importe total",
    "total factura", "total due", "amount due", "total to pay", "balance due", "do zapłaty",
    "zu zahlen", "zahlbetrag", "gesamtbetrag", "rechnungsbetrag", "net à payer",
    "total à payer", "montant à payer", "totale da pagare", "importo da pagare",
    "total de plată", "de plată", "k úhradě", "celkem k platbě", "mokėti", "mokėtina suma",
    "import total", "total a ingressar", "ordaindu beharreko", "guztira ordaintzeko",
    "valor a pagar",
)  # fmt: skip
_DUE = (
    "сплатити до", "оплатити до", "термін сплати", "строк сплати", "термін оплати",
    "строк оплати", "pay by", "due date", "payment due", "due by", "fecha límite",
    "fecha de vencimiento", "vencimiento", "pagar antes", "termin płatności",
    "płatne do", "zapłacić do", "zahlbar bis", "fällig", "fälligkeit", "date limite",
    "échéance", "à payer avant", "scadenza", "entro il", "scadență", "scadenţă",
    "termen de plată", "splatnost", "apmokėti iki", "sumokėti iki", "mokėjimo terminas",
    "data límit", "venciment", "vencemento", "data límite", "epemuga", "data de vencimento",
    "vencimento", "pagar até",
)  # fmt: skip

_CURRENCY = r"(?:€|\$|£|₴|грн\.?|uah\b|eur\b|usd\b|gbp\b|zł|pln\b|kč|czk\b|lei\b|ron\b)"
_NUMBER = r"\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+(?:[.,]\d{2})?|\d+(?:[.,]\d{2})?"
# A sum has a currency or two decimals, so "20 %" or an invoice number is none.
_MONEY = re.compile(
    rf"(?<![\w.,])(?:{_CURRENCY}\s?(?:{_NUMBER})|(?:{_NUMBER})\s?{_CURRENCY}"
    rf"|(?:\d{{1,3}}(?:[ \u00a0\u202f.,]\d{{3}})+|\d+)[.,]\d{{2}})(?![\w%]|[.,]\d)",
    re.IGNORECASE,
)
_DATE = re.compile(
    r"(?<![\d./-])(?:\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})|\d{4}-\d{2}-\d{2})(?![\d/-])"
    r"|(?<!\d)\d{1,2}\.?\s+(?:de\s+)?[^\W\d_]{3,}\.?\s+(?:de\s+)?\d{4}(?!\d)"
)

WORDS = {
    # (heading, total, due date, check)
    "uk": ("Програма знайшла в документі", "до сплати", "строк оплати", "Звірте з оригіналом."),
    "en": ("The program found in the document", "to pay", "due date", "Check the original."),
    "es": ("El programa encontró en el documento", "a pagar", "fecha límite",
           "Compruébalo con el original."),
    "pl": ("Program znalazł w dokumencie", "do zapłaty", "termin płatności",
           "Sprawdź z oryginałem."),
    "de": ("Das Programm fand im Dokument", "zu zahlen", "fällig bis",
           "Mit dem Original vergleichen."),
    "fr": ("Le programme a trouvé dans le document", "à payer", "date limite",
           "Vérifiez avec l’original."),
    "it": ("Il programma ha trovato nel documento", "da pagare", "scadenza",
           "Controlla con l’originale."),
    "ro": ("Programul a găsit în document", "de plată", "scadență",
           "Verificați cu originalul."),
    "cs": ("Program našel v dokumentu", "k úhradě", "splatnost", "Ověřte s originálem."),
    "lt": ("Programa rado dokumente", "mokėti", "apmokėti iki", "Palyginkite su originalu."),
    "ca": ("El programa ha trobat al document", "a pagar", "data límit",
           "Comproveu-ho amb l’original."),
    "ca@valencia": ("El programa ha trobat en el document", "a pagar", "data límit",
                    "Comproveu-ho amb l’original."),
    "gl": ("O programa atopou no documento", "a pagar", "data límite",
           "Compróbao co orixinal."),
    "eu": ("Programak dokumentuan aurkitu du", "ordaintzeko", "epemuga",
           "Egiaztatu jatorrizkoarekin."),
    "pt": ("O programa encontrou no documento", "a pagar", "vencimento",
           "Confirme no original."),
}  # fmt: skip

# For the model, after the document: English, as the rest of the tool text.
ASK_SHORT = (
    "Gloxi itself shows the person the amount to pay and the due date from this document "
    "under your answer. Unless they ask for something else, say in at most three short "
    "sentences what the document is for, and give no amounts, dates or calculations. "
    "Answer in the language of the person's message, not the language of these notes."
)


@dataclass(frozen=True)
class Bill:
    total: str = ""
    due: str = ""


# The words of "explain this bill" in Ukrainian, and of the request Gloxi puts in
# the field for a dropped file. A message with any other word asks something of
# its own, which the model answers.
_EXPLAIN_WORDS = (
    "а будь ласка мені нам це цей ця той він вона про що за чи тут і та й з зі із до коли "
    "прочитай поясни розкажи скажи коротко глянь подивись файл файли файлу файла документ "
    "документа документу фото скан знімок рахунок рахунку рахунка квитанція квитанцію квитанції "
    "платіжка платіжку скільки треба потрібно платити сплатити заплатити сплати"
)
_EXPLAIN_UK = frozenset(_EXPLAIN_WORDS.split())
_QUOTED = re.compile(r"«[^»]*»|“[^”]*”|\"[^\"]*\"|(?<!\S)[~/]\S+|\S+\.(?:pdf|png|jpe?g|docx|odt)\b")


def plain_request(text: str, bill: Bill) -> bool:
    """Whether the block alone answers ``text`` (Ukrainian, #780).

    KLX, 23.12.2026: Qwen3 4B explains a bill in broken Ukrainian with made-up
    words, so for "explain this bill" the person gets only the program's lines.
    """
    if not (bill.total and bill.due):
        return False
    words = re.findall(r"[^\W\d_]+", _QUOTED.sub(" ", text.lower()))
    return bool(words) and all(word in _EXPLAIN_UK for word in words)


def _value(lines: list[str], cues: tuple[str, ...], pattern: re.Pattern[str]) -> str:
    """The one value the lines with ``cues`` give; "" for none, or for two that differ."""
    found: dict[str, str] = {}
    for at, line in enumerate(lines):
        low = line.lower()
        ends = [low.rfind(cue) + len(cue) for cue in cues if cue in low]
        if not ends:
            continue
        # After the words; else earlier on the line; else alone on the next one.
        hits = pattern.findall(line[min(ends) :]) or pattern.findall(line)
        if not hits and at + 1 < len(lines) and pattern.fullmatch(lines[at + 1]):
            hits = [lines[at + 1]]
        if hits:
            value = " ".join(hits[0].split())
            found[re.sub(r"\D", "", value)] = value
    return next(iter(found.values())) if len(found) == 1 else ""


def find(result: object) -> Bill | None:
    """The bill in what ``files_read`` returned, or None."""
    if not isinstance(result, dict) or result.get("format") not in DOCUMENT_FORMATS:
        return None
    text = result.get("text")
    return from_text(text) if isinstance(text, str) else None


def from_text(text: str) -> Bill | None:
    """The bill in a text, or None."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    bill = Bill(_value(lines, _TOTAL, _MONEY), _value(lines, _DUE, _DATE))
    return bill if bill.total or bill.due else None


def block(bills: list[Bill], lang: str = "en") -> str:
    """The fixed lines to add after the answer; empty when there is no bill."""
    if not bills:
        return ""
    heading, total, due, check = WORDS.get(lang, WORDS["en"])
    lines = []
    for bill in bills:
        parts = [
            f"{total} {bill.total}" if bill.total else "",
            f"{due} {bill.due}" if bill.due else "",
        ]
        lines.append(f"{heading}: {'; '.join(p for p in parts if p)}.")
    return "\n\n" + "\n".join([*lines, check])
