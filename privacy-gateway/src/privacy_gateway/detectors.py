# SPDX-License-Identifier: Apache-2.0
"""Rules that find personal and secret data in text.

Every rule returns spans ``(start, end)`` of the value to hide, never the label
around it: in ``Email: a@b.eu`` only ``a@b.eu`` is hidden, so the model still
sees what kind of value was there.

The rules are regular expressions plus checksums where a format has one
(payment cards, IBAN, the Ukrainian taxpayer number, the personal and tax
numbers of the EU countries in ADR 0009), which keeps false alarms down. They
do not find names or places in free text: that needs a language model on the
device and comes later. Until then a name is hidden only when it
is labelled (``Ім'я: ...``, ``Name: ...``).
"""

from __future__ import annotations

import bisect
import ipaddress
import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum

from privacy_gateway.limits import active_limit, check_text


class Kind(StrEnum):
    """What a value is. The name is shown to the model in the placeholder."""

    SECRET = "SECRET"
    EMAIL = "EMAIL"
    IBAN = "IBAN"
    CARD = "CARD"
    TAX_ID = "TAX_ID"
    NATIONAL_ID = "NATIONAL_ID"
    PASSPORT = "PASSPORT"
    PHONE = "PHONE"
    IP = "IP"
    PROFILE = "PROFILE"
    NAME = "NAME"
    BIRTH_DATE = "BIRTH_DATE"
    ADDRESS = "ADDRESS"


Span = tuple[int, int]


@dataclass(frozen=True)
class Finding:
    kind: Kind
    start: int
    end: int
    value: str


# Visually identical Cyrillic letters used to disguise Latin-script identifiers
# (for example Cyrillic "Х" U+0425 in a Spanish NIE "Х1234567L").
_CYRILLIC_TO_LATIN = str.maketrans(
    "\u0410\u0412\u0421\u0415\u041d\u0406\u041a\u041c\u041e\u0420\u0422\u0425\u0423"
    "\u0430\u0441\u0435\u0456\u043e\u0440\u0445\u0443",
    "ABCEHIKMOPTXYaceiopxy",
)
_CYR_LATIN_UPPER = "\u0410\u0412\u0421\u0415\u041d\u0406\u041a\u041c\u041e\u0420\u0422\u0425\u0423"
_CYR_LATIN_ALL = _CYR_LATIN_UPPER + "\u0430\u0441\u0435\u0456\u043e\u0440\u0445\u0443"


def _latin_homoglyphs(s: str) -> str:
    """Fold Cyrillic homoglyphs of Latin letters to ASCII for Latin-script ID checks."""
    return s if s.isascii() else s.translate(_CYRILLIC_TO_LATIN)


# --- contacts -----------------------------------------------------------------

EMAIL_RE = re.compile(
    r"(?<![\w.+%-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)

# A phone does not run across a line break: one per line is two numbers.
# A "+" starts a number even right after a word ("tel+380 ..."); without it the
# number must stand on its own.
PHONE_CANDIDATE_RE = re.compile(
    r"(?:(?<![\d+])\+|(?<![\w+])(?:00)?)(?:\(?\d{1,4}\)?(?:[^\S\n]|[.\-])*){3,6}\d{2,4}"
    r"(?![\d_])"
)
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{2,4}")
# A date standing on its own: "dd.dd.dd" inside a dotted phone number is the phone's groups.
_LONE_DATE_RE = re.compile(rf"(?<![\d.])(?:{DATE_RE.pattern})(?![\d.]?\d)")

# A profile link: the site and a user name, nothing after it. Longer links
# (a repository, a post) are left alone: they are usually what the user asks about.
# It starts only where a word starts and the subdomain cannot give back what it
# took: on a long run of letters the search stays linear (it was quadratic).
PROFILE_RE = re.compile(
    r"(?<![\w.-])(?:https?://)?(?:[\w-]++\.)?"
    r"(?:linkedin\.com/in|t\.me|telegram\.me|github\.com|facebook\.com|fb\.com"
    r"|instagram\.com|twitter\.com|x\.com|threads\.net|tiktok\.com|mastodon\.social)"
    r"/@?[\w.%+-]++/?+(?![\w/])",
    re.I,
)

# A full stop after the address ends the sentence; only a fifth number makes it a version.
IPV4_RE = re.compile(r"(?<!\d)(?<!\d\.)(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)")
# IPv6 addresses (full or compressed); validated via ipaddress.IPv6Address.
IPV6_RE = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Fa-f:])")

# --- identifiers and money ----------------------------------------------------

# Groups split by a space or a hyphen, in either case; a country in capitals may
# stand right after a word ("abcUA21..."), since a lower-case run there is a word.
IBAN_RE = re.compile(
    rf"(?:(?<![A-Za-z0-9])[A-Za-z{_CYR_LATIN_ALL}]{{2}}|(?<![A-Z0-9])[A-Z{_CYR_LATIN_UPPER}]{{2}})\d{{2}}"
    rf"(?:[ -]?[A-Za-z0-9{_CYR_LATIN_ALL}]{{4}}){{2,7}}(?:[ -]?[A-Za-z0-9{_CYR_LATIN_ALL}]{{1,4}})?"
)
# Digits split by a space, a hyphen, a tab or two spaces, or in dotted groups of four.
CARD_RE = re.compile(
    r"(?<![\d-])\d(?:(?:[ \t-]| {2})?\d){12,18}(?![\d-])"
    r"|(?<![\d.])\d{4}(?:\.\d{4}){2}\.\d{4}(?:\.\d{3,4})?(?![\d.]?\d)"
)
TAX_ID_RE = re.compile(r"(?<!\d)\d{10}(?!\d)")
# Ukrainian passport book: two Cyrillic capitals and six digits.
PASSPORT_RE = re.compile(r"(?<![\w])[А-ЯІЇЄҐ]{2} ?\d{6}(?!\d)")

# --- secrets ------------------------------------------------------------------

