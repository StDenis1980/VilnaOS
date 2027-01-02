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
import unicodedata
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
UNCLEAR = {
    "uk": "Фото нечітке, цифри можуть бути хибні: краще перезніміть",
    "en": "The photo is blurred and the figures may be wrong: better take it again",
    "es": "La foto está borrosa y las cifras pueden estar mal: mejor repítala",
    "pl": "Zdjęcie jest nieostre i liczby mogą być błędne: lepiej zrób je ponownie",
    "de": "Das Foto ist unscharf, die Zahlen können falsch sein: besser neu aufnehmen",
    "fr": "La photo est floue et les chiffres peuvent être faux : mieux vaut la refaire",
    "it": "La foto è sfocata e le cifre possono essere errate: meglio rifarla",
    "ro": "Fotografia este neclară și cifrele pot fi greșite: mai bine refaceți-o",
    "cs": "Fotka je neostrá a čísla mohou být chybná: raději ji vyfoťte znovu",
    "lt": "Nuotrauka neryški, skaičiai gali būti klaidingi: geriau nufotografuokite iš naujo",
    "ca": "La foto està borrosa i les xifres poden ser errònies: millor torneu-la a fer",
    "ca@valencia": "La foto està borrosa i les xifres poden ser errònies: millor torneu-la a fer",
    "gl": "A foto está borrosa e as cifras poden estar mal: mellor repítaa",
    "eu": "Argazkia lausoa da eta zifrak oker egon daitezke: hobe berriro ateratzea",
    "pt": "A fotografia está desfocada e os números podem estar errados: é melhor repeti-la",
}  # fmt: skip

UNCERTAIN_TOTAL = {
    "uk": "підсумок непевний",
    "en": "the total is uncertain",
    "es": "el total es incierto",
    "pl": "suma jest niepewna",
    "de": "der Gesamtbetrag ist unsicher",
    "fr": "le total est incertain",
    "it": "il totale è incerto",
    "ro": "totalul este incert",
    "cs": "celková částka je nejistá",
    "lt": "bendra suma neaiški",
    "ca": "el total és incert",
    "ca@valencia": "el total és incert",
    "gl": "o total é incerto",
    "eu": "guztirakoa ez da ziurra",
    "pt": "o total é incerto",
}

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
    unclear: bool = False  # a blurred photo: the figures may be wrong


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


# --- D323: damaged total lines -------------------------------------------------
# OCR of a skewed photo misreads letters and digits (O/0, l/1, S/5, B/8), breaks
# spacing or accents. A total line that is there but cannot be read must not
# let a sum before tax ("IMPORTE TOTAL", a bare "Разом") stand for the total.
_OCR_FOLD = str.maketrans({
    "0": "o", "1": "l", "|": "l", "!": "l", "5": "s", "8": "b", "2": "z", "6": "b",
    "4": "a", "3": "e", "7": "t", "9": "g", "$": "s", "ú": "u", ">": "»",
})  # fmt: skip
# Lines that look like a total label but name the sum before tax or something else.
_NOT_TOTAL = (
    "importe total",
    "base imponible",
    "base imposable",
    "razem netto",
    "wartość netto",
    "total neto",
    "subtotal",
    "sub total",
    "net amount",
    "total excl",
    "total sin iva",
)  # fmt: skip
_LATIN_TO_CYRILLIC = str.maketrans({
    "a": "а", "b": "в", "c": "с", "e": "е", "h": "н", "i": "і", "k": "к",
    "m": "м", "o": "о", "p": "р", "t": "т", "x": "х", "y": "у",
})  # fmt: skip
_DAMAGED_MIN = 8  # shorter cues ("mokėti", "de plată") are not guessed at


