# SPDX-License-Identifier: GPL-3.0-or-later
"""Longer texts through the translation model (``gloxi.translate_madlad.Worker``).

The five short texts of ``gloxi-bench --tasks translate`` say little about a
paragraph. This runs ten made-up English texts (news about weather and roads,
emails with dates and times, long weather warnings) into some languages and
checks what can be checked by machine: the number of sentences, that every
number and time of the source comes back, and that no sentence is repeated.
It writes every answer, so a person who reads the language can judge them.

    python tools/translate_long_bench.py MODELS_DIR --out results [--only uk,es]

MODELS_DIR holds ``madlad400-3b-ct2/`` (``gloxi translate-model`` fetches it).
Needs ``ctranslate2`` and ``sentencepiece``. All names and numbers are made up.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gloxi import translate_madlad as tm  # noqa: E402

LANGUAGES = ("uk", "es", "pl", "lt", "eu")

TEXTS = {
    "news-1": (
        "A storm will reach the coast of Valencia on Thursday evening. Winds of up to 90 km/h "
        "are expected between 18:00 and 23:00. The port of Gandia will close at 17:30. "
        "Residents should keep away from the beach."
    ),
    "news-2": (
        "The A-7 motorway is closed between Sagunto and Puzol after an accident at 14:20. "
        "Traffic is diverted through the old road. The delay is about 45 minutes. "
        "Drivers are asked to avoid the area until 19:00."
    ),
    "news-3": (
        "Temperatures will fall to 3 degrees on Saturday morning. A thin layer of ice may form "
        "on roads in the interior of Castellon. The authorities have prepared 12 salt trucks. "
        "The cold will last until Monday."
    ),
    "news-4": (
        "Heavy rain is forecast for the north of Alicante from midnight. Up to 60 litres per "
        "square metre may fall in 12 hours. Several rivers could rise quickly. People living "
        "near them should move belongings from the ground floor."
    ),
    "mail-1": (
        "Hello. The meeting is moved to 3 March at 10:30 in room 4. Please bring the report "
        "and the list of 25 items. If you cannot come, tell me by Friday. Thank you."
    ),
    "mail-2": (
        "Your parcel was sent on 12 December and should arrive between 9:00 and 13:00 on "
        "15 December. The courier will call 30 minutes before. Please be at home."
    ),
    "mail-3": (
        "The lesson on Tuesday starts at 17:15 instead of 16:00. We will meet at the main "
        "entrance. The lesson lasts 90 minutes. Wear comfortable shoes."
    ),
    "warn-1": (
        "Orange warning for thunderstorms. Interior of Castellon, from 14:00 to 21:00. "
        "Strong gusts and hail are possible. Avoid mountain paths and rivers. "
        "Do not shelter under trees."
    ),
    "warn-2": (
        "Yellow warning for high temperatures. Murcia and the Vega Baja, from 12:00 to 20:00. "
        "Temperatures up to 40 degrees are expected. Drink water often. "
        "Avoid physical work outdoors in the afternoon."
    ),
    "warn-3": (
        "Red warning for coastal waves. North coast of Valencia, from 06:00 on Friday to 06:00 "
        "on Saturday. Waves of 5 metres are expected. Sea trips are forbidden. "
        "Stay away from the sea wall."
    ),
}

_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")


def repeated(text: str) -> bool:
    parts = [re.sub(r"\W+", " ", s).strip().casefold() for s in tm.sentences(text)]
    return len(parts) != len(set(parts))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("models", type=Path)
    parser.add_argument("--out", type=Path, default=Path("bench-results"))
    parser.add_argument("--only")
    args = parser.parse_args()

    worker = tm.Worker(args.models, idle=600.0)
    langs = [lang for lang in LANGUAGES if not args.only or lang in args.only.split(",")]
    rows, answers = [], []
    try:
        for lang in langs:
            for key, text in TEXTS.items():
                start = time.monotonic()
                try:
                    out = worker.translate(text, lang)
                    error = ""
                except Exception as exc:  # noqa: BLE001 - recorded in the report
                    out, error = "", f"{type(exc).__name__}: {exc}"
                took = time.monotonic() - start
                kept = all(n in out for n in _NUMBER.findall(text))
                rows.append(
                    (
                        lang,
                        key,
                        f"{took:.1f}",
                        f"{len(tm.sentences(text))}/{len(tm.sentences(out))}",
                        "yes" if kept else "NO",
                        "REPEAT" if repeated(out) else "no",
                        error,
                    )
                )
                answers.append(f"- **{lang} {key}:** {out or error}")
    finally:
        worker._stop()
    lines = ["# Long texts (translate_madlad.Worker)", ""]
    lines += ["| language | text | seconds | sentences in/out | numbers kept | repeat | error |"]
    lines += ["|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    lines += ["", "## Answers", "", *answers, ""]
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"madlad-long-{time.strftime('%Y-%m-%d_%H%M')}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
