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
- It works in a process of its own (``Worker``) that ends after two idle
  minutes: dropping the model inside Gloxi's process gave back only about
  3 of its 5.5 GiB. Without 8 GiB free memory it does not start and the
  chat model translates.
- Numbers and times of the source must come back, else the answer is
  refused (the chat model then translates).
"""

from __future__ import annotations

import multiprocessing
import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from gloxi import translate_avoid as avoid
from gloxi.engine import ModelFile, download
from gloxi.numbers import added_brace_markers, numbers_in_order

# A fixed revision of the repository, so the files cannot change under the
# hashes. The weights are Google's google/madlad400-3b-mt (Apache-2.0),
# converted to int8 with ct2-transformers-converter on 6.12.2026.
REVISION = "10eb4cda8b1cb95b11689f67a9cb8d3100c09d21"
_SOURCE = "Hugging Face, StDenys1980/madlad400-3b-mt-ct2-int8 (Google's MADLAD-400 3B, converted)"
FILES = (
    ModelFile(
        name="MADLAD-400 3B translation model (int8)",
        filename="model.bin",
        url="https://huggingface.co/StDenys1980/madlad400-3b-mt-ct2-int8/resolve/"
        "10eb4cda8b1cb95b11689f67a9cb8d3100c09d21/model.bin",
        sha256="890ed3b7e4654dcf1b9e7f2ce6ce641447462e782881e81aac443568eb1ca702",
        size=2950208290,
        source=_SOURCE,
        licence="Apache-2.0",
    ),
    ModelFile(
        name="MADLAD-400 3B translation model (int8)",
        filename="config.json",
        url="https://huggingface.co/StDenys1980/madlad400-3b-mt-ct2-int8/resolve/"
        "10eb4cda8b1cb95b11689f67a9cb8d3100c09d21/config.json",
        sha256="90fb54962455a4e0a0bc7235c0f063d7e46d9c1a1ae003af8059809abd6aeece",
        size=224,
        source=_SOURCE,
        licence="Apache-2.0",
    ),
    ModelFile(
        name="MADLAD-400 3B translation model (int8)",
        filename="shared_vocabulary.json",
        url="https://huggingface.co/StDenys1980/madlad400-3b-mt-ct2-int8/resolve/"
        "10eb4cda8b1cb95b11689f67a9cb8d3100c09d21/shared_vocabulary.json",
        sha256="c327551ce3ca6efc7b437e11a267f79979893332dda8a1d146e2c950815193f8",
        size=5477099,
        source=_SOURCE,
        licence="Apache-2.0",
    ),
    ModelFile(
        name="MADLAD-400 3B translation model (int8)",
        filename="sentencepiece.model",
        url="https://huggingface.co/StDenys1980/madlad400-3b-mt-ct2-int8/resolve/"
        "10eb4cda8b1cb95b11689f67a9cb8d3100c09d21/sentencepiece.model",
        sha256="ef11ac9a22c7503492f56d48dce53be20e339b63605983e9f27d2cd0e0f3922c",
        size=4427844,
        source=_SOURCE,
        licence="Apache-2.0",
    ),
    ModelFile(
        name="MADLAD-400 3B translation model (int8)",
        filename="LICENSE",
        url="https://huggingface.co/StDenys1980/madlad400-3b-mt-ct2-int8/resolve/"
        "10eb4cda8b1cb95b11689f67a9cb8d3100c09d21/LICENSE",
        sha256="c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
        size=11357,
        source=_SOURCE,
        licence="Apache-2.0",
    ),
)
TOTAL_SIZE = sum(f.size for f in FILES)

FOLDER = "madlad400-3b-ct2"
# The tag of each language in the model; Valencian has none of its own.
TAGS = {
    "uk": "uk", "en": "en", "es": "es", "pl": "pl", "de": "de", "fr": "fr", "it": "it",
    "ro": "ro", "cs": "cs", "lt": "lt", "ca": "ca", "ca@valencia": "ca", "gl": "gl",
    "eu": "eu", "pt": "pt",
}  # fmt: skip

# A stop is followed by white space, or by a capital letter with none ("Alicante.Alerta"):
# the model sometimes glues its repeated sentence on like that.
_AFTER_STOP = re.compile(r"(?<=[.!?])(?:\s+|(?=\w))")
_DIGITS = re.compile(r"\d+")
_WORD = re.compile(r"\w+")
_OPENERS = "\"'(\u00ab\u201c\u00bf\u00a1"


def _ends_sentence(before: str, after: str) -> bool:
    """A full stop ends a sentence unless it follows a number or a one-letter
    abbreviation ("12 d.", "o godz.") or the next word does not start a sentence."""
    if not after or not (after[0].isupper() or after[0] in _OPENERS):
        return False
    last = before.split()[-1] if before.split() else ""
    word = last.rstrip(".!?")
    # "{1}" stands for a number the caller took out of the text (gloxi.numbers).
    number = word.isdigit() or re.fullmatch(r"\{\d+\}", word) is not None
    return not (last.endswith(".") and (number or len(word) == 1))


def sentences(text: str) -> list[str]:
    text = text.strip()
    parts: list[str] = []
    start = 0
    for match in _AFTER_STOP.finditer(text):
        # With no space the stop must follow a lower-case letter ("Alicante.Alerta"),
        # so "U.S.A" and "3.5" stay whole.
        if (
            match.end() == match.start()
            and not text[match.start() - 2 : match.start() - 1].islower()
        ):
            continue
        if _ends_sentence(text[start : match.start()], text[match.end() :]):
            parts.append(text[start : match.start()])
            start = match.end()
    parts.append(text[start:])
    return [p for p in parts if p]


def without_repeat(sentence: str) -> str:
    """One copy of a sentence the model said twice in a row with nothing between."""
    words = sentence.split()
    half, odd = divmod(len(words), 2)
    if odd or half < 2 or words[:half] != words[half:]:
        return sentence
    return " ".join(words[:half])


# Where the optional package vilna-model-translate puts the model (OBS).
SYSTEM_MODELS = Path("/usr/share/vilna/models")


def model_folder(models: Path, system: Path = SYSTEM_MODELS) -> Path:
    """The person's own copy, else the one of the package, else where a download goes."""
    for root in (models, system):
        if (root / FOLDER / "model.bin").is_file():
            return root / FOLDER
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
    folder = models / FOLDER
    base = 0
    for file in FILES:

        def part(done: int, _total: int, base: int = base) -> None:
            progress(base + done, TOTAL_SIZE)

        download(file, folder, progress=part, cancelled=cancelled)
        base += file.size
    return folder


