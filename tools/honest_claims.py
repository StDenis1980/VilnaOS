#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lint honest claims in people-facing texts (the site, READMEs and docs).

The linter looks for sentences that promise more than the project can show
(D197). The files that are checked:

* every tracked text file under ``site/`` (pages, layout, language
  catalogues; pictures and styles are not text);
* every tracked ``README*.md``;
* every tracked ``docs/**/*.md``, except ``docs/adr/`` (decision records
  keep the wording of the day the decision was written).

Rules. Every rule has an identifier, an explanation and a fix. A finding is
printed as ``path: line N: RULE: matched text: explanation. Fix: ...``.

* ``HC01`` "protects against everything" and the like;
* ``HC02`` "100 % safe" and the like;
* ``HC03`` "completely private", unless the sentence says what exactly is
  private (a colon, a dash, brackets, "because", "only", "except" ...);
* ``HC04`` a number of languages ("15 languages", "10 мов", "15 idiomas")
  outside a translation status table; the agreed wording "10 languages
  today, and 15 soon" is allowed;
* ``HC05`` "fastest" about Vilna, Gloxi or Sandro, or in a site text;
* ``HC06`` "the best" about Vilna, Gloxi or Sandro, or in a site text;
* ``HC07`` "no data at all", when the texts say that a cloud mode exists;
* ``HC08`` "certified";
* ``HC09`` "complies with the CRA / AI Act / EAA", unless the sentence says
  "planned", "in progress", "working towards" and the like;
* ``HC10`` a name of another product used as the name of one of our
  features ("Vilna Copilot", "Gloxi Siri").

``HC06`` overlaps with the "marketing wording" rule of
``tools/check_site_terms.py``, which already knows "the best" in 15
languages. This linter adds the claim rules that check has not, the
conditions ("unless ..."), rule identifiers with a fix, and a baseline.

