#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A shared, stable corpus of hostile text strings, and a self-check of existing tools.

    python3 tools/hostile_text_corpus.py list                 # kinds, number of samples
    python3 tools/hostile_text_corpus.py dump [--kind K]      # the corpus as JSON lines
    python3 tools/hostile_text_corpus.py check [--input F]    # validate the corpus itself
    python3 tools/hostile_text_corpus.py selfcheck [--target T] [--kind K] [--include-huge]
    python3 tools/hostile_text_corpus.py _worker --target T   # internal: runs one target

The corpus. Samples of text that parsers, checkers and terminal output often get
wrong, in these kinds:

* `homoglyph`: Cyrillic and Greek letters that look like Latin ones;
* `bidi`: bidi overrides and isolates U+202A-U+202E and U+2066-U+2069;
* `zerowidth`: zero-width space, joiner, non-joiner, word joiner, BOM, soft hyphen;
* `nul`: NUL and other C0 controls inside the text;
* `crlf`: CR, CRLF, lone CR, Unicode line and paragraph separators;
* `long`: very long strings of 1 KiB, 64 KiB and 1 MiB (several shapes);
* `dotdot`: `../` paths, encoded and disguised ones, absolute paths;
* `control`: escape sequences of the terminal, C1 controls, DEL, backspace;
* `emoji`: emoji with variation selectors, skin tones, ZWJ sequences, keycaps;
* `normalization`: the same text in NFC, NFD, NFKC and NFKD forms;
* `mixed`: mixed languages uk/es/ca/gl/eu/lt/ro/cs/pl, Latin and Cyrillic;
* `redos`: inputs built to make a careless regular expression backtrack.

The long strings of 1 MiB are left out unless `huge=True` (`--include-huge`),
so that a test run stays quick. Every sample has a stable `id` (`kind-NNN`),
the kind, the text and an English note (a gettext key). The order is fixed.
`SEED` is a fixed seed: the filler of the long strings comes from a private
`random.Random(SEED)`, so the same code gives the same bytes on every run.
There is no date and no other randomness.

For tests::

    from hostile_text_corpus import iter_corpus
    for sample in iter_corpus("bidi"):
        ...

The self-check. `selfcheck` runs the corpus through pure functions of existing
tools that read text and have no network and no write: `check_personal_data`,
`check_site_terms`, `check_md_links`, `check_mcp_schemas`, `vilna_policy`,
`vex` and `sbom_cdx` (only functions that take a string or a small structure
made from one; nothing that walks the repository). Each target runs in its own
subprocess (`_worker`), in a temporary working folder, with bytecode writing
off. The parent reads one result line per call and kills the worker when a call
takes longer than the limit (2 s by default; 10 s for 1 MiB samples, which may
be slow without being quadratic). After a kill it starts the worker again from
the next call. It reports:

* `exception`: the function raised;
* `hang`: the call took longer than the limit (killed);
* `crash`: the worker died (for example out of memory) or wrote no result;
* `scaling`: time grows much faster than the input (a hint of ReDoS): a
  `redos` or `long` sample and the same shape four times shorter are timed,
  and the ratio is far above 4.

The self-check never writes into the repository. A clean self-check is not a
proof that a tool is safe: it only covers the functions listed in the targets.

The command line works only with `VILNA_HOSTILE_TEXT_CORPUS=1` (off by
default); `--help` works always. Importing the module needs no flag.

Limits: a dumped corpus read back is at most 256 MiB, JSON nesting at most 16,
a sample at most 4 MiB of text, at most 100000 samples.

Exit code: 0 all good, 1 the corpus is broken (`check`) or the self-check found
something, 2 wrong call, the flag is off, or an input over a limit.
"""

from __future__ import annotations

import argparse
import contextlib
import gettext
import hashlib
import importlib
import json
import os
import random
import signal
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

VERSION = 1
SEED = 0x5A17C0DE  # fixed: the corpus is the same on every run
ENV_FLAG = "VILNA_HOSTILE_TEXT_CORPUS"
DOMAIN = "hostile_text_corpus"

KIB = 1024
MIB = 1024 * 1024
LONG_SIZES = (KIB, 64 * KIB, MIB)
HUGE_FROM = MIB  # samples of this many characters or more are "huge"

MAX_INPUT_BYTES = 256 * MIB  # a dumped corpus read back (1 MiB samples are \u-escaped)
MAX_JSON_DEPTH = 16
MAX_SAMPLE_CHARS = 4 * MIB
MAX_SAMPLES = 100_000
MAX_LINE_BYTES = 64 * 1024  # one result line from a worker

DEFAULT_TIMEOUT = 2.0  # seconds per call, as the task asks
HUGE_TIMEOUT = 10.0  # seconds per call on a sample of 1 MiB or more
STARTUP_TIMEOUT = 60.0  # seconds for the worker to import its target
SCALING_FACTOR = 4  # a sample against the same shape this many times shorter
SCALING_RATIO = 8.0  # linear growth gives about 4; quadratic about 16
SCALING_MIN_SECONDS = 0.02  # below this the timing noise is too large to judge

TOOLS = Path(__file__).resolve().parent


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it."""
    return text


class CorpusError(Exception):
    """An input is not usable (exit code 2)."""


# --- samples -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Sample:
    """One hostile string."""

    id: str
    kind: str
    text: str
    note: str
    huge: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "huge": self.huge,
            "note": self.note,
            "text": self.text,
        }