def _figures(text: str) -> set[str]:
    """The numbers in a text, however they are written: "10.30" and "10:30"
    give the same figures, and a lone "00" (minutes of "19:00") is not one."""
    return {g.lstrip("0") or "0" for g in _DIGITS.findall(text) if g.strip("0")}


def numbers_kept(source: str, answer: str) -> bool:
    """Every number of the source is in the answer, as often and in the same order,
    with its sign, and the answer has no other (``gloxi.numbers.numbers_in_order``)."""
    return numbers_in_order(source, answer)


def invented(source: str, answer: str) -> bool:
    """The answer repeats itself or is far longer than the source."""
    if len(answer) > 2.2 * len(source) + 40:
        return True
    words = [w.lower() for w in _WORD.findall(answer)]
    seen: set[tuple[str, ...]] = set()
    for i in range(len(words) - 2):
        gram = tuple(words[i : i + 3])
        if gram in seen:
            return True
        seen.add(gram)
    return any(a == b and len(a) > 2 for a, b in zip(words, words[1:], strict=False))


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

    def _run(self, parts: list[str], language: str, tag: str) -> list[Any]:
        """The results of the sentences, in order; a sentence with a source word
        that the model mistranslates (translate_avoid) has its wrong words forbidden."""
        groups: dict[tuple[tuple[str, ...], ...], list[int]] = {}
        wrong = [
            tuple(
                tuple(p)
                for p in avoid.sequences(s, language, lambda w: self._sp.encode(w, out_type=str))
            )
            for s in parts
        ]
        for i, bans in enumerate(wrong):
            groups.setdefault(bans, []).append(i)
        results: list[Any] = [None] * len(parts)
        for bans, indexes in groups.items():
            batch = [self._sp.encode(f"<2{tag}> {parts[i]}", out_type=str) for i in indexes]
            options: dict[str, Any] = {"beam_size": 4, "max_decoding_length": 256}
            if bans:
                options["suppress_sequences"] = [list(b) for b in bans]
            for i, result in zip(
                indexes, self._engine.translate_batch(batch, **options), strict=True
            ):
                results[i] = result
        return results

    def translate(self, text: str, language: str) -> str:
        tag = TAGS.get(language)
        parts = sentences(text)
        if tag is None or not parts:
            raise ValueError(f"cannot translate into {language!r}")
        with self._lock:
            if self._engine is None:
                self._load()
            out = self._run(parts, language, tag)
            done = []
            for result in out:
                first = sentences(self._sp.decode(result.hypotheses[0]))
                if not first:
                    raise ValueError("the translation model gave no sentence")
                done.append(without_repeat(first[0]))
        answer = " ".join(done)
        if added_brace_markers(text, answer):
            raise ValueError("the translation added a marker")
        if not numbers_kept(text, answer):
            raise ValueError("the translation changed a number")
        if invented(text, answer):
            raise ValueError("the translation repeats or adds text")
        return answer