def _fold_label(text: str) -> str:
    """Lower case, accents dropped, OCR look-alikes folded, spaces collapsed."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    # "|" between spaces is a table border, not a misread "l".
    text = re.sub(r"(?:(?<=\s)|^)\|(?=\s|$)", " ", text)
    text = text.translate(_OCR_FOLD)
    # Latin letters that look like Cyrillic ones, as OCR reads them on a skewed photo.
    if any("\u0400" <= c <= "\u04ff" for c in text):
        text = text.translate(_LATIN_TO_CYRILLIC)
    return " ".join(text.split())


def _within(a: str, b: str, limit: int) -> bool:
    """Whether at most ``limit`` edits turn ``a`` into ``b``."""
    if abs(len(a) - len(b)) > limit:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:  # later rows are never smaller
            return False
        prev = cur
    return prev[-1] <= limit


def _form(text: str) -> tuple[str, str]:
    """``text`` folded, with and without spaces."""
    folded = _fold_label(text)
    return folded, folded.replace(" ", "")


def _near(segment: tuple[str, str], cue: tuple[str, str]) -> bool:
    """Whether ``segment`` is ``cue`` with OCR damage (spacing, look-alikes, one edit)."""
    (seg, seg_tight), (c, c_tight) = segment, cue
    if seg_tight == c_tight:
        return True
    limit = 1 if len(c) < 16 else 2
    return _within(seg, c, limit) or _within(seg_tight, c_tight, limit)


def _cues_by_width() -> dict[int, list[tuple[str, str]]]:
    """For a segment of so many words, the total words it is compared with."""
    widths: dict[int, list[tuple[str, str]]] = {}
    for cue in _TOTAL:
        if len(cue) < _DAMAGED_MIN:
            continue
        n = len(cue.split())
        form = _form(cue)
        for width in {max(1, n - 1), n, n + 1}:
            widths.setdefault(width, []).append(form)
    return widths


_DAMAGED_CUES = _cues_by_width()
_NOT_TOTAL_FORMS = tuple(map(_form, _NOT_TOTAL))


def _damaged_total_lines(lines: list[str]) -> list[int]:
    """Indexes of lines that carry a damaged, unreadable label of the total."""
    # A long line repeats its words: each segment is compared only once.
    seen: dict[tuple[int, str], bool] = {}

    def damaged(width: int, segment: str) -> bool:
        key = (width, segment)
        if key not in seen:
            form = _form(segment)
            # A label of the sum before tax is not a damaged total label.
            seen[key] = any(_near(form, cue) for cue in _DAMAGED_CUES[width]) and not any(
                _near(form, other) for other in _NOT_TOTAL_FORMS
            )
        return seen[key]

    found = []
    for at, line in enumerate(lines):
        low = line.lower()
        if any(cue in low for cue in _TOTAL):
            continue
        words = _fold_label(line).split()
        segments = (
            (width, " ".join(words[i : i + width]).strip(":;.,|«»\"'()"))
            for width in _DAMAGED_CUES
            for i in range(len(words) - width + 1)
        )
        if any(segment and damaged(width, segment) for width, segment in segments):
            found.append(at)
    return found


# A sum with a letter where a digit should be: "l2 000,00", "48,4O", "1,O29.99".
_OCR_DIGITS = "0-9OoОоIlІі|SsЗзБбBbGgЧчZzAa"
_DAMAGED_SUM = re.compile(
    rf"(?<![\w])[{_OCR_DIGITS}][{_OCR_DIGITS} \u00a0\u202f.,]*[.,][{_OCR_DIGITS}]{{1,2}}(?![\w])"
)


def _damaged_sum(text: str) -> bool:
    """Whether ``text`` has an amount-like token with a letter among its digits."""
    for m in _DAMAGED_SUM.finditer(text):
        token = m.group()
        if any(c.isalpha() or c == "|" for c in token) and any(c.isdigit() for c in token):
            return True
    return False


def _ocr_piece(token: str) -> bool:
    """A token that mixes digits with letters: a piece of a misread amount."""
    return any(c.isdigit() for c in token) and any(c.isalpha() or c == "|" for c in token)


def _clean_money(text: str) -> list[str]:
    """The sums in ``text`` that are not cut out of a damaged amount."""
    hits = []
    for m in _MONEY.finditer(text):
        before = text[: m.start()].rstrip()
        after = text[m.end() :]
        # "l2 000,00": a misread piece of the number right before it.
        if before and _ocr_piece(before.rsplit(maxsplit=1)[-1].strip(":;,(")):
            continue
        # "l 040,00": a misread "1" standing apart from the rest of the number.
        if before and before[-1] in "lI|ОоO" and (len(before) == 1 or not before[-2].isalnum()):
            continue
        if before and before[-1] in "|":
            continue
        # "EUR 1,O29.99": the match stops before the misread part.
        if re.match(r"[.,]\d*[A-Za-zОоІі|]\w*\d|[.,][A-Za-zОоІі|]\w*\d", after):
            continue
        if re.match(r"[ \u00a0\u202f]\S*\d", after) and _ocr_piece(after.split(maxsplit=1)[0]):
            continue
        hits.append(m.group())
    return hits


def _amount(value: str) -> float:
    number = _MONEY_DIGITS.search(value).group()
    digits = re.sub(r"\D", "", number)
    decimals = re.search(r"[.,](\d{1,2})$", number)
    return int(digits) / 10 ** (len(decimals.group(1)) if decimals else 0)


def _loose(lines: list[str]) -> list[str]:
    """The sums of the loose words, without one that may be the sum before tax."""
    found = _values(lines, _TOTAL_LOOSE, _MONEY)
    # A misread sum ("l 040,00") is not shown as a part of itself.
    if any(_damaged_sum(line) for line in lines if any(c in line.lower() for c in _TOTAL_LOOSE)):
        clean = {m for line in lines for m in _clean_money(line)}
        found = [v for v in found if not _damaged_sum(v) and v in clean]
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
    if bill is None:
        return None
    unread = result.get("unread_pages")
    if isinstance(unread, int):
        bill = replace(bill, unread=unread)
    return replace(bill, unclear=True) if result.get("unclear") is True else bill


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
        hits = _clean_money(rest)
        if not hits and _damaged_sum(rest):
            # "Разом: l0 000,00": the sum is misread, so it is not a total.
            return ["", ""]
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


def _total_lines(lines: list[str]) -> tuple[list[str], bool]:
    """(different clean sums on the lines with the total words, whether one is damaged).

    A line with the total words whose sum is missing or misread ("48,4O €",
    "l2 000,00 грн") is damaged: its total is not known.
    """
    found: dict[str, str] = {}
    damaged = False
    for at, line in enumerate(lines):
        low = line.lower()
        ends = [low.rfind(cue) + len(cue) for cue in _TOTAL if cue in low]
        if not ends:
            continue
        # After the words; else earlier on the line; else alone on the next one.
        spots = [line[min(ends) :], line]
        hits: list[str] = []
        for spot in spots:
            hits = _clean_money(spot)
            if hits or _damaged_sum(spot):
                if not hits:
                    damaged = True
                break
        if not hits and at + 1 < len(lines):
            nxt = lines[at + 1]
            if _MONEY.fullmatch(nxt) and _clean_money(nxt):
                hits = [nxt]
            elif _damaged_sum(nxt) and not _MONEY.search(nxt):
                damaged = True
        if hits:
            value = " ".join(hits[0].split())
            found[re.sub(r"\D", "", value)] = value
    return list(found.values()), damaged


# --- D350: a fallback sum that the bill shows to be before tax -----------------
# The fallback labels ("IMPORTE TOTAL", a bare "Разом" or "Razem") are the sum
# before tax on many bills. The larger-sum check misses that when the total
# with tax is lost or misread, or only the tax itself is printed. Such a sum is
# not shown when the bill names a tax that is added, or a sum with the tax.
_TAX_WORDS = re.compile(
    r"(?<![^\W\d_])(?:пдв|податок на додану вартість|vat|iva|mwst|mehrwertsteuer|ust|tva|dph|pvm"
    r"|btw|moms|igic|gst|кдв)(?![^\W\d_])",
    re.IGNORECASE,
)
# The tax is part of the sum, or there is none: the sum stays the total.
_TAX_INCLUDED = re.compile(
    r"у\s+т(?:ому|\.)?\s*(?:числі|ч\.?)|в\s+т(?:ому|\.)?\s*(?:числі|ч\.?)|incl|w\s+tym|wliczon"
    r"|incluido|inclos|inkluzive|compresa|inclus|įskaitant|bez\s+пдв|без\s+пдв|звільн|zwoln"
    r"|exempt|exent|sin\s+iva|reverse\s+charge|no\s+vat|ohne\s+mwst|не\s+є\s+платником"
    r"|не\s+платник|nie\s+jest\s+podatnikiem",
    re.IGNORECASE,
)
# A label of the sum with the tax, which is not one of the total words.
_WITH_TAX = re.compile(
    r"(?<!без\s)(?<!bez\s)(?:(?:із|зі|з)\s+пдв|(?:із|зі|з)\s+податк\w*|brutto|incl\w*\.?\s+(?:of\s+)?vat"
    r"|vat\s+incl|including\s+vat|iva\s+incl|con\s+iva|inkl\w*\.?\s+(?:der\s+)?mwst"
    r"|ttc|con\s+iva)",
    re.IGNORECASE,
)
_INCLUDED_MARK = re.compile(
    r"incluid|included|inclos|wliczon|(?:iva|vat|mwst|tva)\s+incl|у\s+тому\s+числі|в\s+тому\s+числі",
    re.IGNORECASE,
)
# Latin tax words with a Cyrillic look-alike or a "1" for "I": "VАT", "1VA".
_CYRILLIC_TO_LATIN = str.maketrans({v: k for k, v in _LATIN_TO_CYRILLIC.items()})
_LATIN_TAX = ("vat", "iva", "mwst", "tva", "igic", "gst")


def _latin_tax_word(line: str) -> bool:
    """Whether ``line`` has a Latin tax word that OCR wrote with look-alikes."""
    text = _fold_label(line).translate(_CYRILLIC_TO_LATIN).replace("l", "i")
    words = re.findall(r"[a-z]+", text)
    return any(word in _LATIN_TAX for word in words)


_ZERO_SUM = re.compile(r"^\W*[-−]?\s*0+(?:[.,]0+)?\W*(?:" + _CURRENCY + r")?\W*$", re.IGNORECASE)


def _tax_added(lines: list[str]) -> bool:
    """Whether a line shows a tax that is added to the sum before it."""
    for at, line in enumerate(lines):
        folded = _fold_label(line)
        if not (_TAX_WORDS.search(line) or _TAX_WORDS.search(folded) or _latin_tax_word(line)):
            continue
        if _TAX_INCLUDED.search(line) or _TAX_INCLUDED.search(folded):
            continue
        # The tax amount: on the same line, else alone on the next one.
        sums = _MONEY.findall(line)
        spots = [line]
        if not sums and at + 1 < len(lines) and _MONEY.fullmatch(lines[at + 1]):
            sums, spots = [lines[at + 1]], [lines[at + 1]]
        if (
            sums
            and all(_ZERO_SUM.match(s) for s in sums)
            and not any(_damaged_sum(s) for s in spots)
        ):
            continue  # a tax of zero is not added
        if sums or any(_damaged_sum(s) for s in spots):
            return True
        # "ПДВ 20%": a rate without an amount still says that a tax is added.
        if re.search(r"\d+\s*%", line):
            return True
    return False


def _sum_with_tax_named(lines: list[str]) -> bool:
    """Whether a line names the sum with the tax, read or not."""
    for line in lines:
        for text in (line, _fold_label(line)):
            # "IVA incluido": the tax is part of the sum.
            if _INCLUDED_MARK.search(text):
                continue
            for m in _WITH_TAX.finditer(text):
                # A few characters are enough to see "без" or "bez" before it.
                before = text[max(0, m.start() - 16) : m.start()].lower()
                if before.rstrip().endswith(("без", "bez")) or before.endswith(("бе", "be")):
                    continue  # "без ПДВ": no tax, not a sum with the tax
                # A column title "Wartość brutto", not a sum.
                if _COLUMN_TITLES.search(line) and not _MONEY.search(line):
                    break
                return True
    return False


# "W tym VAT", "у тому числі ПДВ": the tax is part of the sum next to it.
# The title row of a table of goods: "Wartość brutto" there is a column, not a sum.
_COLUMN_TITLES = re.compile(
    r"\b(?:nazwa|ilo\w*|ilość|quantity|qty|description|descripci\w*|bezeichnung|найменуван\w*"
    r"|кількість|назва|cantidad|quantit\w*)\b",
    re.IGNORECASE,
)
_TAX_INSIDE = re.compile(
    r"w\s+tym\s+vat|у\s+т(?:ому|\.)\s*(?:числі|ч\.?)\s*пдв|в\s+т(?:ому|\.)\s*(?:числі|ч\.?)\s*пдв"
    r"|пдв\s+у\s+тому\s+числі|including\s+vat\s+of|vat\s+included|iva\s+incluid",
    re.IGNORECASE,
)


def _tax_inside(lines: list[str]) -> bool:
    """Whether a line says that the tax is part of the sum ("W tym VAT")."""
    return any(_TAX_INSIDE.search(line) or _TAX_INSIDE.search(_fold_label(line)) for line in lines)


def _fallback_before_tax(lines: list[str], totals: list[str]) -> bool:
    """Whether a fallback total may be the sum before tax."""
    if not totals:
        return False
    if _sum_with_tax_named(lines):
        return True
    return _tax_added(lines) and not _tax_inside(lines)


# --- D381: a total that is still uncertain ------------------------------------
# The shown sum itself is named as a sum before tax.
_PRETAX_STRICT = re.compile(
    r"(?<!\w)(?:excl(?:uding|usive)?\.?\s+(?:of\s+)?(?:vat|tax(?:es)?)"
    r"|before\s+(?:vat|tax(?:es)?)|plus\s+(?:vat|tax(?:es)?)|плюс\s+пдв|más\s+iva"
    r"|netto|нето|нетто|neto|net|ohne\s+(?:mwst|steuer)|hors\s+taxes?"
    r"|antes\s+de\s+iva|iva\s+esclusa|esclusa\s+iva)(?!\w)",
    re.IGNORECASE,
)
_PRETAX_WITHOUT = re.compile(
    r"(?<!\w)(?:без\s+(?:пдв|податку|податків)|sin\s+(?:iva|impuestos)|bez\s+(?:vat|podatku)"
    r"|without\s+(?:vat|tax(?:es)?)|sem\s+iva)(?!\w)",
    re.IGNORECASE,
)
_PLUS_TAX = re.compile(r"[\s(,]*[+]\s*(?:vat|iva|пдв)(?!\w)", re.IGNORECASE)
_MASKS = "?\ufffd■□"
_UA_SUMMARY_WORD = re.compile(r"^[\s|┃]*([^\s:|=–—]+)(.*)$", re.DOTALL)
_SUMMARY_SEPARATOR = re.compile(r"^\s*(?:[:|=–—-]|$)")


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _summary_rest(line: str) -> str | None:
    """What follows a Ukrainian summary label ("Всього", "Усього"), else None."""
    m = _UA_SUMMARY_WORD.match(line)
    if not m:
        return None
    word, rest = m.groups()
    if not 5 <= len(word) <= 7:
        return None
    folded = _fold_label(word)
    low = _fold_label(rest)
    has_sum_words = "на суму" in low
    exact = folded in ("всього", "усього")
    near = (
        not exact
        and (has_sum_words or rest.lstrip().startswith(":"))
        and folded.startswith(("в", "у"))
        and (_within(folded, "всього", 1) or _within(folded, "усього", 1))
    )
    if not (exact or near):
        return None
    if not has_sum_words and any(cue in low for cue in _TOTAL):
        return None  # "Всього до сплати" is read as a total line itself
    stripped = rest.lstrip()
    starts_amount = bool(stripped) and (
        stripped[0].isdigit()
        or stripped[0] in _MASKS + "€$£₴"
        or _ocr_piece(stripped.split(maxsplit=1)[0])
    )
    if _SUMMARY_SEPARATOR.match(rest) or has_sum_words or starts_amount:
        return rest
    return None


def _summary_contradicts(lines: list[str], total: str, fallback: bool) -> bool:
    for at, line in enumerate(lines):
        rest = _summary_rest(line)
        if rest is None:
            continue
        count = re.search(r"на\s+суму", rest, re.IGNORECASE)
        if count:
            rest = rest[count.end() :]  # the item count before it is not an amount
        hits = _clean_money(rest)
        if not hits and not rest.strip(" \t:|=–—-") and at + 1 < len(lines):
            nxt = lines[at + 1]
            if _MONEY.fullmatch(nxt) or _damaged_sum(nxt) or any(c in _MASKS for c in nxt):
                rest = nxt
                hits = _clean_money(nxt)
        bad = _damaged_sum(rest) or any(c in _MASKS for c in rest)
        if fallback:
            if bad or not hits or _digits(hits[0]) != _digits(total):
                return True
        elif count and (bad or not hits):
            # Another final line of the invoice is unreadable.
            return True
    return False


def _bare_rest(line: str) -> str | None:
    label, colon, rest = line.partition(":")
    if not colon:
        parts = re.split(r"\s+[\-–—]\s+|\s+(?=[\d€$£₴])", line, maxsplit=1)
        if len(parts) == 2:
            label, rest = parts
        else:
            rest = ""
    return rest if _BARE_TOTAL.match(label) else None


def _amount_occurrences(lines: list[str], total: str) -> list[tuple[str, str, str]]:
    """(before, amount, after) for each total line that gives the shown total."""
    found: list[tuple[str, str, str]] = []
    cues = (*_TOTAL, *_TOTAL_LOOSE)
    same = _digits(total)
    for at, line in enumerate(lines):
        low = line.lower()
        present = [cue for cue in cues if cue in low]
        bare = _bare_rest(line)
        nxt = lines[at + 1] if at + 1 < len(lines) else ""
        if present:
            start = min(min(low.rfind(cue) + len(cue) for cue in present), len(line))
            area = line[start:]
            if not any(_digits(m.group()) == same for m in _MONEY.finditer(area)):
                if _MONEY.fullmatch(nxt) and _digits(nxt) == same:
                    found.append((area + " ", nxt, ""))
                    continue
                for m in _MONEY.finditer(line[:start]):
                    if _digits(m.group()) == same:
                        label_at = min(low.find(cue) for cue in present)
                        between = line[m.end() : label_at].strip(" \t(,:–—-")
                        found.append(("", m.group(), area))
                        if _PRETAX_STRICT.fullmatch(between) or _PRETAX_WITHOUT.fullmatch(between):
                            found.append(("", m.group(), " " + between))
                continue
        elif bare is not None:
            area = bare if bare.strip() else nxt
        else:
            continue
        for m in _MONEY.finditer(area):
            if _digits(m.group()) == same:
                found.append((area[: m.start()], m.group(), area[m.end() :]))
                break
    return found


def _qualifier(pattern: re.Pattern[str], before: str, after: str) -> bool:
    trim = " \t(,:–—-"
    pre = pattern.match(before.lstrip(trim))
    if pre:
        tail = before.lstrip(trim)[pre.end() :].strip(" \t),:–—-")
        if not tail or re.fullmatch(rf"{_CURRENCY}\s?[-−]?", tail, re.IGNORECASE):
            return True
    end = after.lstrip()
    if end.startswith(("(", ",")):
        end = end[1:].lstrip()
    return pattern.match(end) is not None


def _masked(before: str, after: str) -> bool:
    """Whether a mask stands right next to the amount, as an unread digit does."""
    if after and after[0] in _MASKS:
        return True
    prev = before.rstrip()
    if not prev or prev[-1] not in _MASKS:
        return False
    if prev == "?" and before != prev:
        return False  # "Total due? 120.00 EUR": punctuation of the label
    token = prev.split()[-1]
    if before == prev:
        return True  # attached to the amount
    return all(c in _MASKS for c in token) or any(c.isdigit() or c in "€$£₴" for c in token)


def _uncertain(lines: list[str], total: str, fallback: bool, damaged: bool) -> bool:
    if not total:
        return False
    if damaged and not fallback:
        return True
    signs: set[bool] = set()
    for before, money, after in _amount_occurrences(lines, total):
        if _masked(before, after) or _PLUS_TAX.match(after):
            return True
        signs.add(money.lstrip().startswith(("-", "−")))
        if _qualifier(_PRETAX_STRICT, before, after):
            return True
        if _qualifier(_PRETAX_WITHOUT, before, after):
            # "Без ПДВ" alone may mean an exempt seller; another tax says otherwise.
            others = []
            for line in lines:
                rest = _PRETAX_WITHOUT.sub(" ", line)
                if rest == line or _TAX_WORDS.search(rest):
                    others.append(rest)
            if _tax_added(others) or _sum_with_tax_named(lines):
                return True
    if len(signs) > 1:
        return True
    return _summary_contradicts(lines, total, fallback)


# A very long run of spaces makes some patterns slow; a few say as much.
_LONG_GAP = re.compile(r"(\s{8})\s+")


def from_text(text: str) -> Bill | None:
    """The bill in a text, or None."""
    lines = [_LONG_GAP.sub(r"\1", line.strip()) for line in text.splitlines() if line.strip()]
    # Sums that disagree leave the total out; the loose words do not settle them.
    totals, damaged = _total_lines(lines)
    primary = bool(totals)
    labelled = any(cue in line.lower() for line in lines for cue in _TOTAL)
    if not totals and (damaged or labelled or _damaged_total_lines(lines)):
        # The total line is there, but damaged or unread: not a sum before tax.
        totals = []
    elif not totals:
        totals = _loose(lines) or _bare(lines)
        if _fallback_before_tax(lines, totals):
            # The bill shows a tax added or a sum with the tax: not this sum.
            totals = []
    fallback = not primary
    total = totals[0] if len(totals) == 1 else ""
    if total and _uncertain(lines, total, fallback, damaged):
        total = ""
    dues = _due_values(lines)
    due = dues[0] if len(dues) == 1 else ""
    if not (total or due):
        return None
    return Bill(total, due, _sender(lines), _subject(lines))


def _unknown_total(lang: str, unknown: str) -> str:
    note = UNCERTAIN_TOTAL.get(lang, UNCERTAIN_TOTAL["en"])
    return f"{unknown} ({note})"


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
            f"{total}: {bill.total or _unknown_total(lang, unknown)}",
            f"{due}: {bill.due or unknown}",
        ]
        if bill.unread:
            lines.append(f"{UNREAD.get(lang, UNREAD['en'])}: {bill.unread}")
        if bill.unclear:
            lines.append(UNCLEAR.get(lang, UNCLEAR["en"]))
    return "\n\n" + "\n".join([*lines, check])