SECRET_RES = (
    # The look-behinds start a key only where a run of key characters starts, so a
    # long run of "sk-sk-sk-" is read once, not once per "sk-".
    re.compile(r"(?<![\w-])(?i:sk)-(?:(?i:proj|ant)-)?[A-Za-z0-9_-]{20,}"),  # OpenAI, Anthropic
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),  # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # AWS access key id
    re.compile(r"(?<![\w-])xox[abprs]-[A-Za-z0-9-]{10,}"),  # Slack
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),  # Google API key
    # In any case, after any run of spaces: the key alone is hidden.
    re.compile(r"(?<![\w-])(?i:bearer)[ \t]++(?P<value>[A-Za-z0-9._~+/-]{20,}=*)"),
    re.compile(r"(?<![\w-])glpat-[A-Za-z0-9_-]{20,}"),  # GitLab personal token
    # A JSON web token on its own: three parts, the first two of them JSON objects.
    re.compile(r"(?<![\w-])eyJ[A-Za-z0-9_-]{8,}+\.eyJ[A-Za-z0-9_-]{4,}+\.[A-Za-z0-9_-]{8,}"),
    # The password written inside an address, before the host name.
    re.compile(r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*+://[^\s/:@]*+:(?P<value>[^\s/]+)@"),
)
# NAME=value in a shell or a .env file; the name says whether the value is secret.
ENV_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?P<name>[A-Z][A-Z0-9_]*+)=[\"']?(?P<value>[^\s\"'$<][^\s\"']{5,})"
)
_ENV_SECRET_RE = re.compile(r"API_?KEY|SECRET|TOKEN|PASSWORD|PASSWD")
PEM_BEGIN_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
PEM_END_RE = re.compile(r"-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")

# --- labelled fields: ``Label: value`` on one line ------------------------------


def _labelled(labels: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:{labels})[ \t]*[:=\-–—][ \t]*"
        r"(?P<value>[^\s=][^\r\n]*?)[ \t\r]*$"
    )


NAME_LABEL_RE = _labelled(
    r"ПІБ|П\.І\.Б\.|ім.?я(?:[ \t]+(?:та|і)[ \t]+прізвище)?|прізвище|по[ \t]+батькові"
    r"|full[ \t]*name|first[ \t]*name|last[ \t]*name|surname|name"
    r"|nombre(?:[ \t]+completo)?|apellidos?|imię(?:[ \t]+i[ \t]+nazwisko)?|nazwisko"
    r"|vorname|nachname|nom(?:[ \t]+(?:et[ \t]+prénom|i[ \t]+cognoms))?|prénom"
    r"|nome(?:[ \t]+completo)?|apelido|cognome|cognoms?|nume|prenume"
    r"|jméno(?:[ \t]+a[ \t]+příjmení)?|příjmení|vardas(?:[ \t]+ir[ \t]+pavardė)?|pavardė"
    r"|izen-abizenak"
)
BIRTH_LABEL_RE = _labelled(
    r"дата[ \t]+народження|народи(?:вся|лася)|date[ \t]+of[ \t]+birth|d\.?o\.?b\.?|birthday|born"
    r"|fecha[ \t]+de[ \t]+nacimiento|f\.?[ \t]*nac\.?"
    r"|data[ \t]+de[ \t]+naixement|data[ \t]+de[ \t]+nascimento"
    r"|data[ \t]+urodzenia|geburtsdatum|geboren(?:[ \t]+am)?"
    r"|date[ \t]+de[ \t]+naissance|n[ée]e?[ \t]+le"
    r"|data[ \t]+di[ \t]+nascita|data[ \t]+na[șşs]terii"
    r"|datum[ \t]+narozen[íi]|gimimo[ \t]+data|jaiotze[- \t]+data|jaioteguna"
)
ADDRESS_LABEL_RE = _labelled(
    r"адреса(?:[ \t]+проживання|[ \t]+реєстрації)?|address|home[ \t]+address|місце[ \t]+проживання"
    r"|direcci[oó]n|domicilio|adres(?:[ \t]+zamieszkania)?|adresse|anschrift"
    r"|indirizzo|adres[ăa]|adresa|adresas|adre[çc]a|morada"
)
PASSPORT_LABEL_RE = _labelled(
    r"паспорт|passport(?:[ \t]+(?:no\.?|number))?|ID[ \t]+card|ID-картка"
    r"|pasaporte|documento[ \t]+de[ \t]+identidad"
    r"|passaport|document[ \t]+d'identitat"
    r"|passaporte|cart[ãa]o[ \t]+de[ \t]+cidad[ãa]o"
    r"|paszport|dow[óo]d[ \t]+osobisty"
    r"|reisepass|personalausweis"
    r"|passeport|carte[ \t]+(?:nationale[ \t]+)?d'identit[ée]"
    r"|passaporto|carta[ \t]+d'identit[àa]"
    r"|pa[șşs]aport|carte[ \t]+de[ \t]+identitate"
    r"|cestovn[íi][ \t]+pas|ob[čc]ansk[ýy][ \t]+pr[ůu]kaz"
    r"|pasas|asmens[ \t]+tapatyb[ėe]s[ \t]+kortel[ėe]"
)
SECRET_LABEL_RE = _labelled(
    r"пароль|password|passwd|pin|PIN-код|api[ _-]?key|token|secret"
    r"|access[ _-]?key|client[ _-]?secret|private[ _-]?key|bearer[ _-]?token"
    r"|contrase[ñn]a|clave|contrasenya|palavra-passe|senha"
    r"|has[łl]o|passwort|kennwort|mot[ \t]+de[ \t]+passe"
    r"|parola[ \t]+d'ordine|parol[ăa]|heslo|slapta[žz]odis|pasahitza"
)

# --- passwords in a sentence: ``мій пароль від пошти Kvitka-7731`` ---------------
#
# A password word, then within a few words on the same line, a token that looks
# like a password: letters with a digit or a symbol, or a PIN of digits. The
# words cover the main languages of ADR 0009. Ordinary words ("пароль від Wi-Fi
# сусіда") are left alone, so the model can still talk about passwords.

