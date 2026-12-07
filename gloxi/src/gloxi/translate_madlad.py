# SPDX-License-Identifier: GPL-3.0-or-later
"""The translation model for short public texts (MADLAD-400 3B, Apache-2.0).

On the fixed texts of ``gloxi-bench --tasks translate`` (5 texts, 14 languages,
6.12.2026) the chat model Qwen3 4B passed 19 to 22 of 70 checks and this model
57 of 70, in about 2 seconds a text on four processor threads and 5.5 GB of
memory. It is off by default: ``[translate] engine = "madlad"`` turns it on,
and only if the converted model is in the models folder
(``madlad400-3b-ct2/``) and ``ctranslate2`` and ``sentencepiece`` can be
imported. Otherwise, and on any error, ``gloxi.translate`` (the chat model)
translates, so the engine never makes a translation worse than before.

What the bench found, and the code does:

- The model translates one sentence at a time and only the first sentence of
  each answer is kept: given several sentences it repeats them, and what it
  adds after a sentence is made up.
- No repetition penalty: it changed "21:00" into "21:30".
- Numbers and times of the source must come back, else the answer is
  refused (the chat model then translates).
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from gloxi.engine import ModelFile, download

_REPO = "https://huggingface.co/StDenys1980/madlad400-3b-mt-ct2-int8/resolve/"
# A fixed revision of the repository, so the files cannot change under the
# hashes. The weights are Google's google/madlad400-3b-mt (Apache-2.0),
# converted to int8 with ct2-transformers-converter on 6.12.2026.
REVISION = "10eb4cda8b1cb95b11689f67a9cb8d3100c09d21"
_SOURCE = "Hugging Face, StDenys1980/madlad400-3b-mt-ct2-int8 (Google's MADLAD-400 3B, converted)"
FILES = tuple(
    ModelFile(
        name="MADLAD-400 3B translation model (int8)",
        filename=name,
        url=f"{_REPO}{REVISION}/{name}",
        sha256=sha,
        size=size,
        source=_SOURCE,
        licence="Apache-2.0",
    )
    for name, size, sha in (
        ("model.bin", 2950208290,
         "890ed3b7e4654dcf1b9e7f2ce6ce641447462e782881e81aac443568eb1ca702"),
        ("config.json", 224,
         "90fb54962455a4e0a0bc7235c0f063d7e46d9c1a1ae003af8059809abd6aeece"),
        ("shared_vocabulary.json", 5477099,
         "c327551ce3ca6efc7b437e11a267f79979893332dda8a1d146e2c950815193f8"),
        ("sentencepiece.model", 4427844,
         "ef11ac9a22c7503492f56d48dce53be20e339b63605983e9f27d2cd0e0f3922c"),
        ("LICENSE", 11357,
         "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"),
    )
)  # fmt: skip
TOTAL_SIZE = sum(f.size for f in FILES)

FOLDER = "madlad400-3b-ct2"
# The tag of each language in the model; Valencian has none of its own.
TAGS = {
    "uk": "uk", "en": "en", "es": "es", "pl": "pl", "de": "de", "fr": "fr", "it": "it",
    "ro": "ro", "cs": "cs", "lt": "lt", "ca": "ca", "ca@valencia": "ca", "gl": "gl",
    "eu": "eu", "pt": "pt",
}  # fmt: skip

_SENTENCE_END = re.compile(r"(?<=[.!?])(?:\s+|(?=[^\W\d_a-z]))")
_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")


def sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_END.split(text.strip()) if s]


def model_folder(models: Path) -> Path:
    return models / FOLDER


def available(models: Path) -> bool:
    """The converted model is there and the libraries can be imported."""
    folder = model_folder(models)
    if not (folder / "model.bin").is_file() or not (folder / "sentencepiece.model").is_file():
        return False
    try:
        import ctranslate2  # noqa: F401
        import sentencepiece  # noqa: F401
    except ImportError:
        return False
    return True


def download_model(
    models: Path,
    *,
    progress: Callable[[int, int], None] = lambda done, total: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Path:
    """Fetch the files into the models folder, each checked against its SHA-256.

    The person asks for this (``gloxi translate-model``); nothing downloads by
    itself. Raises ``gloxi.engine.EngineError`` when a file is damaged.
    """
    folder = model_folder(models)
    base = 0
    for file in FILES:

        def part(done: int, _total: int, base: int = base) -> None:
            progress(base + done, TOTAL_SIZE)

        download(file, folder, progress=part, cancelled=cancelled)
        base += file.size
    return folder


def numbers_kept(source: str, answer: str) -> bool:
    return all(n in answer for n in _NUMBER.findall(source))


class Madlad:
    """The model, loaded when the first text comes and kept for the next."""

    def __init__(self, models: Path, *, threads: int = 4) -> None:
        self.folder = model_folder(models)
        self.threads = threads
        self._engine: Any = None
        self._sp: Any = None
        self._lock = threading.Lock()

    def _load(self) -> None:
        import ctranslate2
        import sentencepiece

        self._sp = sentencepiece.SentencePieceProcessor(str(self.folder / "sentencepiece.model"))
        self._engine = ctranslate2.Translator(
            str(self.folder), device="cpu", intra_threads=self.threads
        )

    def translate(self, text: str, language: str) -> str:
        tag = TAGS.get(language)
        parts = sentences(text)
        if tag is None or not parts:
            raise ValueError(f"cannot translate into {language!r}")
        with self._lock:
            if self._engine is None:
                self._load()
            batch = [self._sp.encode(f"<2{tag}> {s}", out_type=str) for s in parts]
            out = self._engine.translate_batch(batch, beam_size=4, max_decoding_length=256)
            done = []
            for result in out:
                first = sentences(self._sp.decode(result.hypotheses[0]))
                if not first:
                    raise ValueError("the translation model gave no sentence")
                done.append(first[0])
        answer = " ".join(done)
        if not numbers_kept(text, answer):
            raise ValueError("the translation lost a number")
        return answer


def chain(
    primary: Callable[[str, str], str], fallback: Callable[[str, str], str]
) -> Callable[[str, str], str]:
    """``primary``, and ``fallback`` when it fails for any reason."""

    def run(text: str, language: str) -> str:
        try:
            return primary(text, language)
        except Exception:  # noqa: BLE001 - a translation must not fail because of the extra model
            return fallback(text, language)

    return run
