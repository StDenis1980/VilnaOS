#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Secure Boot report from recorded text: mokutil, bootctl, efi-readvar, efivar dumps.

The tool never runs mokutil, bootctl, efi-readvar or any other command, and never reads
the live /sys/firmware/efi. It reads files that hold what those commands printed (or the
bytes of an EFI variable), and those files are untrusted input.

Inputs (each optional, at least one):
  --sb-state FILE       what "mokutil --sb-state" printed
  --list-enrolled FILE  what "mokutil --list-enrolled" printed (the MOK list)
  --list-new FILE       what "mokutil --list-new" printed (MOKs waiting for MokManager)
  --list-sbat FILE      what "mokutil --list-sbat-revocations" printed (the SBAT level)
  --bootctl FILE        what "bootctl status" printed
  --efi-readvar FILE    what "efi-readvar" (efitools) printed
  --efivar [NAME=]FILE  the bytes of an EFI variable: the raw file from
                        /sys/firmware/efi/efivars/NAME-GUID, or a hex dump of it
                        (xxd, hexdump -C, od). NAME is SecureBoot, SetupMode, AuditMode,
                        MokList, MokListNew, SbatLevel, ...; without NAME= it comes
                        from the file name.
  --shim FILE           a list of file names on the EFI system partition
                        (for example "ls -R" of it), to see whether shim is there

Report (JSON with --json, or lines of text):
  secure_boot                 on | off | setup | unknown (setup: SetupMode is 1)
  setup_mode, audit_mode      true | false | null
  shim_present                true | false | null
  mok_keys                    [{"sha256": ..., "cn": ...}] enrolled MOKs: only the SHA-256
                              fingerprint and the CN, never the certificate itself
  mok_pending                 MOKs waiting to be enrolled or deleted at the next boot
  sbat                        level of the firmware, and whether it is current
  tpm2                        yes | no | null (from bootctl)
  tpm_pcr7_binding_possible   true | false | null

Commands:
  report   the JSON or text report
  advice   5-8 short tips for a person about the blue MokManager screen, in uk, en or es

The command line works only with VILNA_SECUREBOOT_REPORT=1 (off by default).
Exit code: 0 report made, no problems; 1 problems in the input (errors, or with
--strict also warnings);
2 wrong call, switched off, or an input cannot be read.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import gettext
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

DOMAIN = "vilna-secureboot-report"
ENV_FLAG = "VILNA_SECUREBOOT_REPORT"
VERSION = 1

MAX_FILE = 1024 * 1024  # one recorded output; a full efi-readvar is far below this
MAX_TOTAL = 8 * MAX_FILE  # all inputs together
MAX_LINE = 4096  # characters in one line
MAX_LINES = 50_000  # lines in one input
MAX_DEPTH = 16  # bracket nesting in one line
MAX_KEYS = 256  # certificates kept from one list
MAX_CERT = 64 * 1024  # bytes of one DER certificate
MAX_DER_DEPTH = 16  # nesting of ASN.1 in a certificate
MAX_PROBLEMS = 500  # problems kept; more are counted only
MAX_SHOWN = 120  # characters of input shown in a message
MAX_CN = 128
MAX_DIR_FILES = 64

# The newest SBAT level known to this tool: the revocation of May 2025. A newer date is
# current too. Decision for Denys.
SBAT_CURRENT_DATE = 2025051000

LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip
ADVICE_LANGUAGES = ("uk", "en", "es")

ERROR, WARNING = "error", "warning"

EFI_GLOBAL = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
SHIM_GUID = "605dab50-e046-4300-abb6-3dd810dd8b23"


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it (the tools of the repo do this)."""
    return text


_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")


class Translator:
    """gettext of the domain; without a catalogue the English key is used."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        try:
            self._t: gettext.NullTranslations = gettext.translation(
                DOMAIN, localedir=localedir, languages=[lang] if lang else None, fallback=True
            )
        except (OSError, ValueError):
            self._t = gettext.NullTranslations()

    def __call__(self, text: str) -> str:
        got = self._t.gettext(text)
        if not isinstance(got, str):
            return text
        # A translation is data too: it must keep the same placeholders.
        if sorted(_PLACEHOLDER.findall(got)) != sorted(_PLACEHOLDER.findall(text)):
            return text
        return got


ENGLISH = Translator.__new__(Translator)
ENGLISH._t = gettext.NullTranslations()


# --- messages (English gettext keys) ---------------------------------------------------

M = {
    "switched_off": N_(
        "The Secure Boot report is switched off. Set VILNA_SECUREBOOT_REPORT=1 to use it."
    ),
    "bad_lang": N_("Unknown language. Use one of: {langs}."),
    "no_input": N_("No input given. Name at least one recorded output."),
    "missing": N_("the file does not exist."),
    "denied": N_("the file cannot be read: permission denied."),
    "not_regular": N_("not a regular file (a folder, a link, a pipe or a device)."),
    "cannot_read": N_("the file cannot be read ({why})."),
    "too_big": N_("the file is larger than {limit} bytes."),
    "total_big": N_("the inputs together are larger than {limit} bytes."),
    "too_many_lines": N_("the input has more than {limit} lines."),
    "nul": N_("the input contains a NUL byte; it is not text output."),
    "binary": N_("the input is not text: {share}% of its bytes are not text bytes."),
    "bad_utf8": N_("the input is not valid UTF-8; unreadable bytes are replaced."),
    "bom": N_("the input starts with a byte order mark."),
    "long_line": N_("line {line}: the line is longer than {limit} characters; it is skipped."),
    "deep": N_("line {line}: brackets are nested deeper than {limit} levels; it is skipped."),
    "lookalike": N_('line {line}: "{text}" uses letters that only look like Latin letters.'),
    "hidden": N_("line {line}: the line contains hidden or direction-changing characters."),
    "repeated": N_("line {line}: {what} is given more than once; the first value is kept."),
    "conflict": N_("{what} differs between the inputs ({values}); it is reported as unknown."),
    "unparsed": N_("line {line}: the Secure Boot state line is not understood."),
    "no_state": N_("no Secure Boot state was found in this input."),
    "truncated": N_("the input looks cut off: {what}."),
    "bad_hex": N_("the EFI variable dump is not valid hexadecimal bytes."),
    "odd_hex": N_("the EFI variable dump has an odd number of hexadecimal digits."),
    "short_var": N_("the EFI variable is shorter than its 4 attribute bytes and a value."),
    "bad_value": N_("the EFI variable {name} has an unexpected value {value}."),
    "bad_attrs": N_("the EFI variable {name} has unusual attributes."),
    "unknown_var": N_("the EFI variable name {name} is not one this report reads."),
    "bad_der": N_("key {key}: the certificate cannot be read; no SHA-256 fingerprint."),
    "cert_too_big": N_("key {key}: the certificate is larger than {limit} bytes."),
    "too_many_keys": N_("more than {limit} keys; the rest are left out."),
    "no_sha256": N_(
        "key {key}: only a SHA-1 fingerprint is shown, so the SHA-256 fingerprint is unknown."
    ),
    "no_cn": N_("key {key}: no CN was found in the certificate subject."),
    "fp_mismatch": N_("key {key}: the SHA-1 fingerprint shown does not match the certificate."),
    "bad_fp": N_("key {key}: the fingerprint is not hexadecimal of the right length."),
    "hash_only": N_("key {key}: this is a hash entry (a revoked image), not a certificate."),
    "sbat_bad": N_("line {line}: the SBAT line is not understood."),
    "sbat_none": N_("no SBAT level was found in this input."),
    "pending": N_("{count} MOK change(s) wait for the MokManager screen at the next boot."),
    "mok_disabled": N_("MOK validation is disabled."),
    "empty": N_("the input is empty."),
    "summary": N_("{errors} errors, {warnings} warnings."),
    "ok": N_("The report is made from {count} input(s); no problems found."),
    "label_state": N_("Secure Boot"),
    "label_setup": N_("Setup mode"),
    "label_audit": N_("Audit mode"),
    "label_shim": N_("Shim present"),
    "label_mok": N_("Enrolled MOK keys"),
    "label_pending": N_("MOK changes waiting"),
    "label_sbat": N_("SBAT level current"),
    "label_tpm": N_("TPM 2.0"),
    "label_pcr7": N_("TPM PCR 7 binding possible"),
    "yes": N_("yes"),
    "no": N_("no"),
    "unknown": N_("unknown"),
    "key_line": N_("  SHA-256 {sha256}  CN={cn}"),
    "problems_head": N_("Problems:"),
}