PASSWORD_WORD_RE = re.compile(
    r"(?<!\w)(?:парол\w*|пін(?:-?код\w*)?|pin(?:-?код\w*|-code)?|password\w*|passwd|passphrase"
    r"|passcode|pwd|contraseñ\w*|clave|hasł\w*|hasl\w*|passwort\w*|kennwort\w*|mot de passe"
    r"|mots de passe|parol\w*|hesl\w*|slaptažod\w*|contrasenya\w*|contrasinal\w*|pasahitz\w*"
    r"|palavras?-passe|senha\w*)(?!\w)",
    re.I,
)
PIN_WORD_RE = re.compile(r"(?i)pin|пін")
_TOKEN_RE = re.compile(r"[^\s]+")
_WRAPPERS = "\"'«»“”„‘’`()[]{}<>"
# Symbols that ordinary words and site names do not have (unlike ``Wi-Fi``, ``gov.ua``).
_PASSWORD_SYMBOLS = frozenset("!@#$%^&*_+=?~/\\|<>")
_WORDS_AFTER = 10
# A quoted password may hold spaces: «Sonyah@ 12».
_QUOTED_RE = re.compile(r"[«\"“„'‘]([^«»\"“”„'‘’\n]{4,64})[»\"”“'’]")


def _strip_token(raw: str, start: int) -> tuple[str, int]:
    """Drop quotes and brackets around a token and a full stop or comma after it."""
    left = len(raw) - len(raw.lstrip(_WRAPPERS))
    token = raw[left:].rstrip(_WRAPPERS).rstrip(".,;:?").rstrip(_WRAPPERS)
    return token, start + left


def looks_like_password(token: str, *, pin: bool = False) -> bool:
    """Letters with a digit or a symbol (``Kvitka-7731``, ``P@ss!word``), or a PIN."""
    if "://" in token or token.startswith("[") or EMAIL_RE.fullmatch(token):
        return False
    if token.isdigit():
        if not pin and re.fullmatch(r"(?:19|20)\d\d", token):
            return False  # a year
        return 4 <= len(token) <= 12
    if not 6 <= len(token) <= 64 or not any(c.isalpha() for c in token):
        return False
    return any(c.isdigit() or c in _PASSWORD_SYMBOLS for c in token)


# The account name in a home folder path: /home/<name>, /Users/<name>, C:\Users\<name>.
HOME_PATH_RE = re.compile(
    r"(?:(?<![\w.])/(?:home|Users)/|(?<!\w)[A-Za-z]:\\{1,2}Users\\{1,2})"
    r"(?!(?:Public|Shared|Default|user|username)\b)(?P<value>[^\s/\\<>\"'|:*?$%{}]{1,64})"
)


def _passwords_in_text(text: str) -> Iterator[Span]:
    for word in PASSWORD_WORD_RE.finditer(text):
        line_end = text.find("\n", word.end())
        line_end = len(text) if line_end == -1 else line_end
        pin = bool(PIN_WORD_RE.match(word.group(0)))
        for n, m in enumerate(_TOKEN_RE.finditer(text, word.end(), line_end)):
            if n >= _WORDS_AFTER:
                break
            quoted = _QUOTED_RE.match(text, m.start(), line_end)
            if (
                quoted
                and " " in quoted.group(1)
                and looks_like_password(quoted.group(1).replace(" ", ""), pin=pin)
            ):
                yield quoted.span(1)
                break
            token, start = _strip_token(m.group(0), m.start())
            is_word = PASSWORD_WORD_RE.fullmatch(token)
            if token and not is_word and looks_like_password(token, pin=pin):
                yield start, start + len(token)
                break
            if m.group(0).rstrip(_WRAPPERS)[-1:] in (".", "?", "!"):
                break  # the sentence is over


# --- checks ---------------------------------------------------------------------


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def luhn_ok(number: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch)
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def iban_ok(raw: str) -> bool:
    iban = raw.replace(" ", "").replace("-", "").upper()
    if not 15 <= len(iban) <= 34:
        return False
    moved = iban[4:] + iban[:4]
    as_digits = "".join(str(int(c, 36)) for c in moved)
    return int(as_digits) % 97 == 1


_TAX_WEIGHTS = (-1, 5, 7, 9, 4, 6, 10, 5, 7)


def tax_id_ok(number: str) -> bool:
    """Checksum of the Ukrainian taxpayer number (РНОКПП)."""
    if len(number) != 10 or not number.isdigit():
        return False
    total = sum(int(d) * w for d, w in zip(number, _TAX_WEIGHTS, strict=False))
    return total % 11 % 10 == int(number[9])


# --- national identity and tax numbers of the EU countries (ADR 0009) ----------
#
# Each format is found by its shape and kept only if its check digit (and, where
# the number holds a birth date, the date) is right. Formats that are just a run
# of digits with a weak check (Polish NIP, Czech rodné číslo without the slash)
# are taken only when labelled or written in their usual form, so ordinary
# numbers in the text are left alone.

_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
# Spain: DNI 12345678Z and NIE X1234567L (also with Cyrillic lookalike letters).
DNI_RE = re.compile(
    rf"(?<![\w])(?P<num>[XYZ\u0425\u0423]?\d{{7,8}})[- ]?"
    rf"(?P<letter>[A-Z{_CYR_LATIN_UPPER}])(?![\w])"
)


def dni_ok(num: str, letter: str) -> bool:
    if not num.isascii() or not num[1:].isdigit() or not num[:1].isalnum():
        return False
    if num[0] in "XYZ":
        if len(num) != 8:
            return False
        num = str("XYZ".index(num[0])) + num[1:]
    elif len(num) != 8:
        return False
    return _DNI_LETTERS[int(num) % 23] == letter


def _dnis(text: str) -> Iterator[Span]:
    for m in DNI_RE.finditer(text):
        num = _latin_homoglyphs(m.group("num"))
        letter = _latin_homoglyphs(m.group("letter"))
        if dni_ok(num, letter):
            yield m.span()


ELEVEN_DIGITS_RE = re.compile(r"(?<![\w+.,/-])\d{11}(?!\w)(?![.,/-]\d)")


def _date_ok(yy: int, mm: int, dd: int) -> bool:
    return 1 <= mm <= 12 and 1 <= dd <= 31 and 0 <= yy <= 99


def pesel_ok(number: str) -> bool:
    """Polish PESEL: weights 1 3 7 9, month carries the century."""
    if len(number) != 11 or not number.isascii() or not number.isdigit():
        return False
    d = [int(c) for c in number]
    weights = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
    if (10 - sum(a * w for a, w in zip(d, weights, strict=False)) % 10) % 10 != d[10]:
        return False
    month = (d[2] * 10 + d[3]) % 20
    return _date_ok(d[0] * 10 + d[1], month, d[4] * 10 + d[5])