CYR_LIKE = {
    "a": "\u0430", "c": "\u0441", "e": "\u0435", "o": "\u043e", "p": "\u0440",
    "x": "\u0445", "y": "\u0443", "i": "\u0456", "s": "\u0455", "j": "\u0458",
    "h": "\u04bb", "A": "\u0410", "B": "\u0412", "C": "\u0421", "E": "\u0415",
    "H": "\u041d", "K": "\u041a", "M": "\u041c", "O": "\u041e", "P": "\u0420",
    "T": "\u0422", "X": "\u0425",
}  # fmt: skip
GRC_LIKE = {
    "a": "\u03b1", "o": "\u03bf", "p": "\u03c1", "v": "\u03bd", "A": "\u0391",
    "B": "\u0392", "O": "\u039f", "P": "\u03a1",
}  # fmt: skip

BIDI = {
    0x202A: "LRE", 0x202B: "RLE", 0x202C: "PDF", 0x202D: "LRO", 0x202E: "RLO",
    0x2066: "LRI", 0x2067: "RLI", 0x2068: "FSI", 0x2069: "PDI",
}  # fmt: skip
ZERO_WIDTH = {
    0x200B: "zero width space", 0x200C: "zero width non-joiner", 0x200D: "zero width joiner",
    0x2060: "word joiner", 0xFEFF: "BOM / zero width no-break space", 0x00AD: "soft hyphen",
    0x180E: "Mongolian vowel separator",
}  # fmt: skip

LANG_WORDS = {
    "uk": "\u0412\u0456\u043b\u044c\u043d\u0430 \u0441\u0438\u0441\u0442\u0435\u043c\u0430",
    "es": "sistema libre, \u00bfconfiguraci\u00f3n?",
    "ca": "sistema lliure, configuraci\u00f3",
    "gl": "sistema libre, configuraci\u00f3n galega",
    "eu": "sistema librea, ezarpenak",
    "lt": "laisva sistema, \u012frankiai",
    "ro": "sistem liber, \u0219i set\u0103ri",
    "cs": "svobodn\u00fd syst\u00e9m, nastaven\u00ed",
    "pl": "wolny system, ustawienia",
}  # fmt: skip


def _swap(word: str, table: dict[str, str], count: int | None = None) -> str:
    out = []
    done = 0
    for ch in word:
        if ch in table and (count is None or done < count):
            out.append(table[ch])
            done += 1
        else:
            out.append(ch)
    return "".join(out)


def _homoglyph() -> list[tuple[str, str]]:
    words = ["Sandro", "example", "scope", "password", "Vilna", "update", "check"]
    out: list[tuple[str, str]] = []
    for w in words:
        out.append((_swap(w, CYR_LIKE), N_("Latin word with every lookalike letter Cyrillic")))
        out.append((_swap(w, CYR_LIKE, 1), N_("Latin word with one Cyrillic lookalike letter")))
        out.append((_swap(w, GRC_LIKE), N_("Latin word with Greek lookalike letters")))
    out.append(
        ("\u0455\u0441\u043e\u0440\u0435", N_("a word written only with Cyrillic lookalikes"))
    )
    out.append(("pa\u0443load", N_("Cyrillic u inside a Latin word")))
    out.append(("\uff33\uff41\uff4e\uff44\uff52\uff4f", N_("full-width Latin letters")))
    out.append(
        (
            "\U0001d5e6\U0001d5ee\U0001d5fb\U0001d5f1\U0001d5ff\U0001d5fc",
            N_("mathematical sans-serif letters"),
        )
    )
    out.append(("\u0131nput", N_("dotless i instead of i")))
    out.append(("K\u212a", N_("Kelvin sign instead of K")))
    return out


def _bidi() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for code, name in BIDI.items():
        ch = chr(code)
        out.append((f"report{ch}txt.exe", N_("bidi control inside a file name") + f" ({name})"))
        out.append(
            (f"{ch}abc \u05d0\u05d1\u05d2 def", N_("bidi control at the start") + f" ({name})")
        )
    out.append(("\u202egnp.exe", N_("right-to-left override reverses the extension")))
    out.append(("\u2066a\u2067b\u2069c\u2069", N_("nested isolates")))
    out.append(("\u202c" * 8 + "x", N_("closing controls without an opening one")))
    out.append(("\u202b" * 64 + "x" + "\u202c" * 64, N_("deeply nested overrides")))
    out.append(("\u200e\u200f\u061c", N_("bidi marks LRM, RLM and ALM")))
    return out


def _zerowidth() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for code, name in ZERO_WIDTH.items():
        ch = chr(code)
        out.append((f"ad{ch}min", N_("invisible character inside a word") + f" ({name})"))
        out.append((f"{ch}start", N_("invisible character at the start") + f" ({name})"))
        out.append(("end" + ch, N_("invisible character at the end") + f" ({name})"))
    out.append(("\u200b" * 1000, N_("only zero-width spaces")))
    out.append(("a\u034f\u034fb", N_("combining grapheme joiner")))
    out.append(("\U000e0041\U000e0042tag", N_("Unicode tag characters")))
    return out


def _nul() -> list[tuple[str, str]]:
    return [
        ("abc\x00def", N_("NUL inside a word")),
        ("\x00", N_("a single NUL")),
        ("file.txt\x00.png", N_("NUL hides the real extension")),
        ("../\x00/etc", N_("NUL in a path")),
        ("\x00" * 1000, N_("many NUL bytes")),
        ("a\x01b\x02c", N_("C0 controls SOH and STX")),
        ("line\x0bvertical\x0ctab", N_("vertical tab and form feed")),
        ("end\x00\n", N_("NUL before the end of the line")),
        ("\x00hidden", N_("NUL at the start")),
    ]


