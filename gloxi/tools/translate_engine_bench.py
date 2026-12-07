# SPDX-License-Identifier: GPL-3.0-or-later
"""Try another translation engine on the ``gloxi-bench --tasks translate`` texts.

An experiment, not part of Gloxi: it needs ``ctranslate2``, ``sentencepiece``
and ``transformers`` (not dependencies of Gloxi) and a MADLAD-400 3B model
(Apache-2.0) converted with ``ct2-transformers-converter``. It runs the same
cases and checks as the model bench, without the glossary, and writes the same
report next to the others.

    python tools/translate_engine_bench.py MODEL_DIR --out results [--only uk,es]
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gloxi.bench import translate_scenario as ts  # noqa: E402

# MADLAD-400 target tags by Gloxi language code; Valencian has no tag of its own.
TAGS = {
    "uk": "uk",
    "es": "es",
    "pl": "pl",
    "de": "de",
    "fr": "fr",
    "it": "it",
    "ro": "ro",
    "cs": "cs",
    "lt": "lt",
    "ca": "ca",
    "ca@valencia": "ca",
    "gl": "gl",
    "eu": "eu",
    "pt": "pt",
}


SENTENCE_END = re.compile(r"(?<=[.!?])(?:\s+|(?=[^\W\d_a-z]))")


def sentences(text: str) -> list[str]:
    return [s for s in SENTENCE_END.split(text.strip()) if s]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("model_dir", type=Path)
    parser.add_argument("--out", type=Path, default=Path("bench-results"))
    parser.add_argument("--only")
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()

    import ctranslate2
    import sentencepiece

    sp = sentencepiece.SentencePieceProcessor(str(args.model_dir / "sentencepiece.model"))
    engine = ctranslate2.Translator(str(args.model_dir), device="cpu", intra_threads=args.threads)

    def translator(_client, text: str, language: str) -> str:
        # One sentence in, one sentence out: what the model adds after it is a
        # repeat or made up. No repetition penalty: it changed "21:00" to "21:30".
        batch = [sp.encode(f"<2{TAGS[language]}> {s}", out_type=str) for s in sentences(text)]
        out = engine.translate_batch(batch, beam_size=4, max_decoding_length=256)
        return " ".join(sentences(sp.decode(r.hypotheses[0]))[0] for r in out if r.hypotheses[0])

    langs = [lang for lang in ts.TARGETS if not args.only or lang in args.only.split(",")]
    items = ts.run(None, langs, glossary_modes=(False,), translator=translator)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"madlad400-3b-translate-{time.strftime('%Y-%m-%d_%H%M')}.md"
    path.write_text(ts.report(items), encoding="utf-8")
    print(f"{sum(i.passed for i in items)} of {len(items)}; report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