The text is matched after folding: compatibility normalisation, removal of
invisible and direction characters, letters that look like Latin or
Cyrillic letters (homoglyphs) and case. So "sаfe" with a Cyrillic "а" is
still found. A phrase inside a quotation or after a negation ("does not
protect against everything", "not certified") is not a claim and is left
alone. Fenced code blocks and link targets are not checked.

``--baseline FILE`` saves the findings of today. Later runs with
``--baseline FILE --check-baseline`` report only findings that are not in
the baseline, so the linter can be switched on without a red CI. A
baseline entry is the path, the rule and the folded matched text, so
moving a line does not make an old finding new.

The command line works only with ``VILNA_HONEST_CLAIMS=1`` (switched off by
default); ``--help`` and ``--list-rules`` work always.

Only ``git ls-files`` is run (to find the files), and only when no file is
given. Symbolic links are not followed. Nothing is read from the network.
The only file written is the baseline, and only with ``--baseline FILE``
without ``--check-baseline``.

Run: python3 tools/honest_claims.py [--root DIR] [options] [FILE ...]
Exit code: 0 no findings (or all of them in the baseline), 1 findings,
2 wrong call, unreadable input, over a limit, or switched off.
"""

from __future__ import annotations

import argparse
import gettext
import json
import os
import re
import stat
import subprocess
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
DOMAIN = "honest_claims"
ENV_FLAG = "VILNA_HONEST_CLAIMS"

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_FILES = 5000
MAX_JSON_DEPTH = 32
MAX_MARKUP_DEPTH = 256
MAX_FINDINGS = 2000
MAX_BASELINE_BYTES = 1024 * 1024
MAX_BASELINE_ENTRIES = 20000
MAX_SHOWN = 60
BASELINE_FORMAT = "vilna-honest-claims-baseline/1"


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it."""
    return text


# --- rules -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    ident: str
    title: str
    explanation: str
    fix: str


RULES: dict[str, Rule] = {
    r.ident: r
    for r in (
        Rule(
            "HC01",
            N_("protects against everything"),
            N_("No program protects against everything; such a promise cannot be shown."),
            N_("Say which threats are covered and which are not."),
        ),
        Rule(
            "HC02",
            N_("100 % safe"),
            N_("No system is 100 % safe; an absolute safety claim cannot be shown."),
            N_("Describe the protection and its limits instead of a percentage."),
        ),
        Rule(
            "HC03",
            N_("completely private without saying what"),
            N_('"Completely private" is allowed only with an explanation of what exactly.'),
            N_('Add what stays private, for example ": your files never leave the computer".'),
        ),
        Rule(
            "HC04",
            N_("a number of languages outside the translation status table"),
            N_("Today Vilna has 10 languages and 15 are planned; other counts need the table."),
            N_(
                'Write "10 languages today, and 15 soon" or put the number in the '
                "translation status table."
            ),
        ),
        Rule(
            "HC05",
            N_("fastest"),
            N_('"Fastest" is a comparison that needs an open measurement.'),
            N_("Give the measurement and what it was compared with, or drop the word."),
        ),
        Rule(
            "HC06",
            N_("the best"),
            N_('"The best" cannot be shown; tools/check_site_terms.py also flags it.'),
            N_("Say what the feature does instead of ranking it."),
        ),
        Rule(
            "HC07",
            N_("no data at all while a cloud mode exists"),
            N_('With a cloud mode, "no data at all" is not true for every use.'),
            N_("Say which data stays on the computer and what the cloud mode sends."),
        ),
        Rule(
            "HC08",
            N_("certified"),
            N_('"Certified" needs a certificate from a named body.'),
            N_('Name the certificate and the body, or write "planned" or "in progress".'),
        ),
        Rule(
            "HC09",
            N_('complies with the CRA, the AI Act or the EAA without "planned"'),
            N_("Compliance that is not finished yet must be written as planned or in progress."),
            N_('Add "planned" or "in progress", or link the evidence of compliance.'),
        ),
        Rule(
            "HC10",
            N_("a name of another product in the name of our feature"),
            N_("A feature named after another product's trade mark may confuse people."),
            N_("Give the feature its own name."),
        ),
        Rule(
            "HC00",
            N_("the file cannot be checked"),
            N_("A file that is not text cannot be checked for claims."),
            N_("Save the file as UTF-8 text without NUL bytes."),
        ),
    )
}

# --- messages ----------------------------------------------------------------------------

M: dict[str, str] = {
    "finding": N_("{path}: line {line}: {rule}: {text}: {explanation} Fix: {fix}"),
    "finding_noline": N_("{path}: {rule}: {explanation} Fix: {fix}"),
    "known": N_("{path}: line {line}: {rule}: known from the baseline"),
    "stale": N_("baseline: {count} entries no longer match a finding; write the baseline again"),
    "summary": N_("{files} files checked: {findings} findings, {known} known from the baseline"),
    "written": N_("baseline written to {path}: {count} findings"),
    "switched_off": N_(
        "The honest-claims linter is switched off. Set VILNA_HONEST_CLAIMS=1 to use it."
    ),
    "rule_line": N_("{rule}: {title}. {explanation} Fix: {fix}"),
    "missing": N_("{path}: no such file."),
    "denied": N_("{path}: permission denied."),
    "not_regular": N_("{path}: not a regular file (a link, a folder or a device)."),
    "cannot_read": N_("{path}: cannot read ({why})."),
    "too_big": N_("{path}: larger than the limit of {limit} bytes."),
    "total_big": N_("the files together are larger than the limit of {limit} bytes."),
    "too_many_files": N_("more than {limit} files to check."),
    "too_deep": N_("{path}: nested deeper than {limit}."),
    "outside": N_("{path}: not inside the root folder."),
    "bad_root": N_("{path}: the root folder does not exist."),
    "git_failed": N_("cannot list files with git ls-files."),
    "no_files": N_("no people-facing files found."),
    "too_many_findings": N_("more than {limit} findings; the rest is not shown."),
    "baseline_bad": N_("{path}: the baseline cannot be used ({why})."),
    "baseline_exists": N_(
        "{path}: the baseline exists; add --check-baseline to use it, or --force to write it again."
    ),
    "baseline_missing": N_(
        "{path}: no baseline; write it first with --baseline without --check-baseline."
    ),
    "check_without_baseline": N_("--check-baseline needs --baseline FILE."),
    "bad_lang": N_("--lang is not a language code."),
}

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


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
        if sorted(_PLACEHOLDER.findall(got)) != sorted(_PLACEHOLDER.findall(text)):
            return text
        return got


class InputError(Exception):
    """The input cannot be checked; the exit code is 2."""

    def __init__(self, key: str, **values: object) -> None:
        super().__init__(key)
        self.key = key
        self.values = values

    def text(self, t: Translator) -> str:
        template = t(M[self.key])
        values = {k: shown(str(v)) if k in ("path", "why") else v for k, v in self.values.items()}
        try:
            return template.format(**values)
        except (KeyError, IndexError, ValueError):
            return M[self.key].format(**values)


def enabled(env: dict[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


# --- showing text safely -----------------------------------------------------------------

_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def shown(text: str, limit: int = MAX_SHOWN) -> str:
    """Text from a file, safe for a terminal: hidden characters as \\uXXXX, cut when long."""
    out: list[str] = []
    for ch in text:
        if ch == " ":
            out.append(ch)
        elif unicodedata.category(ch) in _HIDDEN_CATEGORIES or not ch.isprintable():
            code = ord(ch)
            out.append(f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
        else:
            out.append(ch)
    result = "".join(out)
    if len(result) > limit:
        result = result[:limit] + "..."
    return result


# --- folding -----------------------------------------------------------------------------

# Letters that look alike, in groups. Folding maps every letter of a group to the
# first one, so a Latin word written with Cyrillic or Greek letters is still found,
# and a Ukrainian word written with Latin letters is found too.
_LOOKALIKE_GROUPS = (
    "aаα",
    "eеε",
    "oоο",
    "cсϲ",
    "pрρ",
    "xхχ",
    "yуγ",
    "iіιı",
    "kкκ",
    "mм",
    "tтτ",
    "hһ",
    "sѕ",
    "nп",
)
_LOOKALIKES: dict[str, str] = {}
for _group in _LOOKALIKE_GROUPS:
    for _ch in _group[1:]:
        _LOOKALIKES[_ch] = _group[0]


def fold(text: str) -> tuple[str, list[int]]:
    """Folded text and, for each folded character, the index of its source character."""
    out: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(text):
        if ch in "\n\r":
            out.append("\n")
            index.append(i)
            continue
        if ch in "йЙ":
            out.append("й")
            index.append(i)
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cf", "Cc") and ch != "\t":
            continue
        if cat == "Mn" or cat == "Me":
            continue
        piece = unicodedata.normalize("NFKC", ch)
        piece = unicodedata.normalize("NFD", piece)
        for p in piece:
            if unicodedata.category(p) in ("Mn", "Me", "Cf"):
                continue
            p = p.casefold()
            for q in p:
                q = _LOOKALIKES.get(q, q)
                out.append(q)
                index.append(i)
    return "".join(out), index


# --- patterns ----------------------------------------------------------------------------

_SP = r"[ \t\u00a0]{1,4}"
_GAP = r"[\s]{1,4}"


def _w(words: str) -> str:
    return r"(?<![0-9a-z\u0400-\u04ff])(?:" + words + r")(?![0-9a-z\u0400-\u04ff])"


# HC01
P_ALL = re.compile(
    _w(
        r"(?:protects?|protected|protection)" + _SP + r"(?:you" + _SP + r")?"
        r"(?:against|from)" + _SP + r"(?:everything|all" + _SP + r"(?:threats|attacks|dangers))"
        r"|(?:зaxищaє|зaxиctиtь|зaxиct)"
        + _SP
        + r"(?:вac"
        + _SP
        + r")?(?:вiд|oд)"
        + _SP
        + r"(?:ycьoгo|вcьoгo|ycix"
        + _SP
        + r"зaгpoз|вcix"
        + _SP
        + r"зaгpoз)"
        r"|(?:npoteжe|npoteшe|protege)"
        + _SP
        + r"(?:contra|de)"
        + _SP
        + r"(?:todo|todos"
        + _SP
        + r"los"
        + _SP
        + r"ataques)"
    )
)

# HC02
P_SAFE = re.compile(
    r"(?<![0-9])100" + r"[ \t]{0,2}" + r"(?:%|вiдcotk\w{0,3}|npoцeнt\w{0,3}|por" + _SP + r"ciento|"
    r"percent)" + r"[ \t]{0,3}" + r"(?:бeзneчн\w{0,4}|safe|secure|segur[oa]s?)"
    r"|(?<![0-9a-z\u0400-\u04ff])(?:бeзneчн\w{0,4}|safe|secure|segur[oa]s?)"
    + r"[ \t]{0,3}"
    + r"(?:нa"
    + r"[ \t]{0,2}|al"
    + r"[ \t]{0,2})?"
    + r"100"
    + r"[ \t]{0,2}"
    + r"(?:%|percent)"
    + r"(?![0-9])"
)

# HC03
P_PRIVATE = re.compile(
    _w(
        r"(?:noвнictю|цiлkom|aбcoлюtнo)" + _SP + r"(?:npивatн\w{0,4}|koнфiдeнцiйн\w{0,4})"
        r"|(?:completely|fully|totally|entirely|absolutely|100"
        + r"[ \t]{0,2}%?)"
        + _SP
        + r"private"
        r"|(?:completamente|totalmente|plenamente|absolutamente)" + _SP + r"privad[oa]s?"
        r"|privacidad" + _SP + r"(?:completa|total)"
    )
)
P_EXPLAIN = re.compile(
    r"[:(\[]|[—–]| - |(?<![0-9a-z\u0400-\u04ff])(?:because|бo|tomy щo|ockiльkи|porque|ya que|"
    r"only|лишe|tiльkи|solo|sólo|except|kpim|okpim|salvo|excepto|toбto|to ectь|toбto|"
    r"toбto|toбto|toбto|toбto|toбto|toбto|toбto|toбto|toбto|"
    r"which means|щo oзнaчaє|es decir|щoдo|regarding|щo ctocyєtьcя)"
    r"(?![0-9a-z\u0400-\u04ff])"
)

# HC04
_LANG_WORD = (
    r"(?:moв(?:a|и|ax|am|amи|y|oю)?|languages?|idiomas?|llengu\w{1,3}|linguas?|hizkuntz\w{1,4})"
)
P_LANG = re.compile(
    r"(?<![0-9.,])(?P<num>[0-9]{1,3})"
    + _GAP
    + r"(?:євponeйcьk\w{0,3}"
    + _GAP
    + r"|european"
    + _GAP
    + r"|europeos"
    + _GAP
    + r")?(?P<word>"
    + _LANG_WORD
    + r")(?![0-9a-z\u0400-\u04ff])"
)
P_SOON = re.compile(
    r"(?<![0-9a-z\u0400-\u04ff])(?:soon|ckopo|нeзaбapom|згoдom|pronto|planned|nлaнyєtьcя|"
    r"зanлaнoвaнo|previsto|later|niзнiшe)(?![0-9a-z\u0400-\u04ff])"
)
P_TODAY = re.compile(
    r"(?<![0-9a-z\u0400-\u04ff])(?:today|now|зapaз|нинi|cьoгoднi|hoy|actualmente|agora)"
    r"(?![0-9a-z\u0400-\u04ff])"
)

# HC05 / HC06
P_FAST = re.compile(_w(r"fastest|нaйшвидш\w{0,4}|m[aá]s" + _SP + r"r[aá]pid[oa]s?"))
P_BEST = re.compile(
    _w(
        r"(?:the|world's|worlds)" + _SP + r"best|best-in-class|"
        r"нaйkpaщ\w{0,4}|(?:el|la|los|las)" + _SP + r"mejor(?:es)?"
    )
)
P_OURS = re.compile(
    r"(?<![0-9a-z\u0400-\u04ff])(?:vilna|gloxi|sandro|вiльн\w{1,3}|cиctema|system|sistema|"
    r"assistant|nomiчниk|asistente|os|linux)(?![0-9a-z\u0400-\u04ff])"
)

# HC07
P_NODATA = re.compile(
    _w(
        r"бeз" + _SP + r"(?:жoдниx|нiяkиx|бyдь-яkиx)" + _SP + r"дaниx"
        r"|(?:no|zero|without" + _SP + r"any)" + _SP + r"data(?:" + _SP + r"at" + _SP + r"all)?"
        r"|sin" + _SP + r"(?:ning[uú]n|ninguno" + _SP + r"de" + _SP + r"los)?" + _SP + r"datos?"
    )
)
P_NODATA_STRICT = re.compile(r"at" + _SP + r"all|жoдниx|нiяkиx|бyдь-яkиx|ning")
P_CLOUD = re.compile(
    r"(?<![0-9a-z\u0400-\u04ff])(?:vilna" + r"[ \t-]{0,3}" + r"(?:cloud|xmapa|xmapи|xmapi|xmapy|"
    r"nube)|cloud" + _SP + r"mode|xmapн\w{0,4}" + _SP + r"peжиm\w{0,3}|modo" + _SP + r"nube)"
    r"(?![0-9a-z\u0400-\u04ff])"
)

# HC08
P_CERT = re.compile(
    _w(
        r"certified|certifications?|ceptифikoвaн\w{0,4}|ceptифikaцi\w{1,3}|certificad[oa]s?|"
        r"certificacion\w{0,2}"
    )
)
# In Spanish "certificado" is also the noun: the digital certificate a person signs with.
P_CERT_NOUN_BEFORE = re.compile(
    r"(?<![0-9a-z])(?:el|un|los|unos|al|del|su|sus|tu|tus|mi|mis|sin|ver)" + _SP + r"$"
)
P_CERT_NOUN_AFTER = re.compile(_SP + r"(?:digital(?:es)?|fnmt)(?![0-9a-z])")


def certificate_noun(folded: str, m: re.Match[str]) -> bool:
    """A Spanish certificate as a document, which claims nothing."""
    if m.group() not in ("certificado", "certificados"):
        return False
    before = folded[max(0, m.start() - 12) : m.start()]
    return bool(P_CERT_NOUN_BEFORE.search(before) or P_CERT_NOUN_AFTER.match(folded, m.end()))


P_CERT_PLANNED = re.compile(
    r"(?<![0-9a-z\u0400-\u04ff])(?:planned|nлaнyєtьcя|зanлaнoвaнo|planificad[oa]|previsto|"
    r"in" + _SP + r"progress|y" + _SP + r"npoцeci|в" + _SP + r"npoцeci|en" + _SP + r"proceso|"
    r"en" + _SP + r"curso|not" + _SP + r"yet|щe" + _SP + r"нe|todavia" + _SP + r"no|"
    r"authority|цeнtpy?|autoridad)(?![0-9a-z\u0400-\u04ff])"
)

# HC09
P_COMPLY = re.compile(
    r"(?<![0-9a-z\u0400-\u04ff])(?:complies|compliant|compliance"
    + _SP
    + r"with|conforms?|conformant|"
    r"meets|вiдnoвiдaє|вiдnoвiдaють|cymicн\w{0,4}|cumple|conforme|conformidad|"
    r"cumplimiento|ready" + _SP + r"for|гotoв\w{0,3}" + _SP + r"дo)"
    r"[^\n.!?]{0,60}?(?<![0-9a-z])(?:cra|cyber"
    + _SP
    + r"resilience"
    + _SP
    + r"act|ai"
    + _SP
    + r"act|eaa|european"
    + _SP
    + r"accessibility"
    + _SP
    + r"act)(?![0-9a-z])"
)
P_PROGRESS = re.compile(
    r"(?<![0-9a-z\u0400-\u04ff])(?:planned|plans?|nлaнyєtьcя|nлaнyєmo|зanлaнoвaнo|nлaнyє|"
    r"planificad[oa]|planea\w{0,4}|previsto|"
    r"in" + _SP + r"progress|y" + _SP + r"npoцeci|в" + _SP + r"npoцeci|en" + _SP + r"proceso|"
    r"en" + _SP + r"curso|working" + _SP + r"(?:towards|toward|on)|npaцюєmo" + _SP + r"нaд|"
    r"trabajamos" + _SP + r"en|will|бyдe|бyдemo|sera|not" + _SP + r"yet|щe" + _SP + r"нe|"
    r"goal|meta|objetivo|aim|aims|target)(?![0-9a-z\u0400-\u04ff])"
)

# HC10: names of other products.
FOREIGN_MARKS: tuple[str, ...] = (
    "copilot",
    "chatgpt",
    "siri",
    "alexa",
    "cortana",
    "gemini",
    "bard",
    "claude",
    "grok",
    "windows",
    "macos",
    "iphone",
    "android",
    "chrome",
    "firefox",
    "spotlight",
    "bixby",
    "openai",
    "deepseek",
    "perplexity",
    "llama",
    "mistral",
    "lumo",
)
P_TRADE = re.compile(
    r"(?<![0-9a-z\u0400-\u04ff])(?P<ours>vilna|gloxi|sandro|вiльнa)[ \t-]{1,3}(?P<mark>"
    + "|".join(FOREIGN_MARKS)
    + r")(?![0-9a-z\u0400-\u04ff])"
    r"|(?<![0-9a-z\u0400-\u04ff])(?P<mark2>"
    + "|".join(FOREIGN_MARKS)
    + r")[ \t-]{1,3}(?P<ours2>vilna|gloxi|sandro|вiльнa)(?![0-9a-z\u0400-\u04ff])"
)

P_NEGATION = re.compile(
    r"(?<![0-9a-z\u0400-\u04ff])(?:not|no|never|none|n't|without|нe|нi|жoдн\w{0,4}|бeз|"
    r"nunca|ningun\w{0,2}|tampoco|sin)(?![0-9a-z\u0400-\u04ff])"
)


# --- text structure ----------------------------------------------------------------------

_FENCE = re.compile(r"^[ \t]{0,3}(\`\`\`|~~~)")
_INLINE_CODE = re.compile(r"`{1,2}[^\n`]{1,400}?`{1,2}")
_LINK_TARGET = re.compile(r"\]\([^)\n]{0,2000}\)|(?:href|src)\s{0,3}=\s{0,3}\"[^\"\n]{0,2000}\"")
_SENT_END = re.compile(r"[.!?;|](?:\s|$)|\n")


def mask_unseen(text: str, markdown: bool) -> str:
    """Replace fenced code and link targets with spaces, keeping offsets and newlines."""
    chars = list(text)
    if markdown:
        pos = 0
        in_fence = False
        for line in text.splitlines(keepends=True):
            fence = _FENCE.match(line) is not None
            if in_fence or fence:
                for k in range(pos, pos + len(line)):
                    if chars[k] != "\n":
                        chars[k] = " "
            if fence:
                in_fence = not in_fence
            pos += len(line)
    if markdown:
        for m in _INLINE_CODE.finditer("".join(chars)):
            for k in range(m.start(), m.end()):
                chars[k] = " "
    masked = "".join(chars)
    for m in _LINK_TARGET.finditer(masked):
        start = m.start() + (2 if masked[m.start()] == "]" else 0)
        for k in range(start, m.end()):
            if chars[k] != "\n":
                chars[k] = " "
    return "".join(chars)


def sentence_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    """Bounds of the sentence (or table cell, or line) that holds [start, end)."""
    left = 0
    for m in _SENT_END.finditer(text, 0, start):
        left = m.end()
    m = _SENT_END.search(text, end)
    right = m.end() if m else len(text)
    return left, right


def quoted_before(text: str, start: int) -> bool:
    before = text[max(0, start - 2) : start].rstrip()
    return bool(before) and before[-1] in "\"'«“„‘`"


def negated_before(folded: str, start: int) -> bool:
    window = folded[max(0, start - 40) : start]
    # Only the clause before the match, not the previous sentence.
    cut = max(window.rfind(c) for c in ".!?;\n")
    window = window[cut + 1 :]
    return P_NEGATION.search(window) is not None


def markup_depth(text: str) -> int:
    depth = best = 0
    for m in re.finditer(r"<(/?)[a-zA-Z]", text):
        if m.group(1):
            depth = max(0, depth - 1)
        else:
            depth += 1
            best = max(best, depth)
    return best


def json_depth(obj: object) -> int:
    best = 0
    stack: list[tuple[object, int]] = [(obj, 1)]
    while stack:
        node, depth = stack.pop()
        best = max(best, depth)
        if isinstance(node, dict):
            stack.extend((v, depth + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, depth + 1) for v in node)
    return best


class DuplicateKey(ValueError):
    pass


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    seen: set[str] = set()
    for key, _ in pairs:
        if key in seen:
            raise DuplicateKey(key)
        seen.add(key)
    return dict(pairs)


# --- findings ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    text: str  # folded matched text
    shown_text: str

    def key(self) -> tuple[str, str, str]:
        return (self.path, self.rule, self.text)


def _line_of(text: str, index: list[int], folded_pos: int) -> int:
    src = index[folded_pos] if folded_pos < len(index) else len(text)
    return text.count("\n", 0, src) + 1


def _add(
    out: list[Finding],
    path: str,
    text: str,
    folded: str,
    index: list[int],
    rule: str,
    m: re.Match[str],
) -> None:
    src = index[m.start()] if m.start() < len(index) else 0
    src_end = index[m.end() - 1] + 1 if m.end() - 1 < len(index) else len(text)
    out.append(
        Finding(path, _line_of(text, index, m.start()), rule, m.group(0).strip(), text[src:src_end])
    )


def trade_is_name(original: str) -> bool:
    """False for the Ukrainian adjective "вільна" (free) written in lower case."""
    for word in re.split(r"[ \t-]+", original.strip()):
        if word.casefold().startswith("вільн") and not word[:1].isupper():
            return False
    return True


def without_json_quotes(text: str) -> str:
    """JSON string quotes are syntax, not a quotation; turn them into spaces."""
    return text.replace('"', " ")


def check_text(path: str, text: str, *, cloud_mode: bool, site: bool) -> list[Finding]:
    """Findings in one text. ``site`` is true for files under site/."""
    markdown = path.lower().endswith((".md", ".txt", ".json"))
    if path.lower().endswith(".json"):
        text = without_json_quotes(text)
    visible = mask_unseen(text, markdown)
    folded, index = fold(visible)
    out: list[Finding] = []

    def sentence(m: re.Match[str]) -> str:
        left, right = sentence_bounds(folded, m.start(), m.end())
        return folded[left:right]

    def plain(m: re.Match[str]) -> bool:
        src = index[m.start()] if m.start() < len(index) else 0
        return not quoted_before(visible, src) and not negated_before(folded, m.start())

    for m in P_ALL.finditer(folded):
        if plain(m):
            _add(out, path, text, folded, index, "HC01", m)
    for m in P_SAFE.finditer(folded):
        if plain(m):
            _add(out, path, text, folded, index, "HC02", m)
    for m in P_PRIVATE.finditer(folded):
        if not plain(m):
            continue
        left, right = sentence_bounds(folded, m.start(), m.end())
        after = folded[m.end() : right]
        before = folded[left : m.start()]
        # In JSON a colon before the value separates the key; it explains nothing.
        json_file = path.lower().endswith(".json")
        if P_EXPLAIN.search(after) or (not json_file and re.search(r"[:(\[)]", before)):
            continue
        _add(out, path, text, folded, index, "HC03", m)
    _check_languages(out, path, text, visible, folded, index)
    for rule, pattern in (("HC05", P_FAST), ("HC06", P_BEST)):
        for m in pattern.finditer(folded):
            if not plain(m):
                continue
            if not site and not P_OURS.search(sentence(m)):
                continue
            _add(out, path, text, folded, index, rule, m)
    if cloud_mode:
        for m in P_NODATA.finditer(folded):
            if not plain(m):
                continue
            got = m.group(0)
            if got.startswith(("no data", "sin datos")) and not P_NODATA_STRICT.search(got):
                continue
            _add(out, path, text, folded, index, "HC07", m)
    for m in P_CERT.finditer(folded):
        if certificate_noun(folded, m):
            continue
        if plain(m) and not P_CERT_PLANNED.search(sentence(m)):
            _add(out, path, text, folded, index, "HC08", m)
    for m in P_COMPLY.finditer(folded):
        if plain(m) and not P_PROGRESS.search(sentence(m)):
            _add(out, path, text, folded, index, "HC09", m)
    for m in P_TRADE.finditer(folded):
        src = index[m.start()] if m.start() < len(index) else 0
        src_end = index[m.end() - 1] + 1 if m.end() - 1 < len(index) else len(text)
        if not quoted_before(visible, src) and trade_is_name(text[src:src_end]):
            _add(out, path, text, folded, index, "HC10", m)
    out.sort(key=lambda f: (f.line, f.rule, f.text))
    return out


_TABLE_ROW = re.compile(r"^[ \t]{0,3}\|")
_TABLE_SEP = re.compile(r"^[ \t]{0,3}\|?[ \t:|-]*-[ \t:|-]*\|")
_STATUS_WORDS = re.compile(
    r"(?<![0-9a-z\u0400-\u04ff])(?:translations?|переклад\w{0,4}|traduccion\w{0,2}|traducci\w{1,3})"
    r"(?![0-9a-z\u0400-\u04ff])"
)
_STATUS_STATE = re.compile(
    r"(?<![0-9a-z\u0400-\u04ff])(?:status|стан|estado|coverage|покриття|cobertura)"
    r"(?![0-9a-z\u0400-\u04ff])"
)


def status_table_lines(folded: str) -> set[int]:
    """Line numbers (1-based, in folded text) of rows of translation status tables."""
    lines = folded.split("\n")
    result: set[int] = set()
    i = 0
    while i < len(lines):
        if _TABLE_ROW.match(lines[i]) and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
            header = lines[i]
            j = i + 2
            while j < len(lines) and _TABLE_ROW.match(lines[j]):
                j += 1
            if _STATUS_WORDS.search(header) and _STATUS_STATE.search(header):
                result.update(range(i + 1, j + 1))
            i = j
            continue
        i += 1
    return result


def _check_languages(
    out: list[Finding],
    path: str,
    text: str,
    visible: str,
    folded: str,
    index: list[int],
) -> None:
    tables: set[int] | None = None
    for m in P_LANG.finditer(folded):
        num = int(m.group("num"))
        src = index[m.start()] if m.start() < len(index) else 0
        if quoted_before(visible, src):
            continue
        # "10 languages" is the current count (Denys: "зараз 10 мов, скоро буде 15").
        if num == 10:
            continue
        left, right = sentence_bounds(folded, m.start(), m.end())
        if num == 15 and P_SOON.search(folded[left:right]):
            continue
        if tables is None:
            tables = status_table_lines(folded)
        if folded.count("\n", 0, m.start()) + 1 in tables:
            continue
        if negated_before(folded, m.start()):
            continue
        _add(out, path, text, folded, index, "HC04", m)


# --- files -------------------------------------------------------------------------------

SITE_SUFFIXES = frozenset({".md", ".html", ".htm", ".txt", ".json"})


def is_in_scope(rel: str) -> bool:
    rel = rel.replace("\\", "/")
    name = rel.rsplit("/", 1)[-1]
    suffix = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if rel.startswith("site/"):
        return suffix in SITE_SUFFIXES
    if name.startswith("README") and name.endswith(".md"):
        return True
    if rel.startswith("docs/adr/"):
        return False
    return rel.startswith("docs/") and suffix == ".md"


def tracked_files(root: Path) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise InputError("git_failed") from None
    if proc.returncode != 0:
        raise InputError("git_failed")
    names = proc.stdout.decode("utf-8", "surrogateescape").split("\0")
    return sorted(n for n in names if n and is_in_scope(n))


def read_regular(path: Path, label: str, limit: int) -> bytes:
    """Read a regular file without following a link and without blocking on a FIFO."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError("missing", path=label) from None
    except PermissionError:
        raise InputError("denied", path=label) from None
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):  # ELOOP: a symbolic link
            raise InputError("not_regular", path=label) from None
        raise InputError("cannot_read", path=label, why=type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("not_regular", path=label)
        if st.st_size > limit:
            raise InputError("too_big", path=label, limit=limit)
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError("too_big", path=label, limit=limit)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as e:
        raise InputError("cannot_read", path=label, why=type(e).__name__) from None
    finally:
        os.close(fd)


@dataclass
class Loaded:
    rel: str
    text: str | None  # None when the file cannot be checked (HC00)
    problem: str = ""
    cloud: bool = False


def load_file(root: Path, rel: str) -> tuple[Loaded, int]:
    full = root / rel
    # A tracked path may pass through a symbolic link folder; refuse anything outside root.
    try:
        real_root = root.resolve()
        real = full.resolve()
        part = root
        for piece in Path(rel).parts[:-1]:
            part = part / piece
            if part.is_symlink():
                raise InputError("not_regular", path=rel)
        if full.is_symlink() or not real.is_relative_to(real_root):
            if full.is_symlink():
                raise InputError("not_regular", path=rel)
            raise InputError("outside", path=rel)
    except OSError:
        raise InputError("cannot_read", path=rel, why="OSError") from None
    data = read_regular(full, rel, MAX_FILE_BYTES)
    if b"\x00" in data:
        return Loaded(rel, None, "nul"), len(data)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return Loaded(rel, None, "utf8"), len(data)
    if rel.lower().endswith(".json"):
        try:
            obj = json.loads(text, object_pairs_hook=_pairs)
        except DuplicateKey:
            return Loaded(rel, None, "duplicate"), len(data)
        except RecursionError:
            raise InputError("too_deep", path=rel, limit=MAX_JSON_DEPTH) from None
        except ValueError:
            return Loaded(rel, None, "json"), len(data)
        if json_depth(obj) > MAX_JSON_DEPTH:
            raise InputError("too_deep", path=rel, limit=MAX_JSON_DEPTH)
    if markup_depth(text) > MAX_MARKUP_DEPTH:
        raise InputError("too_deep", path=rel, limit=MAX_MARKUP_DEPTH)
    return Loaded(rel, text), len(data)


def mentions_cloud(text: str) -> bool:
    folded, _ = fold(text)
    return P_CLOUD.search(folded) is not None


# --- baseline ----------------------------------------------------------------------------


def baseline_entries(findings: Sequence[Finding]) -> list[dict[str, object]]:
    counts: dict[tuple[str, str, str], int] = {}
    for f in findings:
        counts[f.key()] = counts.get(f.key(), 0) + 1
    return [
        {"path": p, "rule": r, "text": t, "count": c} for (p, r, t), c in sorted(counts.items())
    ]


def write_baseline(path: Path, label: str, findings: Sequence[Finding], force: bool) -> int:
    if path.is_symlink():
        raise InputError("not_regular", path=label)
    if path.exists() and not force:
        raise InputError("baseline_exists", path=label)
    entries = baseline_entries(findings)
    body = json.dumps({"format": BASELINE_FORMAT, "entries": entries}, ensure_ascii=False, indent=1)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body + "\n")
    except OSError as e:
        raise InputError("cannot_read", path=label, why=type(e).__name__) from None
    return len(entries)


def read_baseline(path: Path, label: str) -> dict[tuple[str, str, str], int]:
    if not path.exists() and not path.is_symlink():
        raise InputError("baseline_missing", path=label)
    data = read_regular(path, label, MAX_BASELINE_BYTES)
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        raise InputError("baseline_bad", path=label, why=type(e).__name__) from None
    if not isinstance(obj, dict) or obj.get("format") != BASELINE_FORMAT:
        raise InputError("baseline_bad", path=label, why="format")
    entries = obj.get("entries")
    if not isinstance(entries, list) or len(entries) > MAX_BASELINE_ENTRIES:
        raise InputError("baseline_bad", path=label, why="entries")
    result: dict[tuple[str, str, str], int] = {}
    for e in entries:
        if (
            not isinstance(e, dict)
            or set(e) != {"path", "rule", "text", "count"}
            or not isinstance(e["path"], str)
            or not isinstance(e["text"], str)
            or e["rule"] not in RULES
            or not isinstance(e["count"], int)
            or isinstance(e["count"], bool)
            or not 1 <= e["count"] <= MAX_FINDINGS * 10
        ):
            raise InputError("baseline_bad", path=label, why="entry")
        result[(e["path"], e["rule"], e["text"])] = e["count"]
    return result


def split_known(
    findings: Sequence[Finding], baseline: dict[tuple[str, str, str], int]
) -> tuple[list[Finding], list[Finding], int]:
    """New findings, findings known from the baseline, and stale baseline entries."""
    left = dict(baseline)
    new: list[Finding] = []
    known: list[Finding] = []
    for f in findings:
        if left.get(f.key(), 0) > 0:
            left[f.key()] -= 1
            known.append(f)
        else:
            new.append(f)
    stale = sum(1 for v in left.values() if v > 0)
    return new, known, stale


# --- command line ------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="honest_claims.py",
        description=(
            "Lint honest claims in site/, README*.md and docs/*.md. "
            "Switched off unless VILNA_HONEST_CLAIMS=1."
        ),
    )
    p.add_argument("files", nargs="*", metavar="FILE", help="files from the root (default: all)")
    p.add_argument("--root", default=None, help="repository root (default: the parent of tools/)")
    p.add_argument("--baseline", metavar="FILE", help="write the baseline FILE")
    p.add_argument(
        "--check-baseline",
        action="store_true",
        help="with --baseline FILE: report only findings that are not in FILE",
    )
    p.add_argument("--force", action="store_true", help="write the baseline again if it exists")
    p.add_argument(
        "--cloud-mode",
        choices=("auto", "yes", "no"),
        default="auto",
        help="does a cloud mode exist (auto: yes when the texts mention the Vilna cloud)",
    )
    p.add_argument("--list-rules", action="store_true", help="print the rules and exit")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--show-known", action="store_true", help="also list findings in the baseline")
    p.add_argument("--lang", help="language of the messages")
    p.add_argument("--localedir", help="where the gettext catalogues are")
    return p


def list_rules(t: Translator) -> None:
    for rule in RULES.values():
        print(
            t(M["rule_line"]).format(
                rule=rule.ident,
                title=t(rule.title),
                explanation=t(rule.explanation),
                fix=t(rule.fix),
            )
        )


def finding_line(f: Finding, t: Translator) -> str:
    rule = RULES[f.rule]
    if f.rule == "HC00":
        return t(M["finding_noline"]).format(
            path=shown(f.path, 200), rule=f.rule, explanation=t(rule.explanation), fix=t(rule.fix)
        )
    return t(M["finding"]).format(
        path=shown(f.path, 200),
        line=f.line,
        rule=f.rule,
        text=shown(f.shown_text),
        explanation=t(rule.explanation),
        fix=t(rule.fix),
    )


def run(args: argparse.Namespace, t: Translator) -> int:
    root = Path(args.root) if args.root is not None else ROOT
    if not root.is_dir():
        raise InputError("bad_root", path=str(root))
    if args.check_baseline and not args.baseline:
        raise InputError("check_without_baseline")
    if args.files:
        chosen = []
        for a in args.files:
            rel = a.replace("\\", "/")
            if rel.startswith("/") or ".." in rel.split("/"):
                raise InputError("outside", path=a)
            chosen.append(rel)
        chosen = sorted(dict.fromkeys(chosen))
    else:
        chosen = tracked_files(root)
        if not chosen:
            raise InputError("no_files")
    if len(chosen) > MAX_FILES:
        raise InputError("too_many_files", limit=MAX_FILES)

    loaded: list[Loaded] = []
    total = 0
    for rel in chosen:
        item, size = load_file(root, rel)
        total += size
        if total > MAX_TOTAL_BYTES:
            raise InputError("total_big", limit=MAX_TOTAL_BYTES)
        loaded.append(item)

    if args.cloud_mode == "auto":
        cloud = any(item.text is not None and mentions_cloud(item.text) for item in loaded)
    else:
        cloud = args.cloud_mode == "yes"

    findings: list[Finding] = []
    for item in loaded:
        if item.text is None:
            findings.append(Finding(item.rel, 0, "HC00", item.problem, item.problem))
            continue
        findings.extend(
            check_text(item.rel, item.text, cloud_mode=cloud, site=item.rel.startswith("site/"))
        )
    findings.sort(key=lambda f: (f.path, f.line, f.rule, f.text))
    if len(findings) > MAX_FINDINGS:
        raise InputError("too_many_findings", limit=MAX_FINDINGS)

    if args.baseline and not args.check_baseline:
        count = write_baseline(Path(args.baseline), args.baseline, findings, args.force)
        print(t(M["written"]).format(path=shown(args.baseline, 200), count=count))
        return 0

    known: list[Finding] = []
    stale = 0
    if args.baseline:
        base = read_baseline(Path(args.baseline), args.baseline)
        findings, known, stale = split_known(findings, base)

    if args.json:
        print(
            json.dumps(
                {
                    "files": len(loaded),
                    "cloud_mode": cloud,
                    "findings": [
                        {"path": f.path, "line": f.line, "rule": f.rule, "text": f.text}
                        for f in findings
                    ],
                    "known": len(known),
                    "stale_baseline_entries": stale,
                },
                ensure_ascii=True,
            )
        )
    else:
        for f in findings:
            print(finding_line(f, t), file=sys.stderr)
        if args.show_known:
            for f in known:
                print(
                    t(M["known"]).format(path=shown(f.path, 200), line=f.line, rule=f.rule),
                    file=sys.stderr,
                )
        if stale:
            print(t(M["stale"]).format(count=stale), file=sys.stderr)
        print(t(M["summary"]).format(files=len(loaded), findings=len(findings), known=len(known)))
    return 1 if findings else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.lang is not None and not re.fullmatch(r"[A-Za-z_@.-]{1,32}", args.lang):
        print(M["bad_lang"], file=sys.stderr)
        return 2
    t = Translator(args.lang, args.localedir)
    if args.list_rules:
        list_rules(t)
        return 0
    if not enabled():
        print(f"{DOMAIN}: {t(M['switched_off'])}", file=sys.stderr)
        return 2
    try:
        return run(args, t)
    except InputError as err:
        print(f"{DOMAIN}: {err.text(t)}", file=sys.stderr)
        return 2
    except (OSError, ValueError, RecursionError) as err:
        print(f"{DOMAIN}: cannot check ({type(err).__name__}).", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