def steuer_id_ok(number: str) -> bool:
    """German tax identification number: ISO 7064 MOD 11,10 and the digit rule."""
    if len(number) != 11 or not number.isascii() or not number.isdigit() or number[0] == "0":
        return False
    counts = sorted((number[:10].count(c) for c in set(number[:10])), reverse=True)
    if counts[0] not in (2, 3) or any(c != 1 for c in counts[1:]):
        return False
    product = 10
    for c in number[:10]:
        total = (int(c) + product) % 10 or 10
        product = total * 2 % 11
    check = 11 - product
    return (0 if check == 10 else check) == int(number[10])


def lt_personal_code_ok(number: str) -> bool:
    """Lithuanian asmens kodas (the same scheme as the Estonian isikukood)."""
    if len(number) != 11 or not number.isascii() or not number.isdigit():
        return False
    if number[0] not in "123456":
        return False
    d = [int(c) for c in number]
    if not _date_ok(d[1] * 10 + d[2], d[3] * 10 + d[4], d[5] * 10 + d[6]):
        return False
    for weights in ((1, 2, 3, 4, 5, 6, 7, 8, 9, 1), (3, 4, 5, 6, 7, 8, 9, 1, 2, 3)):
        check = sum(a * w for a, w in zip(d, weights, strict=False)) % 11
        if check != 10:
            return check == d[10]
    return d[10] == 0


def _eleven_digit_ids(text: str) -> Iterator[Span]:
    for m in ELEVEN_DIGITS_RE.finditer(text):
        n = m.group(0)
        if pesel_ok(n) or steuer_id_ok(n) or lt_personal_code_ok(n):
            yield m.span()


# Romania: CNP, 13 digits.
CNP_RE = re.compile(r"(?<![\w+.,/-])[1-9]\d{12}(?!\w)(?![.,/-]\d)")


def cnp_ok(number: str) -> bool:
    if len(number) != 13 or not number.isascii() or not number.isdigit():
        return False
    d = [int(c) for c in number]
    if not _date_ok(d[1] * 10 + d[2], d[3] * 10 + d[4], d[5] * 10 + d[6]):
        return False
    check = sum(a * int(w) for a, w in zip(d, "279146358279", strict=False)) % 11
    return (1 if check == 10 else check) == d[12]


# France: NIR (numéro de sécurité sociale), 13 characters and a two-digit key.
NIR_RE = re.compile(
    r"(?<![\w])[1-478] ?\d{2} ?(?:0[1-9]|1[0-2]|[2-9]\d) ?(?:\d{2}|2[AB])"
    r" ?\d{3} ?\d{3} ?\d{2}(?![\w])"
)


def nir_ok(raw: str) -> bool:
    nir = raw.replace(" ", "")
    if len(nir) != 15:
        return False
    body = nir[:13].replace("2A", "19").replace("2B", "18")
    if not body.isascii() or not body.isdigit() or not nir[13:].isdigit():
        return False
    return 97 - int(body) % 97 == int(nir[13:])


# Italy: codice fiscale, 16 characters (digits may be replaced by letters, "omocodia";
# also tolerates Cyrillic lookalike letters).
_CF_L = f"A-Z{_CYR_LATIN_UPPER}"
_CF_D = r"\dLMNPQRSTUV\u041c\u0420\u0422"
_CF_MONTH = "ABCDEHLMPRST\u0410\u0412\u0421\u0415\u041d\u041c\u0420\u0422"
CODICE_FISCALE_RE = re.compile(
    rf"(?<![\w])[{_CF_L}]{{6}}[{_CF_D}]{{2}}[{_CF_MONTH}][{_CF_D}]{{2}}"
    rf"[{_CF_L}][{_CF_D}]{{3}}[{_CF_L}](?![\w])",
    re.I,
)
# Values of characters in odd positions: A-M, then N-Z; a digit counts as the letter at its index.
_CF_ODD_A_M = (1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 2, 4, 18)
_CF_ODD_N_Z = (20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23)
_CF_ODD = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", _CF_ODD_A_M + _CF_ODD_N_Z, strict=True))
_CF_ODD.update(zip("0123456789", _CF_ODD_A_M, strict=False))


def codice_fiscale_ok(raw: str) -> bool:
    cf = raw.upper()
    if len(cf) != 16 or not cf.isascii() or not cf.isalnum():
        return False
    total = 0
    for i, c in enumerate(cf[:15]):
        if i % 2 == 0:  # odd positions, counting from 1
            total += _CF_ODD[c]
        else:
            total += int(c) if c.isdigit() else ord(c) - ord("A")
    return chr(ord("A") + total % 26) == cf[15]


# Czech Republic and Slovakia: rodné číslo, written as YYMMDD/XXXX.
RODNE_CISLO_RE = re.compile(r"(?<![\w/])\d{6}/\d{3,4}(?![\w/])")


def rodne_cislo_ok(raw: str) -> bool:
    number = raw.replace("/", "")
    if not number.isascii() or not number.isdigit() or len(number) not in (9, 10):
        return False
    month = int(number[2:4])
    for offset in (0, 50, 20, 70):
        if 1 <= month - offset <= 12:
            break
    else:
        return False
    if not 1 <= int(number[4:6]) <= 31:
        return False
    if len(number) == 9:
        return int(number[:2]) < 54  # numbers before 1954 had no check digit
    return int(number) % 11 == 0 or (int(number[:9]) % 11 == 10 and number[9] == "0")


# Poland: NIP (tax number), only when labelled: a bare run of ten digits is too common.
NIP_RE = re.compile(
    r"(?i)(?<![\w])NIP[:\s]*"
    r"(?P<value>\d{3}-?\d{3}-?\d{2}-?\d{2}|\d{3}-?\d{2}-?\d{2}-?\d{3})(?![\w-])"
)


def nip_ok(raw: str) -> bool:
    d = [int(c) for c in _digits(raw)]
    if len(d) != 10:
        return False
    check = sum(a * w for a, w in zip(d, (6, 5, 7, 2, 3, 4, 5, 6, 7), strict=False)) % 11
    return check != 10 and check == d[9]


def _codici_fiscali(text: str) -> Iterator[Span]:
    for m in CODICE_FISCALE_RE.finditer(text):
        if codice_fiscale_ok(_latin_homoglyphs(m.group(0))):
            yield m.span()