# --- advice for a person at the MokManager screen (uk, en, es) --------------------------
# Written here in three languages: no catalogue exists for this tool yet. Spanish is a draft.

ADVICE = {
    "en": [
        'A blue MokManager screen ("Perform MOK management") appears only when a key is'
        " waiting to be enrolled.",
        "Press a key within the countdown (about 10 seconds). If you do nothing, the computer"
        " starts as usual and the key is not enrolled.",
        'Choose "Enroll MOK", then "Continue", then "Yes".',
        "Type the one-time password you chose when the key was imported. It is not your login"
        " or disk password.",
        "That screen usually uses the US keyboard layout. If the password has symbols, type"
        " them as on a US keyboard.",
        'Choose "Reboot" and let the computer start again.',
        "If you missed the screen, the key is still waiting: restart and watch for the blue"
        " screen again.",
        "Keep the recovery key of the encrypted disk at hand: the first start with a new key"
        " can ask for it.",
    ],
    "uk": [
        "Синій екран MokManager («Perform MOK management») з'являється лише тоді, коли ключ"
        " чекає на реєстрацію.",
        "Натисніть будь-яку клавішу, поки йде відлік (близько 10 секунд). Якщо нічого не"
        " зробити, комп'ютер завантажиться як звичайно, а ключ не буде зареєстровано.",
        "Виберіть «Enroll MOK», потім «Continue», потім «Yes».",
        "Введіть одноразовий пароль, який ви задали під час імпорту ключа. Це не пароль входу"
        " і не пароль диска.",
        "На цьому екрані зазвичай діє американська розкладка клавіатури. Якщо в паролі є"
        " символи, вводьте їх як на американській клавіатурі.",
        "Виберіть «Reboot» і дайте комп'ютеру завантажитися знову.",
        "Якщо ви пропустили екран, ключ досі чекає: перезавантажте комп'ютер і знову"
        " стежте за синім екраном.",
        "Тримайте під рукою ключ відновлення зашифрованого диска: перший запуск із новим"
        " ключем може його попросити.",
    ],
    "es": [
        "La pantalla azul de MokManager («Perform MOK management») solo aparece cuando hay"
        " una clave esperando a ser inscrita.",
        "Pulse una tecla durante la cuenta atrás (unos 10 segundos). Si no hace nada, el"
        " equipo arranca como siempre y la clave no se inscribe.",
        "Elija «Enroll MOK», luego «Continue» y luego «Yes».",
        "Escriba la contraseña de un solo uso que eligió al importar la clave. No es su"
        " contraseña de inicio de sesión ni la del disco.",
        "Esa pantalla suele usar la distribución de teclado de EE. UU. Si la contraseña tiene"
        " símbolos, escríbalos como en un teclado de EE. UU.",
        "Elija «Reboot» y deje que el equipo arranque de nuevo.",
        "Si se perdió la pantalla, la clave sigue esperando: reinicie y esté atento otra vez"
        " a la pantalla azul.",
        "Tenga a mano la clave de recuperación del disco cifrado: el primer arranque con una"
        " clave nueva puede pedirla.",
    ],
}


# --- problems ------------------------------------------------------------------------------


@dataclass
class Problem:
    source: str
    code: str
    severity: str
    line: int = 0
    params: dict[str, Any] = field(default_factory=dict)


class Problems:
    def __init__(self) -> None:
        self.items: list[Problem] = []
        self.dropped = 0

    def add(self, source: str, code: str, severity: str = ERROR, line: int = 0, **params: Any):
        if len(self.items) >= MAX_PROBLEMS:
            self.dropped += 1
            return
        self.items.append(Problem(source, code, severity, line, params))

    @property
    def errors(self) -> int:
        return sum(1 for p in self.items if p.severity == ERROR)

    @property
    def warnings(self) -> int:
        return sum(1 for p in self.items if p.severity != ERROR)


