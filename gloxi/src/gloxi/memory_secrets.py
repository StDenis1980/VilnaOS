#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""What Gloxi's memory must not keep, beyond what the privacy gateway finds.

These rules serve the memory only, where a false alarm costs one fact the
person can rephrase and a miss stores a secret. The gateway, which rewrites
text on its way to a cloud model, keeps its own narrower rules.
"""

from __future__ import annotations

import base64
import binascii
import re
import unicodedata

from privacy_gateway.detectors import iban_ok, luhn_ok

_LOOKALIKES = str.maketrans("аеорсухіАВЕКМНОРСТХІ", "aeopcyxiABEKMHOPCTXI")
_LATIN_RE = re.compile(r"[A-Za-z]")
_WORD_RE = re.compile(r"\w+")

_AUTH_QUERY_RE = re.compile(
    r"otpauth://\S*[?&]secret=\S"
    r"|[?&](?:access_token|refresh_token|token|api_key|apikey|client_secret|secret|password|passwd)"
    r"=[^&\s]{8,}",
    re.IGNORECASE,
)
_BASIC_RE = re.compile(r"\bBasic\s+([A-Za-z0-9+/]{8,}={0,2})")
# A cloud secret key: 40 characters of base64 with all three kinds in it.
_KEY40_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{40}(?![A-Za-z0-9+/=])")
_SSN_RE = re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])")
# The gateway wants a colon or a verb after the word; here any short gap will do.
_ID_DOC_RE = re.compile(
    r"(?<!\w)(?:паспорт\w*|посвідченн\w*|passport|passaport|passaporte|passaporto|passeport"
    r"|pasaporte|pasaportea|paszport|reisepass|personalausweis|pasaport|pașaport|pas number"
    r"|paso numeris|id card)(?!\w)[^.\n]{0,30}?"
    r"(?<!\w)(?=[A-ZА-ЯІЇЄ0-9 -]{0,4}\d)[A-ZА-ЯІЇЄ]{0,3} ?\d{6,9}(?!\d)",
    re.IGNORECASE,
)
_IBAN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]){11,30}")
# Words a sentence has and a recovery phrase does not.
_NOT_IN_PHRASES = frozenset(
    ["the", "and", "for", "with", "that", "this", "from", "have", "are", "was", "not", "but"]
)
_SEED_LENGTHS = frozenset({12, 15, 18, 21, 24})

# A line that only announces a secret: what follows on the next line is the secret.
_LABEL = (
    r"(?:парол\w*|пін(?:-?код\w*)?|pin|password|passwd|passcode|passphrase|contraseña|hasło|hasla"
    r"|passwort|kennwort|mot de passe|parola|heslo|slaptažodis|contrasenya|contrasinal|pasahitza"
    r"|senha|palavra-passe|(?:recovery|backup)[ -](?:codes?|phrase|key)|seed[ -]phrase"
    r"|mnemonic[ -]phrase|(?:сід|seed)[ -]?фраз\w*|коди відновлення|api[ -]?key|token"
    r"|passport(?: number| no)?|паспорт\w*(?: номер)?|ssn)(?!\w)(?![ -](?:manager|менеджер))"
)
_LEADS_ON_RE = re.compile(
    r"(?<!\w)" + _LABEL + r"(?:[ ]+[\w-]+){0,3}?[ ]*"
    r"(?:[:=—–]|(?<!\w)(?:is|are|це|es|ist|est|è|je|este|yra|és|é|jest|to)(?!\w)[ ]*:?)$"
    r"|^(?:(?:my|our|мій|моя|мої|mi|mon|ma|mein|meine|mój|moje|mio|mia|meu|minha|můj|mano)[ ]+)?"
    + _LABEL
    + r"$",
    re.IGNORECASE,
)
_CODE_LINE_RE = re.compile(r"[\d -]+|(?=\S*\d)\S+")
_TRAILING_DIGITS_RE = re.compile(r"(?<![\w.])\d[\d -]*$")
_DIGIT_LINE_RE = re.compile(r"\d[\d -]*")


def fold(text: str) -> str:
    """NFKC, and Cyrillic look-alikes read as Latin inside a word that mixes both."""
    text = unicodedata.normalize("NFKC", text)
    return _WORD_RE.sub(
        lambda m: m[0].translate(_LOOKALIKES) if _LATIN_RE.search(m[0]) else m[0], text
    )


def _basic_auth(text: str) -> bool:
    for match in _BASIC_RE.finditer(text):
        try:
            raw = base64.b64decode(match[1] + "=" * (-len(match[1]) % 4), validate=True)
            pair = raw.decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        if ":" in pair and pair.isprintable():
            return True
    return False


def _printed_iban(text: str) -> bool:
    """An IBAN in any grouping, such as the Spanish one with a group of two."""
    for match in _IBAN_RE.finditer(text):
        groups = match[0].split()
        # The match may have run into the next word: try shorter runs of groups.
        while groups:
            if iban_ok(" ".join(groups)):
                return True
            groups.pop()
    return False


def _recovery_phrase(text: str) -> bool:
    words = text.split()
    return len(words) in _SEED_LENGTHS and all(
        3 <= len(w) <= 8
        and w.isascii()
        and w.isalpha()
        and w.islower()
        and w not in _NOT_IN_PHRASES
        for w in words
    )


def extra_kind(text: str) -> str | None:
    """``'secret'``, ``'iban'`` or ``'id'`` for what the gateway does not report."""
    if _AUTH_QUERY_RE.search(text) or _basic_auth(text) or _recovery_phrase(text):
        return "secret"
    for match in _KEY40_RE.finditer(text):
        key = match[0]
        if (
            "//" not in key
            and any(c.isupper() for c in key)
            and any(c.islower() for c in key)
            and any(c.isdigit() for c in key)
        ):
            return "secret"
    if _printed_iban(text):
        return "iban"
    if _SSN_RE.search(text) or _ID_DOC_RE.search(text):
        return "id"
    return None


def across_lines(lines: list[str]) -> dict[int, str]:
    """Line numbers that hold parts of a secret split over several lines, with its kind."""
    hidden: dict[int, str] = {}
    for start, line in enumerate(lines):
        if _LEADS_ON_RE.search(fold(line[:2000])) and start + 1 < len(lines):
            hidden[start] = hidden[start + 1] = "secret"
            end = start + 2
            while end < len(lines) and _CODE_LINE_RE.fullmatch(lines[end]):
                hidden[end] = "secret"
                end += 1
        head = _TRAILING_DIGITS_RE.search(line[-200:])
        if not head:
            continue
        digits = re.sub(r"\D", "", head[0])
        for end in range(start + 1, min(start + 8, len(lines))):
            if len(lines[end]) > 40 or not _DIGIT_LINE_RE.fullmatch(lines[end]):
                break
            digits += re.sub(r"\D", "", lines[end])
            if len(digits) > 19:
                break
            if len(digits) >= 13 and digits[0] in "3456" and luhn_ok(digits):
                hidden.update(dict.fromkeys(range(start, end + 1), "card"))
                break
    return hidden
