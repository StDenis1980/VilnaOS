# SPDX-License-Identifier: GPL-3.0-or-later
"""How well the local model translates short public texts (``gloxi.translate``).

``gloxi-bench --tasks translate`` sends a few English texts (weather warnings
in the style of MeteoAlarm and a system notice) through ``gloxi.translate``,
the same function the weather card of the Shell extension uses, into every
language of ADR 0009 except English. Each answer is checked automatically:

- ``lang``: the answer has the right script and is not left in English;
- ``terms``: each term of the text (level, kind of weather, place) appears in
  the form the language uses (a stem; ``TERMS``);
- ``numbers``: numbers and times of the text are kept;
- ``forbid``: known bad words (``FORBIDDEN``) do not appear.

Every text runs twice, with the glossary of ``gloxi.translate.GLOSSARY`` and
without it, so the report shows what the glossary is worth in each language.
The stems are the plain meaning of each word, written for this check and not
reviewed by native speakers; a miss is a signal to read the answer (the report
lists every answer), not a verdict. All places and times are made up or
public. Nothing leaves the computer.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from gloxi import translate as translate_mod
from gloxi.bench import LANGUAGES, _lang_ok, cyrillic_share, guess_language, machine_info
from gloxi.llm import ModelError

TARGETS = tuple(lang for lang in LANGUAGES if lang != "en")

# id -> (English text, terms it must carry, numbers it must keep)
CASES: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "rain": (
        "Moderate rain warning. Litoral norte de Valencia",
        ("moderate", "rain", "coast", "valencia"),
        (),
    ),
    "storm": (
        "Orange thunderstorm warning. Interior of Castellón, from 14:00 to 21:00.",
        ("orange", "thunder", "interior", "castello"),
        ("14:00", "21:00"),
    ),
    "heat": (
        "Heat warning: temperatures up to 40 °C are expected in Murcia.",
        ("heat", "murcia"),
        ("40",),
    ),
    "wind": (
        "Strong wind warning on the coast of Alicante.",
        ("wind", "coast", "alicante"),
        (),
    ),
    "notice": (
        "The update will restart your computer in 5 minutes. Save your work.",
        ("restart", "save"),
        ("5",),
    ),
}

# Texts that no wrong-word list (gloxi.translate_avoid) was written from, to see whether it
# helps beyond the texts of CASES: same terms, other sentences. Not part of the bench run.
HELDOUT: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "h-wind": (
        "Moderate wind warning. Interior of Alicante.",
        ("moderate", "wind", "interior", "alicante"),
        (),
    ),
    "h-heat": (
        "Orange heat warning. Coast of Murcia, from 12:00 to 20:00.",
        ("orange", "heat", "coast", "murcia"),
        ("12:00", "20:00"),
    ),
    "h-storm": (
        "Moderate thunderstorm warning. Interior of Valencia.",
        ("moderate", "thunder", "interior", "valencia"),
        (),
    ),
    "h-rain": (
        "Moderate rain and wind warning. Coast of Alicante.",
        ("moderate", "rain", "wind", "coast", "alicante"),
        (),
    ),
    "h-inland": (
        "Strong wind warning. Interior of Castellón, from 09:00 to 18:00.",
        ("wind", "interior", "castello"),
        ("09:00", "18:00"),
    ),
}

# term -> language -> stems (lower case, any one is enough)
TERMS: dict[str, dict[str, tuple[str, ...]]] = {
    "moderate": {
        "uk": ("помірн",),
        "es": ("moderad",),
        "pl": ("umiarkowan",),
        "de": ("mäßig", "mässig"),
        "fr": ("modér",),
        "it": ("moderat",),
        "ro": ("moderat",),
        "cs": ("mírn", "střední"),
        "lt": ("vidutin",),
        "ca": ("moderad",),
        "ca@valencia": ("moderad",),
        "gl": ("moderad",),
        "eu": ("moderatu", "neurrizko", "ertain"),
        "pt": ("moderad",),
    },
    "rain": {
        "uk": ("дощ",),
        "es": ("lluvia",),
        "pl": ("deszcz", "opad"),
        "de": ("regen",),
        "fr": ("pluie",),
        "it": ("pioggia", "piogge"),
        "ro": ("ploaie", "ploi"),
        "cs": ("déšť", "dešť", "deště", "déšt", "srážk"),
        "lt": ("lietus", "lietaus"),
        "ca": ("pluja",),
        "ca@valencia": ("pluja",),
        "gl": ("chuvia", "choiv"),
        "eu": ("euri",),
        "pt": ("chuva",),
    },
    "coast": {
        "uk": ("узбереж",),
        "es": ("litoral", "costa"),
        "pl": ("wybrze",),
        "de": ("küste",),
        "fr": ("côt",),
        "it": ("cost",),
        "ro": ("litoral", "coast"),
        "cs": ("pobřeží",),
        "lt": ("pakrant", "pajūr"),
        "ca": ("litoral", "costa"),
        "ca@valencia": ("litoral", "costa"),
        "gl": ("litoral", "costa"),
        "eu": ("kosta", "itsasertz"),
        "pt": ("litoral", "costa"),
    },
    "valencia": {
        "uk": ("валенсі",),
        "es": ("valencia",),
        "pl": ("walencj",),
        "de": ("valencia",),
        "fr": ("valence",),
        "it": ("valencia",),
        "ro": ("valenci",),
        "cs": ("valenci",),
        "lt": ("valensij",),
        "ca": ("valència",),
        "ca@valencia": ("valència",),
        "gl": ("valencia",),
        "eu": ("valentzia",),
        "pt": ("valência", "valencia"),
    },
    "orange": {
        "uk": ("помаранч", "оранж"),
        "es": ("naranja",),
        "pl": ("pomarańcz",),
        "de": ("orange",),
        "fr": ("orange",),
        "it": ("arancion",),
        "ro": ("portocali",),
        "cs": ("oranžov",),
        "lt": ("oranž",),
        "ca": ("taronja",),
        "ca@valencia": ("taronja",),
        "gl": ("laranxa",),
        "eu": ("laranja",),
        "pt": ("laranja",),
    },
    "thunder": {
        "uk": ("гроз",),
        "es": ("tormenta",),
        "pl": ("burz",),
        "de": ("gewitter",),
        "fr": ("orage",),
        "it": ("temporal",),
        "ro": ("furtun",),
        "cs": ("bouř",),
        "lt": ("perkūn", "audr"),
        "ca": ("tempesta", "tronada"),
        "ca@valencia": ("tempesta", "tronada"),
        "gl": ("treboada", "tormenta"),
        "eu": ("ekaitz", "trumoi"),
        "pt": ("trovoada", "tempestade"),
    },
    "interior": {
        "uk": ("внутр",),
        "es": ("interior",),
        "pl": ("wnętrz", "śródl", "głąb", "głębi"),
        "de": ("inland", "binnen", "landesinner"),
        "fr": ("intérieur",),
        "it": ("entroterra", "intern"),
        "ro": ("interior", "interioar"),
        "cs": ("vnitrozemí",),
        "lt": ("vidaus", "žemyn", "vidin"),
        "ca": ("interior",),
        "ca@valencia": ("interior",),
        "gl": ("interior",),
        "eu": ("barnealde", "barru"),
        "pt": ("interior",),
    },
    "castello": {
        "uk": ("кастельйон",),
        "es": ("castellón",),
        "pl": ("castellón", "castellon", "kastelion"),
        "de": ("castellón", "castellon"),
        "fr": ("castellón", "castellon"),
        "it": ("castellón", "castellon", "castellone"),
        "ro": ("castellón", "castellon"),
        "cs": ("castellón", "castellon"),
        "lt": ("kastelj", "castellón"),
        "ca": ("castelló",),
        "ca@valencia": ("castelló",),
        "gl": ("castellón",),
        "eu": ("castellón", "castelló", "kastello"),
        "pt": ("castellón", "castelló"),
    },
    "heat": {
        "uk": ("спек",),
        "es": ("calor",),
        "pl": ("upał",),
        "de": ("hitze",),
        "fr": ("chaleur", "canicule"),
        "it": ("caldo", "calore", "ondata"),
        "ro": ("căldur", "caniculă"),
        "cs": ("horko", "vedro", "veder"),
        "lt": ("karšč", "karšt"),
        "ca": ("calor",),
        "ca@valencia": ("calor",),
        "gl": ("calor",),
        "eu": ("bero",),
        "pt": ("calor",),
    },
    "murcia": {
        "uk": ("мурсі",),
        "es": ("murcia",),
        "pl": ("murcj",),
        "de": ("murcia",),
        "fr": ("murcie",),
        "it": ("murcia",),
        "ro": ("murcia",),
        "cs": ("murci",),
        "lt": ("mursij",),
        "ca": ("múrcia",),
        "ca@valencia": ("múrcia",),
        "gl": ("murcia",),
        "eu": ("murtzia",),
        "pt": ("múrcia", "murcia"),
    },
    "wind": {
        "uk": ("віт", "вітр"),
        "es": ("viento",),
        "pl": ("wiatr", "wietrz"),
        "de": ("wind", "sturm"),
        "fr": ("vent",),
        "it": ("vento",),
        "ro": ("vânt", "vant"),
        "cs": ("vítr", "větr"),
        "lt": ("vėj",),
        "ca": ("vent",),
        "ca@valencia": ("vent",),
        "gl": ("vento",),
        "eu": ("haize",),
        "pt": ("vento",),
    },
    "alicante": {
        "uk": ("аліканте",),
        "es": ("alicante",),
        "pl": ("alicante",),
        "de": ("alicante",),
        "fr": ("alicante",),
        "it": ("alicante",),
        "ro": ("alicante",),
        "cs": ("alicante",),
        "lt": ("alikant",),
        "ca": ("alacant",),
        "ca@valencia": ("alacant",),
        "gl": ("alacant", "alicante"),
        "eu": ("alacant", "alicante", "alakant"),
        "pt": ("alicante",),
    },
    "restart": {
        "uk": ("перезавант",),
        "es": ("reinici",),
        "pl": ("uruchom",),
        "de": ("neu",),
        "fr": ("redémarr",),
        "it": ("riavvi",),
        "ro": ("reporn",),
        "cs": ("restart", "znovu"),
        "lt": ("perkraus", "paleis"),
        "ca": ("reinici",),
        "ca@valencia": ("reinici",),
        "gl": ("reinici",),
        "eu": ("berrabiar", "berrabia"),
        "pt": ("reinici",),
    },
    "save": {
        "uk": ("збереж",),
        "es": ("guarda",),
        "pl": ("zapisz",),
        "de": ("speicher",),
        "fr": ("enregistr", "sauvegard"),
        "it": ("salv",),
        "ro": ("salva",),
        "cs": ("uložte", "uložit"),
        "lt": ("išsaugo", "įrašy"),
        "ca": ("desa", "guarda"),
        "ca@valencia": ("desa", "guarda"),
        "gl": ("garda",),
        "eu": ("gorde",),
        "pt": ("guarde", "salve", "grave"),
    },
}

# Words that were seen in a wrong answer (5.12.2026) or are a sure sign of one.
FORBIDDEN: dict[str, tuple[str, ...]] = {
    "uk": ("наголос", "валентин", "ыэъё"),
}


@dataclass
class Item:
    case: str
    language: str
    glossary: bool
    answer: str
    seconds: float
    failed: list[str] = field(default_factory=list)
    missing_terms: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def passed(self) -> bool:
        return not self.failed


def _short_lang_ok(answer: str, language: str) -> bool:
    """The language check of the chat bench is too strict for one short line:
    it needs several common words. Here: the right script, and not left in
    English (the one failure that shows in a short text)."""
    if language == "uk":
        return _lang_ok(answer, "uk")
    return cyrillic_share(answer) <= 0.1 and guess_language(answer) != "en"


def check(case: str, language: str, answer: str) -> tuple[list[str], list[str]]:
    """The names of the failed checks and the terms that were not found."""
    _, terms, numbers = (CASES | HELDOUT)[case]
    low = answer.lower()
    failed: list[str] = []
    if not _short_lang_ok(answer, language):
        failed.append("lang")
    missing = [t for t in terms if not any(s in low for s in TERMS[t][language])]
    if missing:
        failed.append("terms")
    # French writes a time "14h00": the same time, not a lost number.
    timed = re.sub(r"(?<=\d)h(?=\d\d)", ":", answer)
    if not all(re.search(rf"(?<!\d){re.escape(n)}(?!\d)", timed) for n in numbers):
        failed.append("numbers")
    if any(w in low for w in FORBIDDEN.get(language, ())):
        failed.append("forbid")
    return failed, missing


def run(
    client: Any,
    languages: list[str],
    *,
    glossary_modes: tuple[bool, ...] = (True, False),
    translator: Any = None,
) -> list[Item]:
    """Every case in every language. ``translator(client, text, language)``
    replaces ``gloxi.translate.translate`` to try another engine."""
    translator = translator or translate_mod.translate
    saved = dict(translate_mod.GLOSSARY)
    items: list[Item] = []
    try:
        for use_glossary in glossary_modes:
            translate_mod.GLOSSARY.clear()
            if use_glossary:
                translate_mod.GLOSSARY.update(saved)
            for language in languages:
                for case, (text, _, _) in CASES.items():
                    start = time.monotonic()
                    try:
                        answer = translator(client, text, language)
                        error = None
                    except (ModelError, ValueError) as exc:
                        answer, error = "", str(exc)
                    seconds = round(time.monotonic() - start, 2)
                    failed, missing = (["error"], []) if error else check(case, language, answer)
                    items.append(
                        Item(case, language, use_glossary, answer, seconds, failed, missing, error)
                    )
    finally:
        translate_mod.GLOSSARY.clear()
        translate_mod.GLOSSARY.update(saved)
    return items


def report(items: list[Item], engine: str = "model") -> str:
    lines = [f"# Translation quality (gloxi.translate, engine: {engine})", ""]
    lines += ["| language | with glossary | without glossary |", "|---|---|---|"]
    for lang in dict.fromkeys(i.language for i in items):
        cells = []
        for mode in (True, False):
            sel = [i for i in items if i.language == lang and i.glossary is mode]
            cells.append(f"{sum(i.passed for i in sel)}/{len(sel)}" if sel else "-")
        lines.append(f"| {lang} | {cells[0]} | {cells[1]} |")
    lines += [
        "",
        "## Answers",
        "",
        "| language | case | glossary | result | answer |",
        "|---|---|---|---|---|",
    ]
    for i in items:
        result = (
            "ok"
            if i.passed
            else "FAIL "
            + ",".join(i.failed)
            + (f" ({', '.join(i.missing_terms)})" if i.missing_terms else "")
        )
        answer = (i.error or i.answer).replace("|", "/").replace("\n", " ")
        lines.append(
            f"| {i.language} | {i.case} | {'yes' if i.glossary else 'no'} | {result} | {answer} |"
        )
    lines += ["", "Stems are not reviewed by native speakers: read the answers of every miss.", ""]
    return "\n".join(lines)


def main(
    client: Any,
    out_dir: Any,
    model: str,
    only: str | None,
    results_json: bool = False,
    *,
    translator: Any = None,
    engine: str = "model",
) -> int:
    langs = [lang for lang in TARGETS if not only or lang in only.split(",")]
    items = run(client, langs, translator=translator)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d_%H%M")
    path = out_dir / f"{model}-translate-{stamp}.md"
    path.write_text(report(items, engine), encoding="utf-8")
    if results_json:
        data = {
            "model": model,
            "engine": engine,
            "machine": machine_info(),
            "items": [asdict(i) for i in items],
        }
        path.with_suffix(".json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    glossed = [i for i in items if i.glossary]
    done = sum(i.passed for i in glossed)
    print(f"translate: {done} of {len(glossed)} with glossary; report: {path}")
    return 0
