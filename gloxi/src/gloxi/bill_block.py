# SPDX-License-Identifier: GPL-3.0-or-later
"""What a bill says (sender, subject, total, due date) comes from the program.

KLX, 22.12.2026 (#780): Qwen3 4B named the total and the date of a scanned bill
right, but its explanation invented facts around them and took up to 103 s. When
``files_read`` returns a document, Gloxi reads who issued it, what it is for, the
amount to pay and the due date from the lines that say so, shows them as written
in the document, and asks the model only for a short explanation.

Nothing is guessed: a value is shown only when a line with such words has it,
and when two such lines disagree it is not shown. Nothing here talks to a model
or the network.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

# What files.read returns for a document; a plain text file has no format.
DOCUMENT_FORMATS = frozenset({"pdf", "image", "docx", "odt"})

# Words of "to pay" and of "pay by", folded to lower case, in the 15 languages.
_TOTAL = (
    "до сплати", "сума до оплати", "до оплати", "total a pagar", "importe factura",
    "total factura", "total due", "amount due", "total to pay", "balance due", "do zapłaty",
    "zu zahlen", "zahlbetrag", "gesamtbetrag", "rechnungsbetrag", "net à payer",
    "total à payer", "montant à payer", "totale da pagare", "importo da pagare",
    "total de plată", "de plată", "k úhradě", "celkem k platbě", "mokėti", "mokėtina suma",
    "import total", "total a ingressar", "ordaindu beharreko", "guztira ordaintzeko",
    "valor a pagar",
    # "Всього найменувань 1, на суму ...": the last line of the common Ukrainian
    # invoice, which has no "to pay" words.
    # The second is how a scan of a turned photo reads it.
    "найменувань", "найменуване", "найменуван»",
    "importe a pagar", "należność ogółem", "należności ogółem", "amount payable",
    "total payable",
)  # fmt: skip
# Read only when no line above is there: a Spanish electricity bill also prints
# "IMPORTE TOTAL" under the sum before tax.
_TOTAL_LOOSE = ("importe total",)
# A sum this much larger elsewhere on the page is that one plus the tax.
_MAX_TAX = 1.3
_DUE = (
    "сплатити до", "оплатити до", "термін сплати", "строк сплати", "термін оплати",
    "строк оплати", "pay by", "due date", "payment due", "due by", "fecha límite",
    "fecha de vencimiento", "vencimiento", "fecha de cargo", "pagar antes", "termin płatności",
    "płatne do", "zapłacić do", "zahlbar bis", "fällig", "fälligkeit", "date limite",
    "échéance", "à payer avant", "scadenza", "entro il", "scadență", "scadenţă",
    "termen de plată", "splatnost", "apmokėti iki", "sumokėti iki", "mokėjimo terminas",
    "data límit", "venciment", "vencemento", "data límite", "epemuga", "data de vencimento",
    "vencimento", "pagar até",
    "останній день оплати", "останній день сплати", "оплатіть, будь ласка, до",
    "сплатіть, будь ласка, до", "fecha de pago", "domiciliación bancaria el",
    "termin zapłaty", "last day to pay", "last date for payment",
)  # fmt: skip

# A labelled line ("Supplier: ...") that names who issued the bill; the second
# group is read only when no line of the first one is there.
_SENDER = (
    ("постачальник", "виконавець", "надавач послуг", "продавець", "supplier", "seller",
     "issued by", "emisor", "remite", "proveedor", "sprzedawca", "wystawca", "rechnungssteller",
     "lieferant", "émetteur", "fournisseur", "vendeur", "fornitore", "emittente", "furnizor",
     "dodavatel", "tiekėjas", "pardavėjas", "emissor", "proveïdor", "provedor", "hornitzailea",
     "fornecedor", "emitente"),
    ("отримувач платежу", "одержувач платежу", "отримувач коштів", "payee", "beneficiario",
     "odbiorca płatności", "zahlungsempfänger", "bénéficiaire", "beneficiar"),
)  # fmt: skip
_SUBJECT = (
    ("призначення платежу", "найменування послуги", "назва послуги", "послуга", "предмет",
     "concepto", "description", "subject", "service", "tytułem", "usługa", "przedmiot",
     "leistung", "betreff", "objet", "oggetto", "causale", "serviciu", "descriere", "předmět",
     "služba", "paslauga", "concepte", "assumpte", "servizo", "kontzeptua", "zerbitzua",
     "descrição", "serviço"),
)  # fmt: skip
# Without a label: a title such as "Рахунок за воду", else a fee line.
_TITLES = (
    r"(?:рахунок|квитанція|платіжка)(?:-фактура)?(?: на оплату)?(?: ?№ ?\S+)? за ",
    r"(?:datos de la )?(?:factura|recibo) de (?!fecha )", r"(?:invoice|bill) for ", r"faktura za ",
    r"rechnung für ", r"facture (?:de |d’|d'|pour )", r"(?:fattura|bolletta) (?:di |per )",
)  # fmt: skip
_FEES = (r"(?:плата|оплата) за ", r"opłata za ")
# A company's legal form, for a bill that only prints the name.
_COMPANY = re.compile(
    r"(?<![\w.])(?:ТОВ|ПрАТ|ПАТ|АТ|КП|ДП|ПП|ФОП|ФО-П|ОСББ|Ltd|LLC|Inc|GmbH|AG|S\.L\.U?|S\.A|SARL|SAS"
    r"|S\.r\.l|S\.p\.A|[Ss]p\. z o\.o|s\.r\.o|a\.s|UAB|SRL|S\.R\.L|Lda)(?!\w)"
)
# Lines about the one who pays are never the sender.
_CUSTOMER = (
    "платник", "споживач", "покупець", "замовник", "одержувач", "абонент", "client",
    "customer", "bill to", "nabywca", "odbiorca", "kunde", "acheteur", "odběratel",
    "mokėtojas", "pirkėjas",
)  # fmt: skip
_BANK = re.compile(r"\b(?:banco|bank|банк)\b", re.IGNORECASE)
# Registry numbers and accounts after a name on the same line.
_AFTER_NAME = re.compile(
    r"[,;]?\s*(?:\b(?:код|єдрпоу|іпн|iban|р/р|nif|cif|nip|vat|regon|domicilio|apartado)\b|\|).*",
    re.IGNORECASE,
)
# "№4471" and what OCR makes of the sign; the words after the number stay.
_NUMBER_OF_BILL = re.compile(r"\s*(?:№|#|\bN[oe]\b\.?)(?:\s*[\w/-]*\d[\w/-]*|\s*$)")
# Long enough for "ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ «…»".
MAX_NAME = 120
MAX_ITEM = 80
# A label without a colon, as scans print it: "Постачальник ТОВАРИСТВО ...".
_FORMS = "ТОВ|ТОВАРИСТВО|ФОП|ФО-П|ПП|АТ|ПрАТ|КП|АКЦІОНЕРНЕ|ФІЗИЧНА"
# The table of goods and services of an invoice, and where its first row ends.
_TABLE_HEAD = re.compile(
    r"(?:товари \(роботи, послуги\)|найменування|producto o servicio).*(?:ціна|сума|importe)",
    re.IGNORECASE,
)
_FIRST_ROW = re.compile(r"1(?!\d)\.?\s*(?:\|\s*)?(?=[^\W\d_])(.+)")
# A quantity ends the name only with a unit and the price after it: "за 12 місяців" stays.
_ROW_END = re.compile(
    r"\s{2,}|\s*\||\s+\d+\s*(?:\||(?=(?:послуга|шт|грн|од|міс)\b\.?\s*[|\d]))",
    re.IGNORECASE,
)
_AFTER_ROWS = re.compile(r"\d+\.?\s|разом|всього|усього|сума|total", re.IGNORECASE)
_COUNT = re.compile(r"найменуван\w*\s+(\d+)", re.IGNORECASE)

_CURRENCY = r"(?:€|\$|£|₴|грн\.?|uah\b|eur\b|usd\b|gbp\b|zł|pln\b|kč|czk\b|lei\b|ron\b)"
_NUMBER = r"\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+(?:[.,]\d{2})?|\d+(?:[.,]\d{2})?"
# One decimal digit is a sum only with a currency: "12,5 €", not "12,5" or "3.5".
_NUMBER_1 = r"\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+[.,]\d(?!\d)|\d+[.,]\d(?!\d)"
_MONEY_DIGITS = re.compile(rf"{_NUMBER}|{_NUMBER_1}")
# A sum has a currency or two decimals, so "20 %" or an invoice number is none.
# A minus or a typographic minus right before the sum is part of it (a refund).
_SIGN = r"(?:(?<!\w)[-−]\s?)?"
_MONEY = re.compile(
    # "грн. 00 коп." after a sum in words is not a sum, and the kopecks written
    # after "грн." belong to the sum before them.
    rf"(?<![\w.,])(?:{_SIGN}{_CURRENCY}\s?{_SIGN}(?:{_NUMBER})(?!\s*коп)"
    rf"|{_SIGN}(?:{_NUMBER})\s?{_CURRENCY}(?:\s?\d{{2}}\s?коп\.?)?"
    rf"|{_SIGN}(?:\d{{1,3}}(?:[ \u00a0\u202f.,]\d{{3}})+|\d+)[.,]\d{{2}}"
    rf"|{_SIGN}{_CURRENCY}\s?{_SIGN}(?:{_NUMBER_1})(?!\s*коп)"
    rf"|{_SIGN}(?:{_NUMBER_1})\s?{_CURRENCY}(?:\s?\d{{2}}\s?коп\.?)?)(?![\w%]|[.,]\d)",
    re.IGNORECASE,
)
_DATE = re.compile(
    r"(?<![\d./-])(?:\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})|\d{4}-\d{2}-\d{2})(?![\d/-])"
    r"|(?<!\d)\d{1,2}\.?\s+(?:de\s+)?[^\W\d_]{3,}\.?\s+(?:de\s+)?\d{4}(?!\d)"
)
# A numeric date with spaces around its separators ("15 . 01 . 2027", "15 / 01 / 2027")
# or written with spaces only ("15 01 2027"). Read only when day and month can exist.
_SP = r"[ \u00a0\u202f]"
_SEP = rf"(?:{_SP}*[./-]{_SP}*|{_SP}+)"
_DATE_SPACED = re.compile(
    rf"(?<![\d./-])(?:\d{{1,2}}{_SEP}\d{{1,2}}{_SEP}(?:\d{{4}}|\d{{2}})"
    rf"|\d{{4}}(?:{_SP}*-{_SP}*|{_SP}+)\d{{1,2}}(?:{_SP}*-{_SP}*|{_SP}+)\d{{1,2}})(?![\d/]|[.-]\d)"
)
# Relative due terms, shown as written; no calendar date is computed from them.
_RELATIVE = re.compile(
    r"кінця\s+місяця"
    r"|\d{1,2}\s+числа\s+наступного\s+місяця"
    r"|протягом\s+\d{1,3}\s+(?:календарних\s+|робочих\s+|банківських\s+)?(?:днів|дня|дні)"
    r"|fin\s+de\s+mes"
    r"|\d{1,3}\s+días\s+desde\s+la\s+fecha\s+de\s+(?:la\s+factura|emisión)"
    r"|en\s+(?:un|el)\s+plazo\s+de\s+\d{1,3}\s+días(?:\s+(?:naturales|hábiles))?"
    r"|końca\s+miesiąca"
    r"|w\s+ciągu\s+\d{1,3}\s+dni(?:\s+(?:roboczych|kalendarzowych))?"
    r"|w\s+terminie\s+\d{1,3}\s+dni(?:\s+(?:roboczych|kalendarzowych))?"
    r"|within\s+\d{1,3}\s+(?:working\s+|calendar\s+)?days"
    r"|(?:the\s+)?end\s+of\s+(?:the\s+)?month",
    re.IGNORECASE,
)
# A line with a relative term is a deadline only when it speaks of paying or of a term.
_PAY_WORDS = re.compile(
    r"сплатит|сплатіт|сплачу|сплачуй|оплатит|оплатіт|оплатіть|сплат[аіи]\b|строк|термін"
    r"|\bpay|\bdue\b|pagar|pago\b|plazo|płatn|zapła|wpła|termin",
    re.IGNORECASE,
)

WORDS = {
    # (heading, sender, subject, not found, total, due date, check)
    "uk": ("Програма знайшла в документі", "від кого", "за що", "не визначено",
           "до сплати", "строк оплати", "Звірте з оригіналом."),
    "en": ("The program found in the document", "from", "for", "not found",
           "to pay", "due date", "Check the original."),
    "es": ("El programa encontró en el documento", "emisor", "concepto", "no encontrado",
           "a pagar", "fecha límite", "Compruébalo con el original."),
    "pl": ("Program znalazł w dokumencie", "od kogo", "za co", "nie znaleziono",
           "do zapłaty", "termin płatności", "Sprawdź z oryginałem."),
    "de": ("Das Programm fand im Dokument", "von", "wofür", "nicht gefunden",
           "zu zahlen", "fällig bis", "Mit dem Original vergleichen."),
    "fr": ("Le programme a trouvé dans le document", "émetteur", "objet", "non trouvé",
           "à payer", "date limite", "Vérifiez avec l’original."),
    "it": ("Il programma ha trovato nel documento", "mittente", "causale", "non trovato",
           "da pagare", "scadenza", "Controlla con l’originale."),
    "ro": ("Programul a găsit în document", "de la", "pentru", "negăsit",
           "de plată", "scadență", "Verificați cu originalul."),
    "cs": ("Program našel v dokumentu", "od koho", "za co", "nenalezeno",
           "k úhradě", "splatnost", "Ověřte s originálem."),
    "lt": ("Programa rado dokumente", "nuo ko", "už ką", "nerasta",
           "mokėti", "apmokėti iki", "Palyginkite su originalu."),
    "ca": ("El programa ha trobat al document", "emissor", "concepte", "no trobat",
           "a pagar", "data límit", "Comproveu-ho amb l’original."),
    "ca@valencia": ("El programa ha trobat en el document", "emissor", "concepte", "no trobat",
                    "a pagar", "data límit", "Comproveu-ho amb l’original."),
    "gl": ("O programa atopou no documento", "emisor", "concepto", "non atopado",
           "a pagar", "data límite", "Compróbao co orixinal."),
    "eu": ("Programak dokumentuan aurkitu du", "igorlea", "kontzeptua", "ez da aurkitu",
           "ordaintzeko", "epemuga", "Egiaztatu jatorrizkoarekin."),
    "pt": ("O programa encontrou no documento", "emitente", "referente a", "não encontrado",
           "a pagar", "vencimento", "Confirme no original."),
}  # fmt: skip

UNREAD = {
    "uk": "не прочитано сторінок", "en": "pages not read", "es": "páginas sin leer",
    "pl": "nieprzeczytane strony", "de": "nicht gelesene Seiten", "fr": "pages non lues",
    "it": "pagine non lette", "ro": "pagini necitite", "cs": "nepřečtené stránky",
    "lt": "neperskaityta puslapių", "ca": "pàgines sense llegir",
    "ca@valencia": "pàgines sense llegir", "gl": "páxinas sen ler",
    "eu": "irakurri gabeko orriak", "pt": "páginas não lidas",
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
    sender: str = ""
    subject: str = ""
    unread: int = 0  # scanned pages nobody read: the sum may be on one of them


# The words of "explain this bill" in Ukrainian, and of the request Gloxi puts in
# the field for a dropped file. A message with any other word asks something of
# its own, which the model answers.
_EXPLAIN_WORDS = (
    "а будь ласка мені нам це цей ця той він вона про що за чи тут і та й з зі із до коли "
    "прочитай поясни розкажи скажи коротко глянь подивись файл файли файлу файла документ "
    "документа документу фото скан знімок рахунок рахунку рахунка квитанція квитанцію квитанції "
    "платіжка платіжку скільки треба потрібно платити сплатити заплатити сплати "
    "від кого кому хто виставив прислав надіслав"
)
_EXPLAIN_UK = frozenset(_EXPLAIN_WORDS.split())
_QUOTED = re.compile(r"«[^»]*»|“[^”]*”|\"[^\"]*\"|(?<!\S)[~/]\S+|\S+\.(?:pdf|png|jpe?g|docx|odt)\b")


def plain_request(text: str, bill: Bill) -> bool:
    """Whether the block alone answers ``text`` (Ukrainian, #780).

    KLX, 23.12.2026: Qwen3 4B explains a bill in broken Ukrainian with made-up
    words, so for "explain this bill" the person gets only the program's lines.
    """
    # Many invoices name no due date; the block then says so.
    if not bill.total:
        return False
    words = re.findall(r"[^\W\d_]+", _QUOTED.sub(" ", text.lower()))
    return bool(words) and all(word in _EXPLAIN_UK for word in words)


def _value(lines: list[str], cues: tuple[str, ...], pattern: re.Pattern[str]) -> str:
    """The one value the lines with ``cues`` give; "" for none, or for two that differ."""
    found = _values(lines, cues, pattern)
    return found[0] if len(found) == 1 else ""


def _values(lines: list[str], cues: tuple[str, ...], pattern: re.Pattern[str]) -> list[str]:
    """The different values the lines with ``cues`` give."""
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
    return list(found.values())


def _amount(value: str) -> float:
    number = _MONEY_DIGITS.search(value).group()
    digits = re.sub(r"\D", "", number)
    decimals = re.search(r"[.,](\d{1,2})$", number)
    return int(digits) / 10 ** (len(decimals.group(1)) if decimals else 0)


def _loose(lines: list[str]) -> list[str]:
    """The sums of the loose words, without one that may be the sum before tax."""
    found = _values(lines, _TOTAL_LOOSE, _MONEY)
    sums = [_amount(m) for line in lines for m in _MONEY.findall(line)]
    return [v for v in found if not any(_amount(v) < s <= _amount(v) * _MAX_TAX for s in sums)]


def _plain(value: str) -> str:
    """``value`` without links, addresses or markup; "" when it has one of the first two.

    It is text of a document someone else wrote, shown in Gloxi's own answer.
    """
    value = " ".join(value.split())
    if "://" in value or "www." in value.lower() or "@" in value:
        return ""
    return re.sub(r"[\[\]<>*_`#\\]", "", value).strip(" ,;:—-")


def _name(value: str) -> str:
    """``value`` as a short plain name; "" when it is not one."""
    value = _plain(_AFTER_NAME.sub("", " ".join(value.split())))
    ok = 2 <= len(value) <= MAX_NAME and any(c.isalpha() for c in value)
    return value if ok and not _MONEY.search(value) else ""


def _only(values: list[str]) -> str:
    """The one name among ``values``; "" for none, or for two that differ."""
    found = {v.lower(): v for v in values if v}
    return next(iter(found.values())) if len(found) == 1 else ""


def _labelled(lines: list[str], groups: tuple[tuple[str, ...], ...]) -> str:
    for cues in groups:
        words = "|".join(map(re.escape, cues))
        label = re.compile(rf"(?:{words})(?:\s*(?:[:|]|$)|\s+(?=(?:{_FORMS})\b))", re.IGNORECASE)
        values = []
        for at, line in enumerate(lines):
            if hit := label.match(line):
                rest = line[hit.end() :].strip() or "".join(lines[at + 1 : at + 2])
                values.append(_name(rest))
        if any(values):
            return _only(values)
    return ""


def _sender(lines: list[str]) -> str:
    if named := _labelled(lines, _SENDER):
        return named
    companies = []
    customer_above = False
    for line in lines:
        low = line.lower()
        customer = any(cue in low for cue in _CUSTOMER)
        # The payer's bank is a company too.
        if _COMPANY.search(line) and not (customer or customer_above or _BANK.search(line)):
            companies.append(_name(line))
        # "Client:" alone names the one on the next line.
        customer_above = customer and line.endswith(":")
    return _only(companies)


def _item(lines: list[str]) -> str:
    """The first row of the invoice's table, with how many more rows there are."""
    for at, line in enumerate(lines[:-1]):
        if not _TABLE_HEAD.search(line):
            continue
        row = _FIRST_ROW.match(lines[at + 1])
        if not row:
            continue
        item = _plain(_ROW_END.split(row.group(1))[0])
        if len(item) < 2 or _MONEY.search(item):
            return ""
        wrapped = at + 2 < len(lines) and not _AFTER_ROWS.match(lines[at + 2])
        if len(item) > MAX_ITEM:
            item, wrapped = item[:MAX_ITEM].rsplit(" ", 1)[0].rstrip(" ,;:"), True
        count = next((int(m.group(1)) for x in lines if (m := _COUNT.search(x))), 1)
        more = f" (+{count - 1})" if count > 1 else ""
        return f"{item}{'…' if wrapped else ''}{more}"
    return ""


def _subject(lines: list[str]) -> str:
    if named := _labelled(lines, _SUBJECT) or _item(lines):
        return named
    for patterns in (_TITLES, _FEES):
        title = re.compile(rf"(?:{'|'.join(patterns)})(?=[^\W\d_])", re.IGNORECASE)
        # Without the number of the bill, and without the sum of a fee line.
        values = [
            _name(_NUMBER_OF_BILL.sub("", re.sub(r"(?i)^datos de la ", "", line.split(":")[0])))
            for line in lines
            if title.match(line)
        ]
        if any(values):
            return _only(values)
    return ""


def find(result: object) -> Bill | None:
    """The bill in what ``files_read`` returned, or None."""
    if not isinstance(result, dict) or result.get("format") not in DOCUMENT_FORMATS:
        return None
    text = result.get("text")
    bill = from_text(text) if isinstance(text, str) else None
    unread = result.get("unread_pages")
    return replace(bill, unread=unread) if bill and isinstance(unread, int) else bill


# A bare "Разом" or "Razem" is the whole label of its line; "Разом без ПДВ" is not.
_BARE_TOTAL = re.compile(r"^\W*(?:разом|razem)\W*$", re.IGNORECASE)


def _bare(lines: list[str]) -> list[str]:
    """The sums of lines labelled only "Разом" or "Razem", without one before tax."""
    found: dict[str, str] = {}
    for at, line in enumerate(lines):
        label, colon, rest = line.partition(":")
        if not colon:
            parts = re.split(r"\s+[\-–—]\s+|\s+(?=[\d€$£₴])", line, maxsplit=1)
            if len(parts) == 2:
                label, rest = parts
            elif at + 1 < len(lines):
                label, rest = line, lines[at + 1]
            else:
                continue
        if not _BARE_TOTAL.match(label):
            continue
        hits = _MONEY.findall(rest)
        if hits and (len(hits) == 1 or _MONEY.fullmatch(rest.strip())):
            value = " ".join(hits[0].split())
            found[re.sub(r"\D", "", value)] = value
    if len(found) > 1:
        # Two different sums under the same bare label: not chosen between.
        return list(found.values())
    sums = [_amount(m) for line in lines for m in _MONEY.findall(line)]
    return [
        v for v in found.values() if not any(_amount(v) < s <= _amount(v) * _MAX_TAX for s in sums)
    ]


def _plausible(date: str) -> bool:
    """Whether a numeric date has a day and a month that can exist."""
    parts = re.findall(r"\d+", date)
    if len(parts) != 3:
        return False
    nums = [int(p) for p in parts]
    day, month = (nums[2], nums[1]) if len(parts[0]) == 4 else (nums[0], nums[1])
    days = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    return 1 <= month <= 12 and 1 <= day <= days[month - 1]


def _due_hits(text: str, whole: bool = False) -> list[str]:
    """The due dates or relative terms in ``text``; ``whole``: ``text`` is a whole line."""
    if hits := _DATE.findall(text):
        return hits
    spaced = [m for m in _DATE_SPACED.findall(text) if _plausible(m)]
    if spaced:
        return spaced
    relative = _RELATIVE.findall(text)
    if whole and relative and not _RELATIVE.fullmatch(text.strip(" .:")):
        return []
    return relative


def _relative_hits(text: str, whole: bool = False) -> list[str]:
    """The relative terms in ``text``, unless ``text`` also has a calendar date."""
    if _DATE.search(text) or any(_plausible(m) for m in _DATE_SPACED.findall(text)):
        return []
    relative = _RELATIVE.findall(text)
    if whole and relative and not _RELATIVE.fullmatch(text.strip(" .:")):
        return []
    return relative


def _due_values(lines: list[str]) -> list[str]:
    """The different due dates or relative terms the lines about the due date give."""
    found: dict[str, str] = {}
    for at, line in enumerate(lines):
        low = line.lower()
        ends = [low.rfind(cue) + len(cue) for cue in _DUE if cue in low]
        relative_line = bool(_PAY_WORDS.search(low))
        if not ends and not relative_line:
            continue
        if ends:
            hits = _due_hits(line[min(ends) :]) or _due_hits(line)
            if not hits and at + 1 < len(lines):
                hits = _due_hits(lines[at + 1], whole=True)
        else:
            # Without the words of a due date, only a relative term is read, and
            # only on a line that speaks of paying: not an issue or payment date.
            hits = _relative_hits(line) if relative_line else []
            if not hits and relative_line and at + 1 < len(lines):
                hits = _relative_hits(lines[at + 1], whole=True)
        # A relative term is a deadline only on a line that speaks of paying.
        hits = [
            h
            for h in hits
            if _DATE.search(h)
            or _DATE_SPACED.fullmatch(h)
            or relative_line
            or any(cue in low for cue in _DUE)
        ]
        if hits:
            value = " ".join(hits[0].split())
            key = re.sub(r"\D", "", value) if re.search(r"\d", value) else value.lower()
            found[key] = value
    return list(found.values())


def from_text(text: str) -> Bill | None:
    """The bill in a text, or None."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # Sums that disagree leave the total out; the loose words do not settle them.
    totals = _values(lines, _TOTAL, _MONEY) or _loose(lines) or _bare(lines)
    total = totals[0] if len(totals) == 1 else ""
    dues = _due_values(lines)
    due = dues[0] if len(dues) == 1 else ""
    if not (total or due):
        return None
    return Bill(total, due, _sender(lines), _subject(lines))


def block(bills: list[Bill], lang: str = "en") -> str:
    """The fixed lines to add after the answer; empty when there is no bill."""
    if not bills:
        return ""
    heading, sender, subject, unknown, total, due, check = WORDS.get(lang, WORDS["en"])
    lines = []
    for bill in bills:
        lines += [
            f"{heading}:",
            f"{sender}: {bill.sender or unknown}",
            f"{subject}: {bill.subject or unknown}",
            f"{total}: {bill.total or unknown}",
            f"{due}: {bill.due or unknown}",
        ]
        if bill.unread:
            lines.append(f"{UNREAD.get(lang, UNREAD['en'])}: {bill.unread}")
    return "\n\n" + "\n".join([*lines, check])