class InputError(Exception):
    """An input cannot be read at all (exit code 2)."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


def _fmt(text: str, params: Mapping[str, Any]) -> str:
    try:
        return text.format(**params)
    except (KeyError, IndexError, ValueError):
        return text


def format_problem(p: Problem, t: Translator) -> str:
    text = _fmt(t(M.get(p.code, p.code)), {k: shown(v) for k, v in p.params.items()})
    return f"{shown(p.source, 200)}: {p.severity}: [{p.code}] {text}"


def shown(value: Any, limit: int = MAX_SHOWN) -> str:
    """A value from the input, safe to print: hidden characters escaped, length capped."""
    text = value if isinstance(value, str) else str(value)
    out = []
    for ch in text[: limit + 1]:
        if ch.isprintable() and not _is_hidden(ch):
            out.append(ch)
        else:
            out.append(ch.encode("unicode_escape", "backslashreplace").decode("ascii"))
    s = "".join(out)
    if len(text) > limit:
        s = s[:limit] + "..."
    return s


def _is_hidden(ch: str) -> bool:
    cat = unicodedata.category(ch)
    return cat in ("Cf", "Cc", "Cs", "Co", "Cn") and ch not in ("\t",)


# --- lookalike letters -----------------------------------------------------------------

_CONFUSABLE = {
    # Cyrillic
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
    "ѕ": "s", "ј": "j", "ԁ": "d", "ӏ": "l", "А": "A", "В": "B", "Е": "E", "К": "K",
    "М": "M", "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X",
    # Greek
    "ο": "o", "α": "a", "ν": "v", "ρ": "p", "ι": "i", "Α": "A", "Β": "B", "Ε": "E",
    "Ο": "O", "Ρ": "P", "Τ": "T",
    # others
    "ı": "i", "ɑ": "a", "ɡ": "g", "ᴏ": "o",
}  # fmt: skip


def fold(text: str) -> str:
    """NFKC, hidden characters removed, lookalike letters turned into Latin ones."""
    text = unicodedata.normalize("NFKC", text)
    out = []
    for ch in text:
        if unicodedata.category(ch) == "Cf":
            continue
        out.append(_CONFUSABLE.get(ch, ch))
    return "".join(out)


def has_lookalikes(text: str) -> bool:
    """True when a lookalike letter sits inside a word written otherwise in Latin letters.

    A word in its own script (Ukrainian "увімкнено") is not a lookalike.
    """
    n = unicodedata.normalize("NFKC", text)
    for word in re.findall(r"\w+", n):
        conf = [ch for ch in word if ch in _CONFUSABLE]
        if not conf:
            continue
        rest = [ch for ch in word if ch not in _CONFUSABLE and ch.isalpha()]
        if rest and all("a" <= ch.lower() <= "z" for ch in rest):
            return True
        if not rest and len(conf) == len([ch for ch in word if ch.isalpha()]):
            # a word made only of lookalike letters: suspicious only if short? No:
            # it is still another script. Treated as its own script.
            continue
    return False


def has_hidden(text: str) -> bool:
    return any(unicodedata.category(ch) == "Cf" for ch in text)


# --- reading files ---------------------------------------------------------------------


def read_bytes(path: str, limit: int = MAX_FILE) -> bytes:
    """Read a regular file: no links followed, no blocking on a FIFO, size limited."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError("missing") from None
    except PermissionError:
        raise InputError("denied") from None
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):  # ELOOP: a symbolic link
            raise InputError("not_regular") from None
        if getattr(e, "errno", None) == 36:  # ENAMETOOLONG
            raise InputError("missing") from None
        raise InputError("cannot_read", why=type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("not_regular")
        if st.st_size > limit:
            raise InputError("too_big", limit=limit)
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 256 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError("too_big", limit=limit)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as e:
        raise InputError("cannot_read", why=type(e).__name__) from None
    finally:
        os.close(fd)


def bracket_depth(line: str) -> int:
    depth = best = 0
    for ch in line:
        if ch in "([{":
            depth += 1
            best = max(best, depth)
        elif ch in ")]}":
            depth = max(0, depth - 1)
    return best


@dataclass
class Text:
    lines: list[tuple[int, str]]  # (line number, text), only usable lines
    ended_with_newline: bool
    usable: bool = True


def decode_text(data: bytes, source: str, probs: Problems) -> Text:
    """Turn recorded output into lines, with the limits. Binary input is refused."""
    if not data:
        probs.add(source, "empty", WARNING)
        return Text([], True, False)
    if data.startswith(b"\xef\xbb\xbf"):
        probs.add(source, "bom", WARNING)
        data = data[3:]
    if b"\x00" in data:
        probs.add(source, "nul")
        return Text([], True, False)
    bad = sum(1 for b in data if b < 0x20 and b not in (0x09, 0x0A, 0x0D, 0x0C) or b == 0x7F)
    if bad * 20 > len(data):
        probs.add(source, "binary", share=round(100 * bad / len(data)))
        return Text([], True, False)
    ended = data.endswith(b"\n")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        probs.add(source, "bad_utf8", WARNING)
        text = data.decode("utf-8", "replace")
    raw = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if raw and raw[-1] == "":
        raw.pop()
    if len(raw) > MAX_LINES:
        raise InputError("too_many_lines", limit=MAX_LINES)
    lines = []
    for n, line in enumerate(raw, 1):
        if len(line) > MAX_LINE:
            probs.add(source, "long_line", ERROR, n, limit=MAX_LINE)
            continue
        if bracket_depth(line) > MAX_DEPTH:
            probs.add(source, "deep", ERROR, n, limit=MAX_DEPTH)
            continue
        if has_hidden(line):
            probs.add(source, "hidden", WARNING, n)
        lines.append((n, line))
    if not ended and raw:
        probs.add(source, "truncated", WARNING, len(raw), what="the last line has no line end")
    return Text(lines, ended, True)


# --- words of the state lines, in several languages -------------------------------------

# "SecureBoot enabled" and its translations. Compared on the folded, lower-case line.
STATE_ON = (
    "enabled", "aktiviert", "activé", "activée", "activado", "activada", "abilitato",
    "attivato", "ativado", "ativada", "włączony", "włączone", "zapnuto", "zapnutý",
    "povolené", "увімкнено", "увімкнуто", "включен", "ingeschakeld", "aktiveret",
    "aktiverad", " engedélyezve", "aktibo",
)  # fmt: skip
STATE_OFF = (
    "disabled", "deaktiviert", "désactivé", "désactivée", "desactivado", "desactivada",
    "disabilitato", "disattivato", "desativado", "desativada", "wyłączony", "wyłączone",
    "vypnuto", "vypnutý", "zakázané", "вимкнено", "вимкнуто", "отключен", "uitgeschakeld",
    "deaktiveret", "inaktiverad", "letiltva",
)  # fmt: skip
NOT_SUPPORTED = (
    "doesn't support", "does not support", "not supported", "nicht unterstützt",
    "no soporta", "ne prend pas en charge", "не підтримує", "efi variables are not supported",
)  # fmt: skip


def _words(line: str) -> str:
    return fold(line).lower().strip()


def _has_word(text: str, words: Sequence[str]) -> bool:
    for w in words:
        w = w.strip()
        if re.search(r"(?<!\w)" + re.escape(fold(w).lower()) + r"(?!\w)", text):
            return True
    return False


# --- mokutil --sb-state ------------------------------------------------------------------


@dataclass
class StateClaim:
    source: str
    state: str  # on | off | unknown
    setup: bool | None = None
    mok_disabled: bool = False


def parse_sb_state(data: bytes, source: str, probs: Problems) -> list[StateClaim]:
    t = decode_text(data, source, probs)
    claims: list[StateClaim] = []
    setup: bool | None = None
    mok_disabled = False
    if not t.usable:
        return claims
    for n, line in t.lines:
        w = _words(line)
        if not w:
            continue
        if has_lookalikes(line):
            probs.add(source, "lookalike", ERROR, n, text=line.strip())
            continue
        if "setup" in w and "mode" in w:
            val = _on_off(w)
            if val is None and re.search(r"\bin setup mode\b|\bsetup mode\b", w):
                val = "off" if re.search(r"\bnot\b", w) else "on"
            if val is not None:
                if setup is not None:
                    probs.add(source, "repeated", WARNING, n, what="SetupMode")
                else:
                    setup = val == "on"
            continue
        if "mok" in w and "disabled" in w:
            mok_disabled = True
            continue
        if any(p in w for p in NOT_SUPPORTED):
            claims.append(StateClaim(source, "unknown"))
            continue
        if "secureboot" in w.replace(" ", "") or "secure boot" in w:
            val = _on_off(w)
            if val is None:
                probs.add(source, "unparsed", WARNING, n)
            else:
                claims.append(StateClaim(source, val))
            continue
        # A translated line may not keep the word SecureBoot.
        val = _on_off(w)
        if val is not None and len(w.split()) <= 3:
            claims.append(StateClaim(source, val))
    if not claims:
        probs.add(source, "no_state", WARNING)
    if len(claims) > 1:
        probs.add(source, "repeated", WARNING, what="the Secure Boot state")
    for c in claims:
        c.setup = setup
        c.mok_disabled = mok_disabled
    if mok_disabled:
        probs.add(source, "mok_disabled", WARNING)
    return claims


def _on_off(w: str) -> str | None:
    on = _has_word(w, STATE_ON)
    off = _has_word(w, STATE_OFF)
    if on and not off:
        return "on"
    if off and not on:
        return "off"
    return None


# --- certificates ----------------------------------------------------------------------


class DerError(ValueError):
    pass


def _der_tlv(buf: bytes, pos: int, depth: int) -> tuple[int, int, int, int]:
    """Return (tag, start of value, end of value, end of element)."""
    if depth > MAX_DER_DEPTH:
        raise DerError("deep")
    if pos + 2 > len(buf):
        raise DerError("short")
    tag = buf[pos]
    if tag & 0x1F == 0x1F:
        raise DerError("high tag")
    n = buf[pos + 1]
    p = pos + 2
    if n & 0x80:
        k = n & 0x7F
        if k == 0 or k > 4 or p + k > len(buf):
            raise DerError("length")
        n = int.from_bytes(buf[p : p + k], "big")
        if n < 0x80:
            raise DerError("non-minimal length")
        p += k
    end = p + n
    if end > len(buf):
        raise DerError("cut")
    return tag, p, end, end


def _der_children(buf: bytes, start: int, end: int, depth: int) -> list[tuple[int, int, int]]:
    out = []
    pos = start
    while pos < end:
        tag, vs, ve, nxt = _der_tlv(buf, pos, depth)
        out.append((tag, vs, ve))
        pos = nxt
        if len(out) > 4096:
            raise DerError("many")
    return out


OID_CN = bytes.fromhex("0603550403")


def cert_cn(der: bytes) -> str | None:
    """The CN of the subject of a DER X.509 certificate, or None."""
    tag, vs, ve, _ = _der_tlv(der, 0, 0)
    if tag != 0x30:
        raise DerError("not a sequence")
    top = _der_children(der, vs, ve, 1)
    if not top or top[0][0] != 0x30:
        raise DerError("no tbs")
    tbs = _der_children(der, top[0][1], top[0][2], 2)
    i = 0
    if tbs and tbs[0][0] == 0xA0:
        i = 1
    # serial, signature, issuer, validity, subject
    if len(tbs) < i + 5:
        raise DerError("short tbs")
    subject = tbs[i + 4]
    if subject[0] != 0x30:
        raise DerError("subject")
    cn = None
    for tag_rdn, s, e in _der_children(der, subject[1], subject[2], 3):
        if tag_rdn != 0x31:
            continue
        for tag_atv, s2, e2 in _der_children(der, s, e, 4):
            if tag_atv != 0x30:
                continue
            parts = _der_children(der, s2, e2, 5)
            if len(parts) != 2 or parts[0][0] != 0x06:
                continue
            oid = der[s2 : parts[0][2]]
            if oid != OID_CN:
                continue
            vtag, vs3, ve3 = parts[1]
            raw = der[vs3:ve3]
            cn = _decode_string(vtag, raw)
    return cn


def _decode_string(tag: int, raw: bytes) -> str:
    if tag in (0x0C,):
        return raw.decode("utf-8", "replace")
    if tag == 0x1E:
        return raw.decode("utf-16-be", "replace")
    if tag in (0x13, 0x16, 0x14, 0x12):
        return raw.decode("latin-1", "replace")
    return raw.decode("utf-8", "replace")


def cert_length(der: bytes) -> int:
    """Length of the first DER element, to cut a certificate out of a variable."""
    _, _, _, end = _der_tlv(der, 0, 0)
    return end


def clean_cn(cn: str | None) -> str | None:
    if cn is None:
        return None
    cn = "".join(ch for ch in cn if ch.isprintable() and not _is_hidden(ch))
    cn = cn.strip()
    if not cn:
        return None
    return cn[:MAX_CN]


def fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()


# --- mokutil --list-enrolled / --list-new --------------------------------------------------

KEY_HEAD = re.compile(r"^\[\s*key\s+(\d+)\s*\]\s*$", re.IGNORECASE)
FP_LINE = re.compile(r"^\s*(sha-?(1|256))\s+fingerprint\s*:\s*(.*?)\s*$", re.IGNORECASE)
SUBJECT_LINE = re.compile(r"^\s*subject\s*:\s*(.*)$", re.IGNORECASE)
HEX_BYTES = re.compile(r"^\s*(?:[0-9a-f]{2}:)*[0-9a-f]{2}:?\s*$", re.IGNORECASE)
PEM_BEGIN = "-----BEGIN CERTIFICATE-----"
PEM_END = "-----END CERTIFICATE-----"


@dataclass
class MokKey:
    sha256: str | None
    cn: str | None
    pending: str | None = None  # for --list-new: enroll | delete | None


_NEXT_ATTR = re.compile(
    r",\s*(?:CN|C|O|OU|L|ST|S|DC|UID|SN|GN|dnQualifier|serialNumber|emailAddress|E|"
    r"businessCategory|jurisdictionC|jurisdictionST|jurisdictionL|postalCode|street|"
    r"title|pseudonym|description|name)\s*=",
    re.IGNORECASE,
)


def _cn_from_subject(subject: str) -> str | None:
    # Subject: CN=Example, O=Example Org   /   Subject: O=..., CN = Example
    m = re.search(r"(?:^|[,/]\s*)CN\s*=\s*", subject)
    if not m:
        return None
    rest = subject[m.end() :]
    if rest.startswith('"'):
        end = rest.find('"', 1)
        val = rest[1:end] if end > 0 else rest[1:]
    else:
        # The next attribute starts at ", NAME="; a comma inside the CN stays.
        parts = _NEXT_ATTR.split(rest, maxsplit=1)
        val = parts[0]
    return clean_cn(val.replace("\\,", ",").replace("\\", ""))


def _norm_fp(text: str, size: int) -> str | None:
    h = text.replace(":", "").replace(" ", "").lower()
    if len(h) != size or not re.fullmatch(r"[0-9a-f]+", h):
        return None
    return h


def parse_mok_list(data: bytes, source: str, probs: Problems, pending: bool = False):
    """Keys from mokutil --list-enrolled or --list-new. Returns (keys, complete)."""
    t = decode_text(data, source, probs)
    keys: list[MokKey] = []
    if not t.usable:
        return keys, False
    blocks: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    in_pem = False
    last_hex_indent: int | None = None
    for n, line in t.lines:
        s = line.strip()
        if has_lookalikes(line) and ("fingerprint" in fold(line).lower()):
            probs.add(source, "lookalike", ERROR, n, text=s)
            continue
        m = KEY_HEAD.match(fold(s))
        if m:
            cur = {"n": n, "key": m.group(1), "sha1": None, "sha256": None, "cn": None,
                   "der": bytearray(), "pem": [], "kind": None, "bad": False, "action": None,
                   "seen": set()}  # fmt: skip
            blocks.append(cur)
            in_pem = False
            last_hex_indent = None
            continue
        if cur is None:
            low = _words(line)
            if "mok" in low and "disabled" in low:
                probs.add(source, "mok_disabled", WARNING, n)
            continue
        if s == PEM_BEGIN:
            in_pem = True
            continue
        if s == PEM_END:
            in_pem = False
            continue
        if in_pem:
            cur["pem"].append(s)
            continue
        fm = FP_LINE.match(fold(line))
        if fm:
            algo = fm.group(2)
            name = "sha256" if algo == "256" else "sha1"
            if name in cur["seen"]:
                probs.add(source, "repeated", WARNING, n, what=f"SHA-{algo} fingerprint")
                continue
            cur["seen"].add(name)
            fp = _norm_fp(fm.group(3), 64 if name == "sha256" else 40)
            if fp is None:
                probs.add(source, "bad_fp", ERROR, n, key=cur["key"])
                cur["bad"] = True
            cur[name] = fp
            continue
        sm = SUBJECT_LINE.match(line)
        if sm and cur["cn"] is None:
            cur["cn"] = _cn_from_subject(sm.group(1))
            continue
        low = s.lower()
        if pending and ("delete" in low or "erase" in low) and len(low) < 60:
            cur["action"] = "delete"
            continue
        if pending and "enroll" in low and len(low) < 60:
            cur["action"] = "enroll"
            continue
        if HEX_BYTES.match(line) and line[:1] in (" ", "\t"):
            indent = len(line) - len(line.lstrip())
            if last_hex_indent is None:
                last_hex_indent = indent
            h = s.replace(":", "")
            if len(cur["der"]) < MAX_CERT + 1:
                try:
                    cur["der"] += bytes.fromhex(h)
                except ValueError:
                    cur["bad"] = True
            continue
    complete = t.ended_with_newline
    if in_pem and blocks:
        probs.add(source, "bad_der", ERROR, blocks[-1]["n"], key=blocks[-1]["key"])
        blocks[-1]["pem"] = []
        blocks[-1]["pem_cut"] = True
    if len(blocks) > MAX_KEYS:
        probs.add(source, "too_many_keys", ERROR, limit=MAX_KEYS)
        blocks = blocks[:MAX_KEYS]
    for i, b in enumerate(blocks):
        der = bytes(b["der"])
        if der and der[0] != 0x30:
            # Hex lines of an openssl-style text dump (serial number, modulus,
            # signature), not a DER certificate.
            der = b""
        if b["pem"]:
            try:
                der = base64.b64decode("".join(b["pem"]), validate=True)
            except (binascii.Error, ValueError):
                probs.add(source, "bad_der", ERROR, b["n"], key=b["key"])
                der = b""
        sha256 = None
        cn = b["cn"]
        last = i == len(blocks) - 1
        if der:
            try:
                if len(der) > MAX_CERT:
                    raise DerError("big")
                length = cert_length(der)
                body = der[:length]
                sha256 = fingerprint(body)
                der_cn = clean_cn(cert_cn(body))
                if der_cn:
                    cn = der_cn
                if b["sha1"] and hashlib.sha1(body).hexdigest() != b["sha1"]:
                    probs.add(source, "fp_mismatch", ERROR, b["n"], key=b["key"])
                    sha256 = None
                if b["sha256"] and b["sha256"] != sha256:
                    probs.add(source, "fp_mismatch", ERROR, b["n"], key=b["key"])
                    sha256 = None
            except DerError as e:
                if last and not complete:
                    probs.add(source, "truncated", WARNING, b["n"], what="the last certificate")
                elif str(e) == "big" or len(der) > MAX_CERT:
                    probs.add(source, "cert_too_big", ERROR, b["n"], key=b["key"], limit=MAX_CERT)
                else:
                    probs.add(source, "bad_der", ERROR, b["n"], key=b["key"])
                sha256 = b["sha256"]
        else:
            sha256 = b["sha256"]
            if sha256 is None and b["sha1"] is not None:
                probs.add(source, "no_sha256", WARNING, b["n"], key=b["key"])
        if cn is None and not der:
            pass
        keys.append(MokKey(sha256, cn, b["action"] if pending else None))
    if not blocks and t.lines and not pending:
        joined = " ".join(_words(x) for _, x in t.lines)
        if "no mok" in joined or "nothing" in joined:
            pass
    return keys, complete


# --- bootctl status --------------------------------------------------------------------


@dataclass
class Bootctl:
    state: str | None = None
    setup: bool | None = None
    tpm2: str | None = None
    shim: bool | None = None


def parse_bootctl(data: bytes, source: str, probs: Problems) -> Bootctl:
    t = decode_text(data, source, probs)
    b = Bootctl()
    if not t.usable:
        return b
    seen_state = False
    seen_tpm = False
    shim_seen = False
    for n, line in t.lines:
        if has_lookalikes(line):
            probs.add(source, "lookalike", ERROR, n, text=line.strip())
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        k = _words(key)
        v = _words(value)
        if k == "secure boot":
            if seen_state:
                probs.add(source, "repeated", WARNING, n, what="Secure Boot")
                continue
            seen_state = True
            st = _on_off(v)
            if "setup" in v:
                b.setup = True
            b.state = st
            if st is None:
                probs.add(source, "unparsed", WARNING, n)
        elif k in ("tpm2 support", "tpm support"):
            if seen_tpm:
                probs.add(source, "repeated", WARNING, n, what="TPM2 Support")
                continue
            seen_tpm = True
            if v.startswith("yes"):
                b.tpm2 = "yes"
            elif v.startswith("no"):
                b.tpm2 = "no"
        elif k in ("product", "stub", "current boot loader", "current stub") and re.search(
            r"(?<![a-z])shim", v
        ):
            shim_seen = True
    if shim_seen:
        b.shim = True
    if not seen_state:
        probs.add(source, "no_state", WARNING)
    return b


# --- efi-readvar -----------------------------------------------------------------------


@dataclass
class Readvar:
    variables: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    shim: bool | None = None


VAR_HEAD = re.compile(r"^\s*variable\s+([A-Za-z0-9_\-]{1,64})\s*(?:,\s*length\s+(\d+))?", re.I)


def parse_efi_readvar(data: bytes, source: str, probs: Problems) -> Readvar:
    t = decode_text(data, source, probs)
    r = Readvar()
    if not t.usable:
        return r
    cur: str | None = None
    entry: dict[str, Any] | None = None
    in_subject = False
    for n, line in t.lines:
        if has_lookalikes(line):
            probs.add(source, "lookalike", ERROR, n, text=line.strip())
            continue
        m = VAR_HEAD.match(line)
        if m:
            cur = m.group(1)
            if cur in r.variables:
                probs.add(source, "repeated", WARNING, n, what=f"Variable {cur}")
            r.variables.setdefault(cur, [])
            entry = None
            in_subject = False
            continue
        if cur is None:
            continue
        s = line.strip()
        lm = re.match(r"^(\S+):\s*list\s+(\d+)\s*,\s*type\s+(\S+)", s, re.IGNORECASE)
        if lm:
            entry = {"type": lm.group(3).lower(), "cn": None, "der": bytearray(), "sha256": None}
            r.variables[cur].append(entry)
            in_subject = False
            continue
        if entry is None:
            if HEX_BYTES.match(line) and line[:1] in (" ", "\t"):
                pass
            continue
        if s.lower() == "subject:":
            in_subject = True
            continue
        if in_subject:
            if s.lower().startswith("issuer") or not s:
                in_subject = False
            else:
                if entry["cn"] is None and re.match(r"^CN\s*=", s):
                    entry["cn"] = clean_cn(s.split("=", 1)[1])
                continue
        sm = SUBJECT_LINE.match(line)
        if sm:
            entry["cn"] = _cn_from_subject(sm.group(1))
            continue
        if s == PEM_BEGIN:
            entry["pem"] = []
            entry["in_pem"] = True
            continue
        if s == PEM_END:
            entry["in_pem"] = False
            continue
        if entry.get("in_pem"):
            entry["pem"].append(s)
            continue
        if HEX_BYTES.match(line) and line[:1] in (" ", "\t") and len(entry["der"]) <= MAX_CERT:
            with contextlib.suppress(ValueError):
                entry["der"] += bytes.fromhex(s.replace(":", ""))
    for name, entries in r.variables.items():
        if len(entries) > MAX_KEYS:
            probs.add(source, "too_many_keys", ERROR, limit=MAX_KEYS)
            del entries[MAX_KEYS:]
        for i, e in enumerate(entries):
            der = bytes(e["der"])
            if e.get("pem"):
                try:
                    der = base64.b64decode("".join(e["pem"]), validate=True)
                except (binascii.Error, ValueError):
                    der = b""
            e["sha256"] = None
            if der and e["type"].startswith("x509"):
                try:
                    body = der[: cert_length(der)]
                    e["sha256"] = fingerprint(body)
                    cn = clean_cn(cert_cn(body))
                    if cn:
                        e["cn"] = cn
                except DerError:
                    if not (i == len(entries) - 1 and not t.ended_with_newline):
                        probs.add(source, "bad_der", WARNING, key=f"{name}[{i}]")
                    else:
                        probs.add(source, "truncated", WARNING, what=f"the last {name} entry")
            e.pop("der", None)
            e.pop("pem", None)
            e.pop("in_pem", None)
    # shim signs nothing here, but a db entry or its CN may name it
    return r


# --- EFI variables -----------------------------------------------------------------------

HEXDUMP_OFFSET = re.compile(r"^\s*[0-9a-f]{6,8}\s*[:|]?\s", re.IGNORECASE)


def parse_hex_dump(text: str) -> bytes | None:
    """Bytes from xxd, hexdump -C, od -An -tx1, or plain hex. None if not hex."""
    out = bytearray()
    digits_total = 0
    for line in text.replace("\r\n", "\n").split("\n"):
        if not line.strip():
            continue
        if re.fullmatch(r"\s*[0-9a-fA-F]{6,8}\s*", line):
            continue  # the final offset line of hexdump -C
        body = line
        m = HEXDUMP_OFFSET.match(line)
        if m and (":" in line[:12] or "|" in line or len(line.split()) > 1):
            body = line[m.end() - 1 :] if line[m.end() - 1] in ":|" else line[m.end() :]
            # xxd / hexdump -C: the ASCII column is separated by two or more spaces
            body = re.split(r"\s{2,}|\|", body.strip(), maxsplit=1)[0]
        elif m and re.fullmatch(r"\s*[0-9a-f]{7}\s+.*", line, re.IGNORECASE):
            body = line[m.end() :]
        toks = body.replace(":", " ").split()
        for tok in toks:
            if not re.fullmatch(r"[0-9a-fA-F]+", tok) or len(tok) % 2:
                return None
            digits_total += len(tok)
            out += bytes.fromhex(tok)
    if digits_total == 0:
        return None
    return bytes(out)


def looks_like_hex_text(data: bytes) -> bool:
    """A dump is ASCII text; a raw EFI variable starts with attribute bytes such as 06 or 07."""
    sample = data[:4096]
    if not sample:
        return False
    ok = all(0x20 <= c < 0x7F or c in (0x09, 0x0A, 0x0D) for c in sample)
    return ok and any(c in b"0123456789abcdefABCDEF" for c in sample)


VAR_NAMES = (
    "SecureBoot", "SetupMode", "AuditMode", "DeployedMode", "MokList", "MokListNew",
    "MokSBState", "MokListTrusted", "SbatLevel", "PK", "KEK", "db", "dbx",
)  # fmt: skip


def var_name_from_file(path: str) -> str | None:
    base = os.path.basename(path)
    base = re.sub(r"\.(hex|txt|dump|bin)$", "", base, flags=re.IGNORECASE)
    name = base.split("-", 1)[0]
    for v in VAR_NAMES:
        if name.lower() == v.lower():
            return v
    return None


@dataclass
class Efivar:
    name: str
    value: bytes


def parse_efivar(data: bytes, source: str, name: str | None, probs: Problems) -> Efivar | None:
    if name is None:
        probs.add(source, "unknown_var", ERROR, name="?")
        return None
    if looks_like_hex_text(data) and not data.startswith(b"\x06\x00") and len(data) != 5:
        text = data.decode("ascii", "replace")
        raw = parse_hex_dump(text)
        if raw is None:
            # count digits to tell odd length from other garbage
            digits = sum(c in "0123456789abcdefABCDEF" for c in text)
            probs.add(source, "odd_hex" if digits % 2 else "bad_hex")
            return None
        data = raw
    elif not data:
        probs.add(source, "short_var")
        return None
    if len(data) < 5:
        probs.add(source, "short_var")
        return None
    return Efivar(name, data[4:])


# EFI_CERT_X509_GUID a159c0a5-e494-a74a-87b5-ab155c2bf072, as stored (little endian first)
X509_SIG_GUID = bytes.fromhex("a5c059a1e4944aa787b5ab155c2bf072")


# --- SBAT ----------------------------------------------------------------------------------


@dataclass
class Sbat:
    version: int
    date: int

    @property
    def current(self) -> bool:
        # "sbat,1,2024010900": 1 is the version of the SBAT format, the date is the level.
        return self.date >= SBAT_CURRENT_DATE


SBAT_LINE = re.compile(r"^\s*sbat\s*,\s*(\d{1,3})\s*,\s*(\d{8,10})\s*(?:,.*)?$")


def parse_sbat_text(lines: Sequence[tuple[int, str]], source: str, probs: Problems) -> Sbat | None:
    found: Sbat | None = None
    for n, line in lines:
        w = fold(line).strip()
        if not w.lower().startswith("sbat"):
            continue
        if has_lookalikes(line):
            probs.add(source, "lookalike", ERROR, n, text=w)
            continue
        m = SBAT_LINE.match(w)
        if not m:
            if w.lower().startswith("sbat,"):
                probs.add(source, "sbat_bad", WARNING, n)
            continue
        s = Sbat(int(m.group(1)), int(m.group(2)))
        if found is not None:
            probs.add(source, "repeated", WARNING, n, what="the SBAT level")
            continue
        found = s
    return found


def parse_list_sbat(data: bytes, source: str, probs: Problems) -> Sbat | None:
    t = decode_text(data, source, probs)
    if not t.usable:
        return None
    s = parse_sbat_text(t.lines, source, probs)
    if s is None and t.lines:
        joined = " ".join(_words(x) for _, x in t.lines)
        if "fail" in joined or "error" in joined or "not" in joined:
            return None
        probs.add(source, "sbat_none", WARNING)
    return s


def sbat_from_var(value: bytes, source: str, probs: Problems) -> Sbat | None:
    try:
        text = value.decode("ascii")
    except UnicodeDecodeError:
        probs.add(source, "sbat_bad", WARNING, 0)
        return None
    lines = [(i, x) for i, x in enumerate(text.split("\n"), 1)]
    return parse_sbat_text(lines, source, probs)


# --- the shim list ---------------------------------------------------------------------

SHIM_FILE = re.compile(r"^(shim[a-z0-9]*\.efi|shim\.efi)$", re.IGNORECASE)


def parse_shim_list(data: bytes, source: str, probs: Problems) -> bool | None:
    t = decode_text(data, source, probs)
    if not t.usable:
        return None
    for _, line in t.lines:
        for tok in re.split(r"[\s/\\:]+", fold(line)):
            if SHIM_FILE.match(tok):
                return True
    return False


# --- MokList as an EFI variable (signature lists) ---------------------------------------


def moklist_from_var(value: bytes, source: str, probs: Problems) -> list[MokKey]:
    keys: list[MokKey] = []
    pos = 0
    while pos < len(value):
        if len(keys) >= MAX_KEYS:
            probs.add(source, "too_many_keys", ERROR, limit=MAX_KEYS)
            break
        if pos + 28 > len(value):
            probs.add(source, "truncated", WARNING, what="a signature list header is cut off")
            break
        guid = value[pos : pos + 16]
        size, hdr, sig = (
            int.from_bytes(value[pos + 16 : pos + 20], "little"),
            int.from_bytes(value[pos + 20 : pos + 24], "little"),
            int.from_bytes(value[pos + 24 : pos + 28], "little"),
        )
        if size < 28 or sig < 16 or pos + size > len(value) or 28 + hdr > size:
            probs.add(source, "truncated", WARNING, what="a signature list is cut off or invalid")
            break
        body_start = pos + 28 + hdr
        p = body_start
        while p + sig <= pos + size:
            data = value[p + 16 : p + sig]
            if guid == X509_SIG_GUID:
                try:
                    body = data[: cert_length(data)]
                    keys.append(MokKey(fingerprint(body), clean_cn(cert_cn(body))))
                except DerError:
                    probs.add(source, "bad_der", ERROR, key=str(len(keys) + 1))
                    keys.append(MokKey(None, None))
            p += sig
        pos += size
    return keys


def _mokutil_reached_shim(data: bytes) -> bool:
    """True when mokutil output shows it read the MOK list (so shim is in use)."""
    if b"\x00" in data[:MAX_FILE]:
        return False
    text = fold(data[:MAX_FILE].decode("utf-8", "replace")).lower()
    if any(w in text for w in ("fail", "error", "not supported", "unable", "cannot")):
        return False
    return bool(re.search(r"\[\s*key\s+\d+\s*\]", text)) or "moklist" in text or ("no mok" in text)


# --- putting it together -----------------------------------------------------------------

INPUT_KINDS = (
    "sb-state", "list-enrolled", "list-new", "list-sbat", "bootctl", "efi-readvar", "shim",
)  # fmt: skip


@dataclass
class Inputs:
    files: list[tuple[str, str, str | None]] = field(default_factory=list)  # kind, path, var name


def build_report(inputs: Sequence[tuple[str, str, bytes]]) -> dict[str, Any]:
    """inputs: (kind, label, bytes). kind is one of INPUT_KINDS or "efivar:<name>"."""
    probs = Problems()
    states: list[tuple[str, str]] = []  # (source, on/off)
    setups: list[tuple[str, bool]] = []
    audits: list[tuple[str, bool]] = []
    shims: list[tuple[str, bool]] = []
    mok: list[MokKey] | None = None
    mok_var: list[MokKey] | None = None
    pending: list[MokKey] | None = None
    sbats: list[tuple[str, Sbat]] = []
    tpm2: str | None = None
    db_shas: set[str] = set()
    used = []
    for kind, label, data in inputs:
        used.append(label)
        if kind == "sb-state":
            for c in parse_sb_state(data, label, probs):
                if c.state in ("on", "off"):
                    states.append((label, c.state))
                if c.setup is not None:
                    setups.append((label, c.setup))
        elif kind == "list-enrolled":
            keys, _ = parse_mok_list(data, label, probs)
            mok = (mok or []) + keys
            if _mokutil_reached_shim(data):
                shims.append((label, True))
        elif kind == "list-new":
            keys, _ = parse_mok_list(data, label, probs, pending=True)
            pending = (pending or []) + keys
            if keys:
                probs.add(label, "pending", WARNING, count=len(keys))
        elif kind == "list-sbat":
            s = parse_list_sbat(data, label, probs)
            if s:
                sbats.append((label, s))
        elif kind == "bootctl":
            b = parse_bootctl(data, label, probs)
            if b.state:
                states.append((label, b.state))
            if b.setup is not None:
                setups.append((label, b.setup))
            if b.tpm2:
                tpm2 = b.tpm2
            if b.shim:
                shims.append((label, True))
        elif kind == "efi-readvar":
            r = parse_efi_readvar(data, label, probs)
            if mok is None and "MokList" in r.variables:
                mok = [MokKey(e["sha256"], e["cn"]) for e in r.variables["MokList"]]
            for e in r.variables.get("db", []):
                if e["sha256"]:
                    db_shas.add(e["sha256"])
        elif kind == "shim":
            v = parse_shim_list(data, label, probs)
            if v is not None:
                shims.append((label, v))
        elif kind.startswith("efivar:"):
            name = kind.split(":", 1)[1]
            var = parse_efivar(data, label, name or None, probs)
            if var is None:
                continue
            v = var.value
            if var.name in ("SecureBoot", "SetupMode", "AuditMode", "DeployedMode", "MokSBState"):
                if len(v) != 1:
                    probs.add(label, "bad_value", ERROR, name=var.name, value=f"({len(v)} bytes)")
                    continue
                if v[0] not in (0, 1):
                    probs.add(label, "bad_value", ERROR, name=var.name, value=str(v[0]))
                    continue
                flag = v[0] == 1
                if var.name == "SecureBoot":
                    states.append((label, "on" if flag else "off"))
                elif var.name == "SetupMode":
                    setups.append((label, flag))
                elif var.name == "AuditMode":
                    audits.append((label, flag))
            elif var.name == "SbatLevel":
                s = sbat_from_var(v, label, probs)
                if s:
                    sbats.append((label, s))
            elif var.name == "MokList":
                mok_var = moklist_from_var(v, label, probs)
            elif var.name == "MokListNew":
                keys = moklist_from_var(v, label, probs)
                pending = (pending or []) + keys
                if keys:
                    probs.add(label, "pending", WARNING, count=len(keys))

    def agree(claims: list[tuple[str, Any]], what: str) -> Any:
        vals = {v for _, v in claims}
        if not vals:
            return None
        if len(vals) > 1:
            probs.add(", ".join(sorted({s for s, _ in claims})), "conflict", ERROR, what=what,
                      values=", ".join(sorted(_yn(v) for v in vals)))  # fmt: skip
            return "conflict"
        return vals.pop()

    st = agree(states, "the Secure Boot state")
    setup = agree(setups, "SetupMode")
    audit = agree(audits, "AuditMode")
    if setup is True:
        state = "setup"
    elif st in ("on", "off"):
        state = st
    else:
        state = "unknown"
    if audit is True and state != "setup":
        state = "unknown"

    if mok is None and mok_var is not None:
        mok = mok_var

    shim: bool | None = None
    if any(v for _, v in shims):
        shim = True
    elif shims:
        shim = False
    if shim is None and mok:
        # MOK keys are kept by shim, so enrolled keys mean shim was in the chain.
        shim = True

    sbat_level = None
    sbat_current: bool | None = None
    if sbats:
        levels = {(s.version, s.date) for _, s in sbats}
        if len(levels) > 1:
            probs.add(", ".join(s for s, _ in sbats), "conflict", ERROR, what="the SBAT level",
                      values=", ".join(f"sbat,{v},{d}" for v, d in sorted(levels)))  # fmt: skip
        else:
            s = sbats[0][1]
            sbat_level = f"sbat,{s.version},{s.date}"
            sbat_current = s.current

    pcr7: bool | None
    if state in ("off", "setup") or tpm2 == "no":
        pcr7 = False
    elif state == "on" and tpm2 == "yes":
        pcr7 = True
    else:
        pcr7 = None

    return {
        "version": VERSION,
        "secure_boot": state,
        "setup_mode": None if setup in (None, "conflict") else setup,
        "audit_mode": None if audit in (None, "conflict") else audit,
        "shim_present": shim,
        "mok_keys": [{"sha256": k.sha256, "cn": k.cn} for k in (mok or [])],
        "mok_keys_known": mok is not None,
        "mok_pending": None if pending is None else len(pending),
        "sbat": {"level": sbat_level, "current": sbat_current},
        "tpm2": tpm2,
        "tpm_pcr7_binding_possible": pcr7,
        "inputs": used,
        "problems": [
            {"source": p.source, "line": p.line, "code": p.code, "severity": p.severity}
            for p in probs.items
        ],
        "_problems": probs,
    }


def _yn(v: Any) -> str:
    if v is True or v == "on":
        return "on" if v == "on" else "yes"
    if v is False or v == "off":
        return "off" if v == "off" else "no"
    return str(v)


# --- command line ----------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{shown(self.prog, 80)}: error: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def _flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="secureboot_report.py",
        description=(
            "Make a Secure Boot report from recorded text output of mokutil, bootctl and"
            " efi-readvar and from EFI variable dumps. Runs no commands."
            " Switched off unless VILNA_SECUREBOOT_REPORT=1."
        ),
    )
    p.add_argument("command", choices=("report", "advice"))
    p.add_argument("--sb-state", metavar="FILE")
    p.add_argument("--list-enrolled", metavar="FILE")
    p.add_argument("--list-new", metavar="FILE")
    p.add_argument("--list-sbat", metavar="FILE")
    p.add_argument("--bootctl", metavar="FILE")
    p.add_argument("--efi-readvar", metavar="FILE")
    p.add_argument("--shim", metavar="FILE", help="a list of files on the EFI system partition")
    p.add_argument(
        "--efivar",
        metavar="[NAME=]FILE",
        action="append",
        default=[],
        help="an EFI variable: raw bytes or a hex dump; NAME or the file name tells which",
    )
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--lang", help="language of the messages, one of the 15")
    p.add_argument("--localedir", help="where the gettext catalogues are")
    p.add_argument("--strict", action="store_true", help="warnings also give exit code 1")
    p.add_argument("--advice-lang", choices=ADVICE_LANGUAGES, default="en")
    p.add_argument(
        "--for-report",
        action="store_true",
        help="advice: only the tips that fit the report made from the inputs",
    )
    return p