def _nips(text: str) -> Iterator[Span]:
    for m in NIP_RE.finditer(text):
        if nip_ok(m.group("value")):
            yield m.span("value")


# Portugal: NIF / NIPC (9 digits, mod-11 check), only when labelled.
PT_NIF_RE = re.compile(
    r"(?i)(?<![\w])(?:NIF|NIPC|contribuinte(?:[ \t]+n\.?[ºo°]?)?)[:\s]*"
    r"(?P<value>\d{3}[ -]?\d{3}[ -]?\d{3})(?![\w-])"
)
_PT_NIF_TWO_PREFIXES = frozenset(
    {"45", "70", "71", "72", "74", "75", "77", "79", "90", "91", "98", "99"}
)


def pt_nif_ok(raw: str) -> bool:
    """Checksum of the Portuguese tax number (NIF / NIPC)."""
    digits = _digits(raw)
    if len(digits) != 9 or not digits.isascii() or not digits.isdigit():
        return False
    if digits[0] not in "123568" and digits[:2] not in _PT_NIF_TWO_PREFIXES:
        return False
    d = [int(c) for c in digits]
    rem = sum(d[i] * (9 - i) for i in range(8)) % 11
    return (0 if rem < 2 else 11 - rem) == d[8]


def _pt_nifs(text: str) -> Iterator[Span]:
    for m in PT_NIF_RE.finditer(text):
        if pt_nif_ok(m.group("value")):
            yield m.span("value")


# Spain: CIF (organisation tax number), only when labelled.
ES_CIF_RE = re.compile(
    r"(?i)(?<![\w])(?:CIF|NIF)[:\s]*"
    r"(?P<value>[ABCDEFGHJNPQRSUVW][- ]?\d{7}[- ]?[0-9A-J])(?![\w-])"
)
_CIF_LETTERS = "JABCDEFGHI"