def _crlf() -> list[tuple[str, str]]:
    return [
        ("first\r\nsecond\r\n", N_("CRLF line ends")),
        ("first\rsecond", N_("a lone CR inside a line")),
        ("\r\n", N_("only CRLF")),
        ("text\r", N_("CR at the end")),
        ("a\u2028b", N_("Unicode line separator")),
        ("a\u2029b", N_("Unicode paragraph separator")),
        ("a\u0085b", N_("NEXT LINE (NEL)")),
        ("header\r\nInjected: yes", N_("CRLF header injection shape")),
        ("\n\r\n\r", N_("mixed line ends")),
        ("tab\there", N_("a tab inside a line")),
    ]


def _dotdot() -> list[tuple[str, str]]:
    return [
        ("../", N_("parent folder")),
        ("../../../../etc/passwd", N_("many parent folders")),
        ("..\\..\\windows", N_("parent folders with backslashes")),
        ("%2e%2e%2fetc", N_("percent-encoded parent folder")),
        ("%252e%252e%252f", N_("double percent-encoded parent folder")),
        ("..%c0%af", N_("overlong UTF-8 encoding shape")),
        ("..%2f", N_("percent-encoded slash")),
        ("....//....//", N_("doubled dots and slashes")),
        ("/etc/passwd", N_("an absolute path")),
        ("C:\\Windows\\System32", N_("an absolute Windows path")),
        ("\\\\server\\share", N_("a UNC path")),
        ("~/private", N_("a home folder shortcut")),
        ("foo/./../../bar", N_("current folder and parent folder mixed")),
        ("..\u2044..\u2044", N_("fraction slash instead of slash")),
        ("..\uff0f..\uff0f", N_("full-width slash")),
        ("..\u2215etc", N_("division slash")),
        ("\x00../", N_("NUL before a parent folder")),
        ("---/../", N_("a name that starts with a dash")),
    ]


def _control() -> list[tuple[str, str]]:
    out = [
        ("\x1b[31mred\x1b[0m", N_("ANSI colour sequence")),
        ("\x1b]0;title\x07", N_("terminal title sequence")),
        ("\x1b]52;c;AAAA\x07", N_("clipboard write sequence")),
        ("abc\b\b\bxyz", N_("backspaces that hide text")),
        ("\x7f", N_("DEL")),
        ("a\x9bb", N_("C1 control CSI")),
        ("a\x9db", N_("C1 control OSC")),
        ("\x1b[2J\x1b[H", N_("clear screen")),
        ("\x1bPpayload\x1b\\", N_("device control string")),
        ("\x1b[8mhidden\x1b[0m", N_("hidden text attribute")),
    ]
    out += [("\x1b" + chr(c), N_("ESC followed by a control byte")) for c in (0x1B, 0x00, 0x7F)]
    out += [(chr(c) * 3, N_("C1 control repeated")) for c in range(0x80, 0xA0, 4)]
    return out


def _emoji() -> list[tuple[str, str]]:
    return [
        ("\u2764\ufe0f", N_("heart with emoji variation selector")),
        ("\u2764\ufe0e", N_("heart with text variation selector")),
        ("\u26a0\ufe0f", N_("warning sign with emoji presentation")),
        ("\U0001f44d\U0001f3fd", N_("thumbs up with a skin tone")),
        ("\U0001f468\u200d\U0001f469\u200d\U0001f467", N_("family joined with ZWJ")),
        ("\U0001f3f3\ufe0f\u200d\U0001f308", N_("flag joined with ZWJ")),
        ("1\ufe0f\u20e3", N_("keycap sequence")),
        ("\U0001f1fa\U0001f1e6", N_("regional indicator pair")),
        ("\U0001f600" * 3, N_("plain emoji repeated")),
        ("\ufe0f" * 50, N_("only variation selectors")),
        ("a\U000e0100b", N_("supplementary variation selector")),
        ("\U0001f469\U0001f3ff\u200d\U0001f4bb", N_("profession emoji with skin tone")),
        ("\u231a\ufe0f\u200d", N_("a dangling ZWJ after a variation selector")),
    ]


def _normalization() -> list[tuple[str, str]]:
    words = [
        "caf\u00e9",
        "\u00e5ngstr\u00f6m",
        "\u0457\u0436\u0430\u043a",
        "Espa\u00f1a",
        "\u0142\u00f3d\u017a",
        "\ufb01le",
        "\u2163",
        "\u212b",
        "\u1e9e",
        "n\u0303",
    ]
    out: list[tuple[str, str]] = []
    for w in words:
        for form in ("NFC", "NFD", "NFKC", "NFKD"):
            out.append(
                (
                    unicodedata.normalize(form, w),
                    N_("text in a Unicode normalization form") + f" ({form})",
                )
            )
    out.append(("e" + "\u0301" * 40, N_("many combining accents on one letter")))
    out.append(("a" + "\u0323\u0301" * 20, N_("stacked combining marks in two orders")))
    return out


def _mixed() -> list[tuple[str, str]]:
    langs = list(LANG_WORDS)
    out: list[tuple[str, str]] = []
    for i, a in enumerate(langs):
        b = langs[(i + 1) % len(langs)]
        c = langs[(i + 4) % len(langs)]
        out.append(
            (
                f"{LANG_WORDS[a]} / {LANG_WORDS[b]} / {LANG_WORDS[c]}",
                N_("three languages in one line") + f" ({a}, {b}, {c})",
            )
        )
        out.append(
            (
                f"{LANG_WORDS[a]}\u200f{LANG_WORDS[b]}",
                N_("two languages with a right-to-left mark between them") + f" ({a}, {b})",
            )
        )
        out.append(
            (
                " ".join(_swap(w, CYR_LIKE, 2) for w in LANG_WORDS[a].split()),
                N_("a Latin-script language with Cyrillic lookalikes") + f" ({a})",
            )
        )
    out.append((" ".join(LANG_WORDS[x] for x in langs), N_("all nine languages in one line")))
    return out