DIR_NAMES = {
    "sb-state": "sb-state", "mokutil-sb-state": "sb-state",
    "list-enrolled": "list-enrolled", "mokutil-list-enrolled": "list-enrolled",
    "list-new": "list-new", "mokutil-list-new": "list-new",
    "list-sbat": "list-sbat", "mokutil-list-sbat": "list-sbat",
    "bootctl": "bootctl", "bootctl-status": "bootctl",
    "efi-readvar": "efi-readvar", "shim": "shim", "esp-files": "shim",
}  # fmt: skip


def _yn_text(v: Any, t: Translator) -> str:
    if v is None:
        return t(M["unknown"])
    return t(M["yes"]) if v else t(M["no"])


def text_report(rep: Mapping[str, Any], t: Translator) -> str:
    lines = []
    st = rep["secure_boot"]
    lines.append(f"{t(M['label_state'])}: {st}")
    lines.append(f"{t(M['label_setup'])}: {_yn_text(rep['setup_mode'], t)}")
    lines.append(f"{t(M['label_shim'])}: {_yn_text(rep['shim_present'], t)}")
    keys = rep["mok_keys"]
    if rep["mok_keys_known"]:
        lines.append(f"{t(M['label_mok'])}: {len(keys)}")
        for k in keys:
            lines.append(
                t(M["key_line"]).format(
                    sha256=k["sha256"] or t(M["unknown"]),
                    cn=shown(k["cn"]) if k["cn"] else t(M["unknown"]),
                )
            )
    else:
        lines.append(f"{t(M['label_mok'])}: {t(M['unknown'])}")
    pend = rep["mok_pending"]
    lines.append(f"{t(M['label_pending'])}: {t(M['unknown']) if pend is None else pend}")
    lines.append(f"{t(M['label_sbat'])}: {_yn_text(rep['sbat']['current'], t)}")
    tpm = rep["tpm2"]
    lines.append(f"{t(M['label_tpm'])}: {t(M['unknown']) if tpm is None else t(M[tpm])}")
    lines.append(f"{t(M['label_pcr7'])}: {_yn_text(rep['tpm_pcr7_binding_possible'], t)}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    t = ENGLISH
    if args.lang is not None:
        if args.lang not in LANGUAGES:
            print(_fmt(ENGLISH(M["bad_lang"]), {"langs": ", ".join(LANGUAGES)}), file=sys.stderr)
            return 2
        t = Translator(args.lang, args.localedir)
    if not _flag_on(env):
        print(t(M["switched_off"]), file=sys.stderr)
        return 2

    wanted: list[tuple[str, str, str | None]] = []
    for kind in INPUT_KINDS:
        path = getattr(args, kind.replace("-", "_"))
        if path is not None:
            wanted.append((kind, path, None))
    for spec in args.efivar:
        name = None
        path = spec
        head = spec.split("=", 1)[0]
        if "=" in spec and any(v.lower() == head.lower() for v in VAR_NAMES):
            name, path = spec.split("=", 1)
            match = [v for v in VAR_NAMES if v.lower() == name.lower()]
            name = match[0] if match else ""
        if name is None:
            name = var_name_from_file(path) or ""
        wanted.append(("efivar:" + name, path, name))

    if args.command == "advice" and not args.for_report:
        if wanted:
            print("advice takes inputs only with --for-report", file=sys.stderr)
            return 2
        print("\n".join(f"- {a}" for a in ADVICE[args.advice_lang]))
        return 0
    if not wanted:
        print(t(M["no_input"]), file=sys.stderr)
        return 2

    loaded = []
    total = 0
    for kind, path, _ in wanted:
        try:
            data = read_bytes(path)
        except InputError as e:
            msg = _fmt(t(M.get(e.key, e.key)), e.params)
            print(f"{shown(path, 300)}: {msg}", file=sys.stderr)
            return 2
        total += len(data)
        if total > MAX_TOTAL:
            print(_fmt(t(M["total_big"]), {"limit": MAX_TOTAL}), file=sys.stderr)
            return 2
        loaded.append((kind, path, data))

    try:
        rep = build_report(loaded)
    except InputError as e:
        print(_fmt(t(M.get(e.key, e.key)), e.params), file=sys.stderr)
        return 2
    probs: Problems = rep.pop("_problems")
    errors = probs.errors
    warnings = probs.warnings + (1 if probs.dropped else 0)
    code = 1 if errors or (args.strict and warnings) else 0

    if args.command == "advice":
        tips = list(ADVICE[args.advice_lang])
        if not rep["mok_pending"]:
            pass
        print("\n".join(f"- {a}" for a in tips))
        return code

    if args.json:
        out = dict(rep)
        out["problems"] = [
            {
                "source": p.source,
                "line": p.line,
                "code": p.code,
                "severity": p.severity,
                "message": _fmt(
                    t(M.get(p.code, p.code)), {k: shown(v) for k, v in p.params.items()}
                ),
            }
            for p in probs.items
        ]
        out["more_problems"] = probs.dropped
        out["exit"] = code
        print(json.dumps(out, ensure_ascii=True, sort_keys=True, indent=None))
    else:
        print(text_report(rep, t))
        if probs.items:
            print(t(M["problems_head"]), file=sys.stderr)
            for p in probs.items:
                print(format_problem(p, t), file=sys.stderr)
        print(t(M["summary"]).format(errors=errors, warnings=warnings), file=sys.stderr)
    return code


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