# The model keeps about 5.5 GiB while it works, and after it is dropped
# the process gives back only about half (measured 7.12.2026): so it works in
# a process of its own that leaves when it has nothing to do, and a computer
# that does not have the memory free keeps the chat model.
NEEDS_AVAILABLE = 8 << 30
IDLE_SECONDS = 120.0
ANSWER_SECONDS = 180.0


def memory_available(meminfo: Path = Path("/proc/meminfo")) -> int | None:
    try:
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def _serve(models: str, conn: Any, idle: float) -> None:
    """The process of the model: answer until nothing was asked for ``idle`` seconds."""
    model = Madlad(Path(models))
    while conn.poll(idle):
        try:
            text, language = conn.recv()
        except EOFError:
            return
        try:
            conn.send(("ok", model.translate(text, language)))
        except Exception as exc:  # noqa: BLE001 - told to the caller, who falls back
            conn.send(("error", f"{type(exc).__name__}: {exc}"))


class Worker:
    """``Madlad`` in a process that ends, with its memory, when it is idle."""

    def __init__(
        self,
        models: Path,
        *,
        idle: float = IDLE_SECONDS,
        answer_timeout: float = ANSWER_SECONDS,
        serve: Callable[..., None] = _serve,
        available: Callable[[], int | None] = memory_available,
    ) -> None:
        self.models, self.idle, self.answer_timeout = models, idle, answer_timeout
        self._serve, self._available = serve, available
        self._lock = threading.Lock()
        self._proc: Any = None
        self._conn: Any = None

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.is_alive() and not self._conn.closed

    def _start(self) -> None:
        free = self._available()
        if free is not None and free < NEEDS_AVAILABLE:
            raise MemoryError("not enough free memory for the translation model")
        ctx = multiprocessing.get_context("spawn")
        mine, theirs = ctx.Pipe()
        proc = ctx.Process(
            target=self._serve, args=(str(self.models), theirs, self.idle), daemon=True
        )
        proc.start()
        theirs.close()
        self._proc, self._conn = proc, mine

    def _stop(self) -> None:
        if self._proc is not None:
            self._proc.kill()
            self._proc.join(5)
        if self._conn is not None:
            self._conn.close()
        self._proc = self._conn = None

    def translate(self, text: str, language: str) -> str:
        with self._lock:
            try:
                if not self._alive():
                    self._stop()
                    self._start()
                self._conn.send((text, language))
                if not self._conn.poll(self.answer_timeout):
                    raise TimeoutError("the translation model did not answer")
                kind, value = self._conn.recv()
            except (OSError, EOFError, TimeoutError, MemoryError):
                self._stop()
                raise
        if kind != "ok":
            raise ValueError(value)
        return value


def chain(
    primary: Callable[[str, str], str], fallback: Callable[[str, str], str]
) -> Callable[[str, str], str]:
    """``primary``, and ``fallback`` when it fails for any reason.

    A text of several sentences that the model refuses as a whole (one sentence
    repeated, one number lost) is tried again a sentence at a time, and only the
    sentences it still refuses go to ``fallback``: measured on ten longer texts
    (20.12.2026), 19 of 50 were refused whole although most of their sentences
    were fine.
    """

    def run(text: str, language: str) -> str:
        try:
            return primary(text, language)
        except Exception:  # noqa: BLE001 - a translation must not fail because of the extra model
            pass
        parts = sentences(text)
        if len(parts) < 2:
            return fallback(text, language)
        done = []
        for part in parts:
            try:
                done.append(primary(part, language))
            except Exception:  # noqa: BLE001 - this sentence goes to the other model
                done.append(fallback(part, language))
        return " ".join(done)

    return run