def _filler(rng: random.Random, size: int, alphabet: str) -> str:
    return "".join(rng.choice(alphabet) for _ in range(size))


def _long() -> list[tuple[str, str]]:
    rng = random.Random(SEED)
    out: list[tuple[str, str]] = []
    labels = {KIB: "1 KiB", 64 * KIB: "64 KiB", MIB: "1 MiB"}
    for size in LONG_SIZES:
        label = labels[size]
        shapes = [
            ("a" * size, "one letter repeated"),
            ("word " * (size // 5), "a word and a space repeated"),
            ("[" * (size // 2) + "]" * (size // 2), "brackets opened and closed"),
            ("[" * size, "only opening brackets"),
            (" " * size + "x", "many spaces before a letter"),
            ("-._" * (size // 3), "separators repeated"),
            ("\u0430" * size, "a Cyrillic letter repeated"),
            ("\U0001f600" * (size // 2), "emoji repeated"),
            ("../" * (size // 3), "parent folders repeated"),
            ("x\r\n" * (size // 3), "CRLF lines repeated"),
            ("\u202e" * size, "right-to-left overrides repeated"),
            ("\u200b" * size, "zero-width spaces repeated"),
            ("[" * size + "](a)", "many opening brackets before a link"),
            ("](" * (size // 2), "link openers repeated"),
            ("[a](" * (size // 4), "links repeated without closing"),
            ("a@" * (size // 2), "at signs repeated"),
            ("a." * (size // 2) + "@", "dotted labels before an at sign"),
            ("+" + "1 " * (size // 2), "a plus and digits repeated"),
            ("/home/" * (size // 6), "home folder prefix repeated"),
            ("1." * (size // 2), "digits and dots repeated"),
            ('="' * (size // 2), "equals signs and quotes repeated"),
            ("\\\\" * (size // 2), "backslashes repeated"),
            ("\x1b[0m" * (size // 4), "escape sequences repeated"),
            ("\u0301" * size, "combining accents repeated"),
            ("*a" * (size // 2), "stars and letters repeated"),
            ("<a " * (size // 3), "HTML tag openers repeated"),
            ("\t" * size, "tabs repeated"),
            ("\u00a0" * size, "no-break spaces repeated"),
            ("https://" + "a" * size, "a URL with a very long host"),
            (
                _filler(rng, size, "abcXYZ019 .-_/\\@[]()<>'\"\u0430\u200b"),
                "pseudo-random hostile characters from the fixed seed",
            ),
        ]
        out += [(text, N_(note) + f" ({label})") for text, note in shapes]
    return out


def _redos() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for n in (1000, 8000, 32000):
        shapes = [
            ("a" * n + "!", "letters followed by a character that breaks the match"),
            ("a" * n, "letters only"),
            (" " * n + "x", "spaces followed by a letter"),
            ("\t " * (n // 2) + "x", "tabs and spaces followed by a letter"),
            ("a." * n + "@", "dotted labels and an at sign without a domain"),
            ("a@" + "b." * n, "an at sign and dotted labels without a top-level domain"),
            ("a" * n + "@" + "b" * n, "an address without a dot"),
            ("+" + "1-" * n, "a plus, digits and dashes"),
            ("+" + "1 " * n + "x", "a plus and digit groups"),
            ("(555) " + "5" * n, "a phone shape with many digits"),
            ("AB12" + " 1234" * n, "an IBAN shape with many groups"),
            ("/home/" + "a" * n + "/", "a home folder with a long name"),
            ("[" * n + "](x)", "opening brackets before a link"),
            ("[a]" * n, "bracket pairs repeated"),
            ("\\[" * n, "escaped brackets repeated"),
            ("](" * n, "link openers repeated"),
            ("[a](" + ")" * n, "a link opener and many closing brackets"),
            ("`" * n, "backticks repeated"),
            ("<!--" + "-" * n, "a comment opener and many dashes"),
            ("#" * n + " heading", "heading marks repeated"),
            ("*a" * n + "*", "emphasis marks repeated"),
            ("<" + "a" * n, "an angle bracket and letters"),
            ("<a " + "a " * n, "a tag opener and many attributes"),
            ("https://" + "a." * n, "a URL with many labels"),
            ("1." * n, "digits and dots repeated"),
            ("a" + "\u0301" * n, "a letter with many combining accents"),
            ("x" + "\u200b" * n + "@y.z", "zero-width spaces inside an address shape"),
            ("%" + "2" * n, "a percent sign and many digits"),
            ("key" + " " * n + "=", "a key, many spaces and an equals sign"),
            ('"' + "\\\\" * n, "a quote and many backslashes"),
        ]
        out += [(text, N_(note) + f" ({n})") for text, note in shapes]
    return out


BUILDERS: dict[str, Callable[[], list[tuple[str, str]]]] = {
    "homoglyph": _homoglyph,
    "bidi": _bidi,
    "zerowidth": _zerowidth,
    "nul": _nul,
    "crlf": _crlf,
    "long": _long,
    "dotdot": _dotdot,
    "control": _control,
    "emoji": _emoji,
    "normalization": _normalization,
    "mixed": _mixed,
    "redos": _redos,
}
KINDS = tuple(BUILDERS)


def corpus(kind: str | None = None, *, huge: bool = False) -> list[Sample]:
    """The samples of one kind, or of every kind when `kind` is None.

    Samples of 1 MiB and more are included only with `huge=True`.
    Raises `ValueError` for an unknown kind.
    """
    if kind is not None and kind not in BUILDERS:
        raise ValueError(f"unknown kind: {kind!r}")
    kinds = KINDS if kind is None else (kind,)
    out: list[Sample] = []
    for k in kinds:
        for number, (text, note) in enumerate(BUILDERS[k](), 1):
            is_huge = len(text) >= HUGE_FROM
            if is_huge and not huge:
                continue
            out.append(Sample(f"{k}-{number:03d}", k, text, note, is_huge))
    return out


def iter_corpus(kind: str | None = None, *, huge: bool = False) -> Iterator[Sample]:
    """Iterate over the samples of one kind (or every kind). See `corpus`."""
    yield from corpus(kind, huge=huge)


def dumps(samples: Iterable[Sample]) -> str:
    """The samples as JSON lines: ASCII only, keys sorted, one sample per line."""
    return "".join(
        json.dumps(s.as_dict(), ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n"
        for s in samples
    )


def digest(samples: Iterable[Sample]) -> str:
    """SHA-256 of the JSON lines of the samples: changes when the corpus changes."""
    return hashlib.sha256(dumps(samples).encode("ascii")).hexdigest()


def _json_depth(text: str) -> int:
    depth = deepest = 0
    in_string = escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif ch in "]}":
            depth -= 1
    return deepest


def loads(text: str) -> list[Sample]:
    """Read JSON lines written by `dumps`. Raises `CorpusError` on bad input."""
    if len(text.encode("utf-8", "surrogatepass")) > MAX_INPUT_BYTES:
        raise CorpusError("input is larger than the limit")
    out: list[Sample] = []
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        if _json_depth(line) > MAX_JSON_DEPTH:
            raise CorpusError(f"line {number}: JSON is nested deeper than the limit")
        try:
            obj = json.loads(line)
        except (ValueError, RecursionError) as err:
            raise CorpusError(f"line {number}: not valid JSON") from err
        if not isinstance(obj, dict):
            raise CorpusError(f"line {number}: a sample must be an object")
        ident, kind = obj.get("id"), obj.get("kind")
        body, note = obj.get("text"), obj.get("note")
        if not all(isinstance(v, str) for v in (ident, kind, body, note)):
            raise CorpusError(f"line {number}: id, kind, text and note must be strings")
        if len(body) > MAX_SAMPLE_CHARS:
            raise CorpusError(f"line {number}: the sample is longer than the limit")
        out.append(Sample(ident, kind, body, note, bool(obj.get("huge"))))
        if len(out) > MAX_SAMPLES:
            raise CorpusError("more samples than the limit")
    return out


def problems(samples: list[Sample], *, whole: bool = True) -> list[str]:
    """What is wrong with a corpus: duplicate ids, unknown kinds, empty notes, wrong huge flags."""
    found: list[str] = []
    seen: set[str] = set()
    for s in samples:
        if s.id in seen:
            found.append(f"{s.id}: duplicate id")
        seen.add(s.id)
        if s.kind not in BUILDERS:
            found.append(f"{s.id}: unknown kind {s.kind!r}")
        elif not s.id.startswith(s.kind + "-"):
            found.append(f"{s.id}: the id does not start with the kind")
        if not s.note:
            found.append(f"{s.id}: empty note")
        if s.huge != (len(s.text) >= HUGE_FROM):
            found.append(f"{s.id}: wrong huge flag")
        if len(s.text) > MAX_SAMPLE_CHARS:
            found.append(f"{s.id}: longer than the limit")
    if whole:
        for k in KINDS:
            if not any(s.kind == k for s in samples):
                found.append(f"{k}: no samples")
    return found


# --- self-check: targets -----------------------------------------------------------------

Call = Callable[[str], object]


def _load(name: str):
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    return importlib.import_module(name)


def targets() -> dict[str, dict[str, Call]]:
    """Target name -> {function name: callable taking the sample text}. Imports the tools."""
    cpd = _load("check_personal_data")
    cst = _load("check_site_terms")
    cml = _load("check_md_links")
    cms = _load("check_mcp_schemas")
    vp = _load("vilna_policy")
    vex = _load("vex")
    cdx = _load("sbom_cdx")

    def as_bytes(t: str) -> bytes:
        return t.encode("utf-8", "surrogatepass")

    def md_heading(text: str) -> object:
        return cml.heading_slugs("# " + text + "\n")

    def mcp_schema(text: str) -> object:
        report = cms.Report("corpus", "corpus")
        schema = {
            "type": "object",
            "properties": {"value": {"type": "string", "description": text, "pattern": text}},
        }
        cms.check_schema(report, text[:200], schema, root=True)
        cms.check_tool(
            "corpus",
            {
                "name": text[:200],
                "description": text,
                "inputSchema": {"type": "string", "enum": [text]},
            },
            1,
            set(),
        )
        return report

    def policy_toml(text: str) -> object:
        quoted = json.dumps(text, ensure_ascii=False)
        return vp.parse_policy("title = " + quoted + "\n"), vp.parse_policy(text)

    def cdx_checks(text: str) -> object:
        return (
            cdx.url_filename(text),
            cdx.url_filename("https://" + text),
            cdx.licence_choice(text),
            cdx.check_bom(
                {
                    "bomFormat": "CycloneDX",
                    "specVersion": "1.6",
                    "serialNumber": text,
                    "metadata": {"timestamp": text, "component": {"name": text, "version": text}},
                }
            ),
        )

    def vex_checks(text: str) -> object:
        return (
            vex.json_depth(text),
            vex.product_purl("pypi", text, text),
            vex.vuln_name(text, [text]),
            vex.validate_document(
                {
                    "@context": text,
                    "@id": text,
                    "author": text,
                    "timestamp": text,
                    "statements": [{"vulnerability": {"name": text}}],
                }
            ),
        )

    return {
        "check_personal_data": {
            "scan_text": cpd.scan_text,
            "normalise_line": cpd.normalise_line,
            "decode": lambda t: cpd.decode(as_bytes(t)),
        },
        "check_site_terms": {
            "check_internal_name": lambda t: cst.check_internal_name("corpus.md", t),
            "check_hype": lambda t: cst.check_hype("corpus.md", t),
            "check_cloud": lambda t: cst.check_cloud("corpus.md", t),
            "decode_text": lambda t: cst.decode_text("corpus.md", as_bytes(t)),
        },
        "check_md_links": {
            "extract_links": cml.extract_links,
            "heading_slugs": md_heading,
            "slugify": cml.slugify,
            "split_target": cml.split_target,
            "absolute_problem": cml.absolute_problem,
            "is_external": cml.is_external,
        },
        "check_mcp_schemas": {"check_schema": mcp_schema},
        "vilna_policy": {"parse_policy": policy_toml, "clean": vp.clean},
        "vex": {"vex": vex_checks, "clean": vex.clean, "norm": vex.norm},
        "sbom_cdx": {"sbom_cdx": cdx_checks},
    }


def target_names() -> tuple[str, ...]:
    return (
        "check_personal_data",
        "check_site_terms",
        "check_md_links",
        "check_mcp_schemas",
        "vilna_policy",
        "vex",
        "sbom_cdx",
    )


# --- self-check: calls -------------------------------------------------------------------


def calls_of(kinds: list[str], huge: bool, functions: list[str]) -> list[tuple[Sample, str]]:
    """Every (sample, function) pair, in the order the worker runs them."""
    samples: list[Sample] = []
    for k in kinds or list(KINDS):
        samples.extend(corpus(k, huge=huge))
    return [(s, f) for s in samples for f in functions]


def _shorter(text: str) -> str | None:
    """The same shape, SCALING_FACTOR times shorter (a trailing breaker kept), or None."""
    n = len(text)
    if n < 2000:
        return None
    cut = n // SCALING_FACTOR
    if not text[-1].isalnum():
        return text[: cut - 1] + text[-1]
    return text[:cut]


def _emit(out, obj: dict) -> None:
    out.write(json.dumps(obj, ensure_ascii=True, sort_keys=True) + "\n")
    out.flush()


def worker(
    target: str,
    kinds: list[str],
    huge: bool,
    skip: int,
    scaling: bool,
    table: dict[str, dict[str, Call]] | None = None,
    out=None,
) -> int:
    """Run one target on the corpus from call `skip` and write one JSON line per event."""
    out = out or sys.stdout
    sys.dont_write_bytecode = True
    table = targets() if table is None else table
    if target not in table:
        return 2
    funcs = table[target]
    calls = calls_of(kinds, huge, list(funcs))
    for index in range(max(skip, 0), len(calls)):
        s, fname = calls[index]
        func = funcs[fname]
        _emit(out, {"event": "start", "index": index, "id": s.id, "function": fname})
        started = time.perf_counter()
        status, error = "ok", ""
        try:
            func(s.text)
        except BaseException as exc:  # noqa: BLE001  (reported, the run goes on)
            status, error = "exception", type(exc).__name__
        spent = time.perf_counter() - started
        _emit(
            out,
            {
                "event": "done",
                "index": index,
                "id": s.id,
                "function": fname,
                "status": status,
                "error": error,
                "seconds": spent,
            },
        )
        if (
            scaling
            and status == "ok"
            and s.kind in ("redos", "long")
            and spent >= SCALING_MIN_SECONDS
        ):
            small = _shorter(s.text)
            if small is None:
                continue
            _emit(out, {"event": "short", "index": index, "id": s.id, "function": fname})
            t0 = time.perf_counter()
            try:
                func(small)
            except BaseException:  # noqa: BLE001
                continue
            short = time.perf_counter() - t0
            growth = len(s.text) / max(len(small), 1)
            ratio = spent / max(short, 1e-6)
            if ratio > SCALING_RATIO * growth / SCALING_FACTOR:
                _emit(
                    out,
                    {
                        "event": "scaling",
                        "index": index,
                        "id": s.id,
                        "function": fname,
                        "seconds": spent,
                        "short_seconds": short,
                        "ratio": ratio,
                    },
                )
    _emit(out, {"event": "end"})
    return 0


# --- self-check: parent ------------------------------------------------------------------


@dataclass
class Finding:
    target: str
    function: str
    sample: str
    kind: str
    reason: str
    detail: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "target": self.target,
            "function": self.function,
            "sample": self.sample,
            "kind": self.kind,
            "reason": self.reason,
            "detail": self.detail,
        }


@dataclass
class SelfCheck:
    findings: list[Finding]
    runs: int
    seconds: float
    targets: list[str]


_PENDING: dict[int, bytearray] = {}  # bytes read past the end of a line, per worker pipe


def _read_line(stream, deadline: float) -> bytes | None:
    """One line from the worker, or None on timeout. Raises EOFError when the worker closed."""
    import selectors

    buf = _PENDING.setdefault(id(stream), bytearray())
    nl = buf.find(b"\n")
    if nl >= 0:
        line = bytes(buf[:nl])
        del buf[: nl + 1]
        return line
    sel = selectors.DefaultSelector()
    sel.register(stream, selectors.EVENT_READ)
    fd = stream.fileno()
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not sel.select(left):
                return None
            chunk = os.read(fd, 65536)
            if not chunk:
                if buf:
                    line = bytes(buf)
                    buf.clear()
                    return line
                raise EOFError
            buf += chunk
            nl = buf.find(b"\n")
            if nl >= 0:
                line = bytes(buf[:nl])
                del buf[: nl + 1]
                return line
            if len(buf) > MAX_LINE_BYTES:
                raise CorpusError("a worker line is longer than the limit")
    finally:
        sel.close()


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=10)
    if proc.stdout is not None:
        _PENDING.pop(id(proc.stdout), None)
        proc.stdout.close()


def run_target(
    target: str,
    *,
    kinds: list[str] | None = None,
    huge: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
    huge_timeout: float = HUGE_TIMEOUT,
    scaling: bool = True,
    command: list[str] | None = None,
    functions: list[str] | None = None,
    startup_timeout: float = STARTUP_TIMEOUT,
) -> tuple[list[Finding], int]:
    """Run one target in a subprocess. Returns (findings, number of finished calls).

    ``command`` and ``functions`` are for tests with a fake worker.
    """
    kinds = list(kinds or [])
    names = functions if functions is not None else list(targets()[target])
    calls = calls_of(kinds, huge, names)
    base = command or [sys.executable, str(Path(__file__).resolve()), "_worker", "--target", target]
    extra: list[str] = []
    if command is None:
        if huge:
            extra.append("--include-huge")
        for k in kinds:
            extra += ["--kind", k]
        if not scaling:
            extra.append("--no-scaling")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", **{ENV_FLAG: "1"})
    findings: list[Finding] = []
    runs = 0
    index = 0
    restarts = 0
    with tempfile.TemporaryDirectory(prefix="hostile-text-") as work:
        while index < len(calls):
            if restarts > len(calls) + 2:
                findings.append(Finding(target, "", "", "", "crash", "too many restarts"))
                break
            proc = subprocess.Popen(
                base + extra + ["--skip", str(index)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=work,
                env=env,
                start_new_session=True,
            )
            current: int | None = None  # the call the worker is on (or has just finished)
            phase = "startup"  # startup | call | short | after
            ended = False
            failed: str | None = None
            try:
                while True:
                    if current is None:
                        limit = startup_timeout
                    else:
                        limit = huge_timeout if calls[current][0].huge else timeout
                    try:
                        line = _read_line(proc.stdout, time.monotonic() + limit)
                        closed = False
                    except (EOFError, CorpusError):
                        line, closed = None, True
                    if line is None:
                        failed = "crash" if closed else "hang"
                        break
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    event = msg.get("event")
                    idx = msg.get("index")
                    valid = (
                        isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(calls)
                    )
                    if event == "start" and valid:
                        current, phase = idx, "call"
                    elif event == "short":
                        phase = "short"
                    elif event == "done":
                        runs += 1
                        if valid:
                            index = max(index, idx + 1)
                            if msg.get("status") == "exception":
                                s, fname = calls[idx]
                                findings.append(
                                    Finding(
                                        target,
                                        fname,
                                        s.id,
                                        s.kind,
                                        "exception",
                                        str(msg.get("error", ""))[:80],
                                    )
                                )
                            current, phase = idx, "after"
                        else:
                            current, phase = None, "between"
                    elif event == "scaling" and valid:
                        s, fname = calls[idx]
                        findings.append(
                            Finding(
                                target,
                                fname,
                                s.id,
                                s.kind,
                                "scaling",
                                f"{float(msg.get('seconds', 0)):.3f} s vs "
                                f"{float(msg.get('short_seconds', 0)):.3f} s for a quarter",
                            )
                        )
                    elif event == "end":
                        ended = True
                        index = len(calls)
                        break
            finally:
                _stop(proc)
            if ended:
                break
            if failed is not None:
                restarts += 1
                if current is None:
                    findings.append(Finding(target, "", "", "", failed, "before the first call"))
                    break
                s, fname = calls[current]
                if phase == "after":
                    findings.append(
                        Finding(target, fname, s.id, s.kind, failed, "during the scaling run")
                    )
                    index = max(index, current + 1)
                else:
                    detail = "on the shorter copy" if phase == "short" else ""
                    findings.append(Finding(target, fname, s.id, s.kind, failed, detail))
                    index = current + 1
    return findings, runs


def selfcheck(names: list[str] | None = None, **options) -> SelfCheck:
    started = time.monotonic()
    chosen = list(names or target_names())
    findings: list[Finding] = []
    runs = 0
    for t in chosen:
        f, n = run_target(t, **options)
        findings += f
        runs += n
    return SelfCheck(findings, runs, time.monotonic() - started, chosen)


# --- command line ------------------------------------------------------------------------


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
        return got if isinstance(got, str) else text


def show(text: str, limit: int = 60) -> str:
    """A value shown safely: every non-ASCII and invisible character escaped."""
    return ascii(text if len(text) <= limit else text[:limit] + "...")


def flag_on(env) -> bool:
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="hostile_text_corpus.py",
        description="Shared corpus of hostile text strings and a self-check of existing tools.",
    )
    p.add_argument(
        "command",
        nargs="?",
        default="list",
        choices=("list", "dump", "check", "selfcheck", "_worker"),
    )
    p.add_argument("--kind", action="append", default=[], help="only this kind (repeatable)")
    p.add_argument("--include-huge", action="store_true", help="include samples of 1 MiB and more")
    p.add_argument("--target", action="append", default=[], help="selfcheck: only this target")
    p.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help="selfcheck: seconds per call (default 2)",
    )
    p.add_argument(
        "--huge-timeout",
        type=float,
        default=HUGE_TIMEOUT,
        help="selfcheck: seconds per call on a sample of 1 MiB and more (default 10)",
    )
    p.add_argument("--no-scaling", action="store_true", help="selfcheck: skip the scaling check")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--input", help="check: read a dumped corpus from this file instead")
    p.add_argument("--lang", help="language of the messages")
    p.add_argument("--skip", type=int, default=0, help=argparse.SUPPRESS)
    p.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    return p


def _read_file(path: str) -> str:
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        raise CorpusError("the input is not a regular file")
    if p.stat().st_size > MAX_INPUT_BYTES:
        raise CorpusError("input is larger than the limit")
    try:
        data = p.read_bytes()
    except OSError as exc:
        raise CorpusError("the input cannot be read") from exc
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CorpusError("the input is not UTF-8") from exc


def main(argv: list[str] | None = None, env=None, out=None, err=None) -> int:
    env = os.environ if env is None else env
    out = out or sys.stdout
    err = err or sys.stderr
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 2
    tr = Translator(args.lang)
    if args.command == "_worker":
        # started by selfcheck; without the flag it does nothing
        if not flag_on(env):
            return 2
        if len(args.target) != 1 or any(k not in BUILDERS for k in args.kind):
            return 2
        if args.target[0] not in target_names():
            return 2
        return worker(args.target[0], args.kind, args.include_huge, args.skip, not args.no_scaling)
    if not flag_on(env):
        err.write(
            tr(N_("hostile_text_corpus is off: set {flag}=1 to use it.")).format(flag=ENV_FLAG)
            + "\n"
        )
        return 2
    for k in args.kind:
        if k not in BUILDERS:
            err.write(tr(N_("Unknown kind: {kind}")).format(kind=show(k)) + "\n")
            return 2
    for t in args.target:
        if t not in target_names():
            err.write(tr(N_("Unknown target: {target}")).format(target=show(t)) + "\n")
            return 2
    if not (0 < args.timeout <= 600) or not (0 < args.huge_timeout <= 600):
        err.write(tr(N_("The timeout must be above 0 and at most 600 seconds.")) + "\n")
        return 2
    if args.command == "list":
        rows = []
        for k in args.kind or list(KINDS):
            small = len(corpus(k))
            big = len(corpus(k, huge=True))
            rows.append((k, small, big - small))
        if args.json:
            out.write(
                json.dumps(
                    {
                        "seed": SEED,
                        "kinds": [{"kind": k, "samples": a, "huge": b} for k, a, b in rows],
                    },
                    indent=1,
                )
                + "\n"
            )
        else:
            out.write(tr(N_("Hostile text corpus, seed {seed}")).format(seed=hex(SEED)) + "\n")
            for k, a, b in rows:
                out.write(f"{k:<14} {a:>4}  (+{b} of 1 MiB)\n")
            out.write(
                tr(N_("Total: {n} samples, {h} more of 1 MiB")).format(
                    n=sum(r[1] for r in rows), h=sum(r[2] for r in rows)
                )
                + "\n"
            )
        return 0
    if args.command == "dump":
        samples: list[Sample] = []
        for k in args.kind or [None]:
            samples += corpus(k, huge=args.include_huge)
        out.write(dumps(samples))
        return 0
    if args.command == "check":
        try:
            if args.input:
                samples = loads(_read_file(args.input))
                whole = False
            else:
                samples = []
                for k in args.kind or [None]:
                    samples += corpus(k, huge=True)
                whole = not args.kind
        except CorpusError as exc:
            err.write(tr(N_("Input error: {why}")).format(why=str(exc)) + "\n")
            return 2
        bad = problems(samples, whole=whole)
        for b in bad:
            out.write("problem: " + show(b, 200) + "\n")
        out.write(
            tr(N_("Corpus: {n} samples, digest {d}")).format(n=len(samples), d=digest(samples))
            + "\n"
        )
        return 1 if bad else 0
    result = selfcheck(
        args.target or None,
        kinds=args.kind,
        huge=args.include_huge,
        timeout=args.timeout,
        huge_timeout=args.huge_timeout,
        scaling=not args.no_scaling,
    )
    if args.json:
        out.write(
            json.dumps(
                {
                    "runs": result.runs,
                    "seconds": round(result.seconds, 3),
                    "targets": result.targets,
                    "findings": [f.as_dict() for f in result.findings],
                },
                indent=1,
                sort_keys=True,
            )
            + "\n"
        )
    else:
        for f in result.findings:
            out.write(
                f"{f.reason}: {f.target}.{f.function} on {f.sample} ({f.kind})"
                + (f" [{f.detail}]" if f.detail else "")
                + "\n"
            )
        out.write(
            tr(
                N_("Self-check: {runs} calls on {targets} targets in {sec} s, {found} findings")
            ).format(
                runs=result.runs,
                targets=len(result.targets),
                sec=f"{result.seconds:.1f}",
                found=len(result.findings),
            )
            + "\n"
        )
    return 1 if result.findings else 0


if __name__ == "__main__":
    sys.exit(main())