def es_cif_ok(raw: str) -> bool:
    """Checksum of the Spanish organisation tax number (CIF)."""
    cif = raw.replace("-", "").replace(" ", "").upper()
    if len(cif) != 9 or not cif.isascii() or cif[0] not in "ABCDEFGHJNPQRSUVW":
        return False
    if not cif[1:8].isdigit():
        return False
    d = [int(c) for c in cif[1:8]]
    even_sum = d[1] + d[3] + d[5]
    odd_sum = sum((v * 2) // 10 + (v * 2) % 10 for v in (d[0], d[2], d[4], d[6]))
    ctrl = (10 - (even_sum + odd_sum) % 10) % 10
    if cif[0] in "KPQRSW":
        return cif[8] == _CIF_LETTERS[ctrl]
    if cif[0] in "ABEH":
        return cif[8] == str(ctrl)
    return cif[8] in (str(ctrl), _CIF_LETTERS[ctrl])


def _es_cifs(text: str) -> Iterator[Span]:
    for m in ES_CIF_RE.finditer(text):
        if es_cif_ok(m.group("value")):
            yield m.span("value")


# Ukraine: ID-card demographic registry number (UNZR / УНЗР), YYYYMMDD-XXXXX.
UNZR_RE = re.compile(
    r"(?<![\w-])(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])-\d{5}(?![\w-])"
)


# 1 250 000 000 or 6,500,000: an amount, not a phone.
AMOUNT_RE = re.compile(r"\d{1,3}(?:([ ,\u00a0])\d{3})(?:\1\d{3})+")


# 9-digit European local phone numbers (PT, ES, CA, PL, CZ, SK), e.g. "912 345 678".
# Matched only when a phone keyword is nearby so ordinary 9-digit numbers stay untouched.
LOCAL_PHONE_9_RE = re.compile(
    r"(?<![\w+.,/-])"
    r"(?:[1-9]\d{2}[ -]\d{3}[ -]\d{3}|[1-9]\d{2}[ -]\d{2}[ -]\d{2}[ -]\d{2}|[1-9]\d{8})"
    r"(?![\w-])(?![.,/-]\d)"
)
# Polish NIP-shaped 4-group hyphenated numbers not starting with 0/+/( (e.g. 123-456-32-18).
_NIP_SHAPE_RE = re.compile(r"[1-9]\d{2}-(?:\d{3}-\d{2}-\d{2}|\d{2}-\d{2}-\d{3})")


def looks_like_phone(raw: str) -> bool:
    digits = _digits(raw)
    if not 10 <= len(digits) <= 15:
        return False
    if "." in raw and any(len(part) > 4 for part in raw.split(".")):
        return False
    if (
        "-" in raw
        and not raw.startswith(("+", "00", "("))
        and any(len(part) > 6 for part in raw.split("-"))
    ):
        return False
    return not _LONE_DATE_RE.search(raw) and not AMOUNT_RE.fullmatch(raw)


def _in_dotted_version(text: str, start: int, end: int) -> bool:
    """True if the span sits inside a longer dotted version like 1.12345678901.2."""
    if start >= 2 and text[start - 1] == "." and text[start - 2].isdigit():
        return True
    return end + 1 < len(text) and text[end] == "." and text[end + 1].isdigit()


def _id_labelled_not_phone(text: str, start: int, raw: str) -> bool:
    """True when a non-prefixed number sits right after an ID label (e.g. bad PESEL/CNP/NIR)."""
    if raw.startswith(("+", "00", "(")):
        return False
    line_start = text.rfind("\n", 0, start) + 1
    before = text[max(line_start, start - _KEY_BEFORE) : start]
    return bool(_ID_KEY_WORD_RE.search(before) and not _PHONE_KEY_WORD_RE.search(before))


def _phone_word_near(text: str, start: int, end: int) -> bool:
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    line_end = len(text) if line_end == -1 else line_end
    before = text[max(line_start, start - _KEY_BEFORE) : start]
    after = text[end : min(line_end, end + _KEY_AFTER)]
    return bool(_PHONE_KEY_WORD_RE.search(before) or _PHONE_KEY_WORD_RE.search(after))


_GAP_RE = re.compile(r"[^\S\n]+")
# A phone in its national form: the trunk 0, then a digit that is not 0.
_NATIONAL_RE = re.compile(r"\(?0[1-9]")


def _phones(text: str) -> Iterator[Span]:
    """Phone numbers, also two typed with only a space between them.

    ``0671112233 0501112234`` reads as one candidate with too many digits for
    a phone. Rather than drop it (and leave both numbers), it is cut at a space
    where both sides start as national numbers (``0`` and a digit that is not
    ``0``) and the left side is a phone; the search goes on after the cut. A
    card (``4111 1111 1111 1112``) or a run of zeros is not cut.
    """
    pos = 0
    while (m := PHONE_CANDIDATE_RE.search(text, pos)) is not None:
        raw = m.group(0)
        pos = m.end()
        if looks_like_phone(raw):
            if _in_dotted_version(text, m.start(), m.end()):
                continue
            if _id_labelled_not_phone(text, m.start(), raw):
                continue
            if _NIP_SHAPE_RE.fullmatch(raw) and not _phone_word_near(text, m.start(), m.end()):
                continue
            yield m.span()
            continue
        if len(_digits(raw)) <= 15 or not _NATIONAL_RE.match(raw):
            continue
        for gap in _GAP_RE.finditer(raw):
            piece = raw[: gap.start()]
            if (
                _NATIONAL_RE.match(raw, gap.end())
                and PHONE_CANDIDATE_RE.fullmatch(piece)
                and looks_like_phone(piece)
            ):
                yield m.start(), m.start() + gap.start()
                pos = m.start() + gap.start()
                break

    for m in LOCAL_PHONE_9_RE.finditer(text):
        if _in_dotted_version(text, m.start(), m.end()):
            continue
        if _phone_word_near(text, m.start(), m.end()):
            yield m.span()


def ipv4_ok(raw: str) -> bool:
    parts = raw.split(".")
    return all(int(p) <= 255 and (p == "0" or not p.startswith("0")) for p in parts)


def ipv6_ok(raw: str) -> bool:
    if len(raw) < 5 or raw.count(":") < 2 or ":::" in raw:
        return False
    if raw.startswith(":") and not raw.startswith("::"):
        return False
    if raw.endswith(":") and not raw.endswith("::"):
        return False
    try:
        ipaddress.IPv6Address(raw)
    except ValueError:
        return False
    return True


# --- finders --------------------------------------------------------------------

Finder = Callable[[str], Iterable[Span]]


def _spans(pattern: re.Pattern[str], check: Callable[[str], bool] | None = None) -> Finder:
    def find(text: str) -> Iterator[Span]:
        for m in pattern.finditer(text):
            if check is None or check(m.group(0)):
                yield m.span()

    return find


def _value_spans(pattern: re.Pattern[str]) -> Finder:
    def find(text: str) -> Iterator[Span]:
        for m in pattern.finditer(text):
            yield m.span("value")

    return find


def _private_keys(text: str) -> Iterator[Span]:
    """PEM private keys. Each BEGIN looks for its END once: with no END left, no
    later BEGIN can have one, so the search stops (a regex rescanned the rest of
    the text for every BEGIN)."""
    pos = 0
    while begin := PEM_BEGIN_RE.search(text, pos):
        end = PEM_END_RE.search(text, begin.end())
        if end is None:
            return
        yield begin.start(), end.end()
        pos = end.end()


def _secrets(text: str) -> Iterator[Span]:
    for pattern in SECRET_RES:
        for m in pattern.finditer(text):
            yield m.span("value") if "value" in pattern.groupindex else m.span()
    for m in ENV_RE.finditer(text):
        if _ENV_SECRET_RE.search(m["name"]):
            yield m.span("value")
    yield from _private_keys(text)


def _digit_ends(raw: str) -> list[int]:
    """For each digit of ``raw``, the offset just after it."""
    return [i + 1 for i, c in enumerate(raw) if c.isdigit()]


def _cards(text: str) -> Iterator[Span]:
    for m in CARD_RE.finditer(text):
        raw = m.group(0)
        digits = _digits(raw)
        ends = _digit_ends(raw)
        # Card numbers start with 2-6 (Mastercard, Amex, Visa, Discover, UnionPay).
        if digits[:1] not in tuple("23456"):
            continue
        # The run may go on past the card: "4111 1111 1111 1111 12/28" (the expiry
        # date) or "... 123" (the CVV). Take the longest start of it that passes
        # the checksum and ends at a group break.
        for n in range(min(len(digits), 19), 12, -1):
            cut = ends[n - 1]
            if (n == len(digits) or not raw[cut].isdigit()) and luhn_ok(digits[:n]):
                yield m.start(), m.start() + cut
                break


def _ibans(text: str) -> Iterator[Span]:
    for m in IBAN_RE.finditer(text):
        raw = m.group(0)
        folded = _latin_homoglyphs(raw)
        if iban_ok(folded):
            yield m.span()
            continue
        # A short word after the IBAN ("... 2874 PLN", "... OK", "...001def") is
        # taken as its last group; try without its last characters.
        for cut in range(len(raw) - 1, max(14, len(raw) - 10), -1):
            if raw[cut - 1] not in " -" and iban_ok(folded[:cut]):
                yield m.start(), m.start() + cut
                break


def _tax_ids(text: str) -> Iterator[Span]:
    for m in TAX_ID_RE.finditer(text):
        number = m.group(0)
        # A ten-digit number starting with 0 is a Ukrainian phone, not a tax number.
        if not number.startswith("0") and tax_id_ok(number):
            yield m.span()


@dataclass(frozen=True)
class Rule:
    kind: Kind
    find: Finder


# Earlier rules win when two findings overlap (then the longer one wins).
RULES: tuple[Rule, ...] = (
    Rule(Kind.SECRET, _secrets),
    Rule(Kind.SECRET, _value_spans(SECRET_LABEL_RE)),
    Rule(Kind.SECRET, _passwords_in_text),
    Rule(Kind.NAME, _value_spans(NAME_LABEL_RE)),
    Rule(Kind.BIRTH_DATE, _value_spans(BIRTH_LABEL_RE)),
    Rule(Kind.ADDRESS, _value_spans(ADDRESS_LABEL_RE)),
    Rule(Kind.PASSPORT, _value_spans(PASSPORT_LABEL_RE)),
    Rule(Kind.EMAIL, _spans(EMAIL_RE)),
    Rule(Kind.PROFILE, _spans(PROFILE_RE)),
    Rule(Kind.PROFILE, _value_spans(HOME_PATH_RE)),
    Rule(Kind.IBAN, _ibans),
    Rule(Kind.CARD, _cards),
    Rule(Kind.TAX_ID, _tax_ids),
    Rule(Kind.NATIONAL_ID, _dnis),
    Rule(Kind.NATIONAL_ID, _eleven_digit_ids),
    Rule(Kind.NATIONAL_ID, _spans(CNP_RE, cnp_ok)),
    Rule(Kind.NATIONAL_ID, _spans(NIR_RE, nir_ok)),
    Rule(Kind.NATIONAL_ID, _codici_fiscali),
    Rule(Kind.NATIONAL_ID, _spans(RODNE_CISLO_RE, rodne_cislo_ok)),
    Rule(Kind.NATIONAL_ID, _spans(UNZR_RE)),
    Rule(Kind.TAX_ID, _nips),
    Rule(Kind.TAX_ID, _pt_nifs),
    Rule(Kind.TAX_ID, _es_cifs),
    Rule(Kind.PASSPORT, _spans(PASSPORT_RE)),
    Rule(Kind.IP, _spans(IPV4_RE, ipv4_ok)),
    Rule(Kind.IP, _spans(IPV6_RE, ipv6_ok)),
    Rule(Kind.PHONE, _phones),
)


# A bare run of digits next to an arithmetic sign and another number is part of a
# formula (``15! = 1307674368000``, ``90010112349 + 1``), not a phone or an ID:
# hiding it would leave the model nothing to compute. A label on the left
# (``PESEL = 90010112349``) keeps the number hidden, because a word is not a number.
_NUMBER_KINDS = frozenset({Kind.PHONE, Kind.CARD, Kind.TAX_ID, Kind.NATIONAL_ID})
# Signs, and the same operations in words in the languages of ADR 0009 (and Russian):
# "19 плюс 38290376543". Short words that also mean "on" or "for" ("на", "por")
# count only as part of a longer phrase ("помножити на").
_OPERATOR = (
    r"(?:[=+\-*/×÷^<>≈≤≥]|(?<!\w)(?:плюс|мінус|минус|помножити\s+на|помножене\s+на|поділити\s+на|поділене\s+на|разів|дорівнює"
    r"|умножить\s+на|разделить\s+на|равно"
    r"|plus|minus|times|multiplied\s+by|divided\s+by|equals|is\s+equal\s+to"
    r"|más|menos|multiplicado\s+por|dividido\s+(?:por|entre)|igual\s+a"
    r"|razy|podzielić\s+przez|podzielone\s+przez|równa\s+się|równe"
    r"|mal|geteilt\s+durch|gleich|ist\s+gleich"
    r"|moins|fois|divisé\s+par|multiplié\s+par|égal(?:e)?\s+à|égale?"
    r"|più|meno|moltiplicato\s+per|diviso\s+per|uguale\s+a"
    r"|ori|împărțit\s+la|egal\s+cu|egal"
    r"|mínus|krát|děleno|rovná\s+se"
    r"|plius|kart|padalinti\s+iš|lygu"
    r"|més|menys|multiplicat\s+per|dividit\s+(?:per|entre)"
    r"|máis|mais|vezes|dividido\s+por"
    r"|gehi|ken|bider|zati|berdin)(?!\w))"
)
_OPERATOR_LEFT_RE = re.compile(rf"(?i)[\d)\]!]\s*{_OPERATOR}\s*$")
_OPERATOR_RIGHT_RE = re.compile(rf"(?i)\s*{_OPERATOR}\s*[\d(\[]")
_DECIMAL_LEFT_RE = re.compile(r"\d[.,]$")
_LOOK = 40


def in_formula(text: str, start: int, end: int) -> bool:
    """True if ``text[start:end]`` is a bare number that is an operand of a formula."""
    if not text[start:end].isdigit():
        return False
    left = text[max(0, start - _LOOK) : start]
    if _DECIMAL_LEFT_RE.search(left) or _OPERATOR_LEFT_RE.search(left):
        return True
    return _OPERATOR_RIGHT_RE.match(text, end, min(len(text), end + _LOOK)) is not None


# --- bare numbers need a tie to a person (decision of 2026-11-07) ----------------
#
# A run of digits with no shape of its own (a ten-to-thirteen-digit ID, a phone
# typed without + or separators) says nothing about anyone on its own and is
# often just a number: an order, a sum, a measurement. Outside strict mode it is
# hidden only when something ties it to a person: a key word next to it, other
# personal data in the same text, several such numbers (a list of clients), or
# the same value hidden earlier in the conversation. Cards, IBANs, keys and
# numbers with a shape (a letter, a slash, spaces, a +) are always hidden.

_BARE_KINDS = frozenset({Kind.PHONE, Kind.TAX_ID, Kind.NATIONAL_ID})
_TIE_KINDS = frozenset(
    {
        Kind.EMAIL,
        Kind.NAME,
        Kind.ADDRESS,
        Kind.BIRTH_DATE,
        Kind.PASSPORT,
        Kind.PROFILE,
        Kind.IBAN,
        Kind.CARD,
    }
)
_ID_KEY_WORDS = (
    r"pesel|nip|nipc|dni|nie|nif|cif|steuer[\w-]*|idnr|nir|insee|s[ée]cu\w*"
    r"|codice\s+fiscale|c\.?f\.?|cnp|rodn[ée]\w*|r\.?č\.?|asmens\s+kod\w*|kod\w*"
    r"|рнокпп|іпн|інн|унзр|ідентифікац\w*|податков\w*|tax\w*|ssn|ident\w*"
    r"|personal\w*|persoonl\w*|nan|ifz|contribuinte\w*"
)
_PHONE_KEY_WORDS = (
    r"тел\.?|телефон\w*|моб\.?|мобільн\w*|phone|tel\.?|t[ée]l[ée]phone|telefon\w*|tel[ée]fono"
    r"|handy|mobile?|mob\.?|m[óo]vil\w*|cell\w*|kom[óo]rk\w*|whats\s?app|viber|signal"
    r"|telegram|sms|dzwo\w*|llam\w*|(?:пере|за|по)?дзвон\w*|зателефон\w*|call|ruft?"
    r"|appel\w*|chiam\w*|sun\w*|volej\w*|skambin\w*|tel[èé]fon\w*|m[òó]bil\w*"
    r"|telem[óo]vel\w*|trucar|truca\w*|truqu\w*|chama\w*|chame\w*|deitu\w*|ligue\w*|ligar"
)
_ID_KEY_WORD_RE = re.compile(rf"(?i)(?<!\w)(?:{_ID_KEY_WORDS})(?!\w)")
_PHONE_KEY_WORD_RE = re.compile(rf"(?i)(?<!\w)(?:{_PHONE_KEY_WORDS})(?!\w)")
_KEY_WORD_RE = re.compile(
    rf"(?i)(?<!\w)(?:{_ID_KEY_WORDS}|id"
    # "number"
    r"|номер\w*|number|no\.|nr\.?|numer\w*|n[uú]mero|num[ée]ro|nummer|číslo|numărul|numeris"
    rf"|{_PHONE_KEY_WORDS}"
    # people
    r"|клієнт\w*|пацієнт\w*|особ\w*|громадян\w*|client\w*|cliente\w*|klient\w*|kunde\w*"
    r"|patient\w*|pacient\w*|pacjent\w*|paziente\w*|employee|працівник\w*|pracownik\w*"
    r"|utente\w*|zenbaki\w*|bezero\w*"
    r")(?!\w)"
)
_KEY_BEFORE = 40
_KEY_AFTER = 20


def is_bare(kind: Kind, value: str) -> bool:
    """A number of a kind that needs a tie, written as plain digits."""
    return kind in _BARE_KINDS and value.isdigit()


def _key_word_near(text: str, start: int, end: int) -> bool:
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    line_end = len(text) if line_end == -1 else line_end
    before = text[max(line_start, start - _KEY_BEFORE) : start]
    after = text[end : min(line_end, end + _KEY_AFTER)]
    return bool(_KEY_WORD_RE.search(before) or _KEY_WORD_RE.search(after))


def _tied(text: str, found: list[Finding], known: frozenset[str]) -> list[Finding]:
    """Drop bare numbers that nothing ties to a person."""
    # A set: a text with many bare numbers made list lookups quadratic.
    bare = {f for f in found if is_bare(f.kind, f.value)}
    if not bare:
        return found
    tie_in_text = any(
        f.kind in _TIE_KINDS or (f.kind in _BARE_KINDS and f not in bare) for f in found
    )
    if tie_in_text or len(bare) >= 2:
        return found
    return [
        f
        for f in found
        if f not in bare or f.value in known or _key_word_near(text, f.start, f.end)
    ]


# Characters that show nothing, often left by copying from a page or put in to
# split a value: they are read as absent.
_INVISIBLE = frozenset(
    "\u200b\u200c\u200d\u2060\u2061\u2062\u2063\u2064\ufeff\u00ad\u180e"
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)
# Spaces that are not U+0020 (from PDFs and sites) are read as one.
_SPACES = frozenset("\u00a0\u2007\u202f")


def _plain_char(c: str) -> str:
    """One character as the rules read it: full-width forms and other digits as ASCII."""
    if c.isascii():
        return c
    if c in _SPACES:
        return " "
    if "\uff01" <= c <= "\uff5e":  # full-width ASCII: "４", "＠"
        return chr(ord(c) - 0xFEE0)
    if c.isdecimal():  # Arabic-Indic and other decimal digits
        return str(unicodedata.decimal(c))
    return c


def plain(text: str) -> tuple[str, list[int]]:
    """``text`` as the rules read it, and for each of its characters the index in ``text``.

    Invisible characters are left out; full-width forms, other digits and
    other spaces become ASCII. Each kept character maps to one character, so a
    span found in the plain text maps back to the original.
    """
    out: list[str] = []
    index: list[int] = []
    for i, c in enumerate(text):
        if c in _INVISIBLE:
            continue
        out.append(_plain_char(c))
        index.append(i)
    return "".join(out), index


def _needs_plain(text: str) -> bool:
    return not text.isascii() and any(
        c in _INVISIBLE
        or c in _SPACES
        or "\uff01" <= c <= "\uff5e"
        or (c.isdecimal() and not c.isascii())
        for c in text
    )


def detect(
    text: str,
    kinds: Iterable[Kind] | None = None,
    *,
    strict: bool = False,
    known: Iterable[str] = (),
) -> list[Finding]:
    """Find what to hide in ``text``, without overlaps, in text order.

    ``strict`` hides every number that passes its check, tied to a person or not.
    ``known`` holds values already hidden earlier in the conversation: a bare
    number among them stays hidden.
    """
    check_text(text, active_limit())
    if _needs_plain(text):
        flat, index = plain(text)
        return [
            Finding(
                f.kind,
                index[f.start],
                index[f.end - 1] + 1,
                text[index[f.start] : index[f.end - 1] + 1],
            )
            for f in _detect(flat, kinds, strict=strict, known=known)
        ]
    return _detect(text, kinds, strict=strict, known=known)


def _detect(
    text: str,
    kinds: Iterable[Kind] | None,
    *,
    strict: bool,
    known: Iterable[str],
) -> list[Finding]:
    wanted = set(kinds) if kinds is not None else set(Kind)
    candidates: list[tuple[int, int, int, Kind]] = []
    for rank, rule in enumerate(RULES):
        if rule.kind not in wanted:
            continue
        for start, end in rule.find(text):
            if rule.kind in _NUMBER_KINDS and in_formula(text, start, end):
                continue
            if end > start:
                candidates.append((rank, start, end, rule.kind))
    candidates.sort(key=lambda c: (c[0], -(c[2] - c[1]), c[1]))

    # Taken spans never overlap, so sorted starts and ends find a clash in log time
    # (a list scan made a text with many findings quadratic).
    starts: list[int] = []
    ends: list[int] = []
    found: list[Finding] = []
    for _, start, end, kind in candidates:
        i = bisect.bisect_right(starts, start)
        if (i > 0 and ends[i - 1] > start) or (i < len(starts) and starts[i] < end):
            continue
        starts.insert(i, start)
        ends.insert(i, end)
        found.append(Finding(kind, start, end, text[start:end]))
    found.sort(key=lambda f: f.start)
    if not isinstance(known, frozenset | set):
        known = frozenset(known)
    return found if strict else _tied(text, found, known)
