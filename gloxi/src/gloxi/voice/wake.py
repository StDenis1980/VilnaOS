# SPDX-License-Identifier: GPL-3.0-or-later
"""The wake phrase "Hey Gloxi", recognised on this computer only (ADR 0015, "later").

There is no ready wake-word model we may ship: openWakeWord's are
CC-BY-NC-SA and English only, Porcupine needs a key. So Gloxi does not ship
a detector of its own. It uses what the person already agreed to download
for dictation: the Silero VAD cuts the sound into short phrases, Parakeet
turns each short phrase into text, and ``match`` looks for the greeting and
the name at its start. Nothing is added to the download.

Rules (the six requirements of the G74 report):

1. Everything stays in memory: the sound of a phrase is overwritten with zeros
   as soon as it is judged; nothing is written, nothing is sent.
2. Off until the person turns it on (``VoicePrefs.wake_word``).
3. While it listens the window shows it (``VoiceView.set_wake_listening``)
   and GNOME Shell shows its microphone indicator.
4. The switch in the settings (and the same command line) turns it off at once.
5. Nothing is acted on without the person: the wake phrase only opens the
   microphone for one phrase of dictation; the text waits in the field.
6. No model is added, so there is no new licence.
"""

from __future__ import annotations

import re
import unicodedata
from array import array
from collections import deque
from collections.abc import Callable, Sequence
from difflib import SequenceMatcher

from gloxi.voice.stt import RATE

# A phrase longer than this is conversation, not a call: it is dropped unheard.
MAX_PHRASE = (
    3.5  # KLX 20.12: longer phrases are not calls, and skipping them costs a third less CPU
)
WAKE_THREADS = 1  # see Recognizer.set_threads
MIN_PHRASE = 0.4  # a click or a cough
PAUSE_AFTER = 0.6  # silence that ends a phrase
PRE_ROLL = 0.3  # sound kept from before the VAD said "speech"

GREETINGS = frozenset(
    [
        "hey",
        "hei",
        "hej",
        "ey",
        "ei",
        "ej",
        "eh",
        "oi",
        "ola",
        "hola",
        "ahoj",
        "salut",
        "hallo",
        "ciao",
        "labas",
        "sveiki",
        "гей",
        "геї",
        "геі",  # the same without the diaeresis, as _plain writes it
        "хей",
        "ей",
        "эй",
        "гей-гей",
        "привіт",
        # Catalan, Galician and Basque, as Whisper writes them
        "ep",
        "epa",
        "kaixo",
        "kaisho",
        "kaiso",
        "aizu",
        "aizue",
    ]
)
NAMES = (
    "gloxi",
    "gloksi",
    "glocksi",
    "glocsi",
    "gloxy",
    "glocsy",
    "gloksy",
    "glocksy",
    "глокси",
    "глоксі",
    "глоксы",
    "глуксі",
    "глуксе",
    "глукси",
    "глоксе",
)
NAME_SIMILAR = 0.86  # "glock" (0.83 to "glocksi") must not wake it (KLX test, 20.12)


def _plain(text: str) -> list[str]:
    """Lower case, no accents, no punctuation: the words of a transcript."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    letters = "".join(c for c in decomposed if not unicodedata.combining(c) or c == "\u0306")
    return re.findall(r"[\w'-]+", unicodedata.normalize("NFC", letters))


def _is_name(word: str) -> bool:
    return any(SequenceMatcher(None, word, name).ratio() >= NAME_SIMILAR for name in NAMES)


def match(text: str) -> str | None:
    """None if ``text`` does not start with "Hey Gloxi"; else what follows the name.

    The greeting may be left out only if the name stands alone ("Gloxi."), which
    a transcript of a single word rarely gives by chance; with other words
    before the name it must be one of the greetings. Words after the name are
    returned, so "Hey Gloxi, what's the weather" is understood in one breath.
    """
    spans = list(re.finditer(r"[\w'-]+", text))
    words = [_plain(m.group())[0] if _plain(m.group()) else "" for m in spans]
    for position in range(min(len(words), 3)):
        if not _is_name(words[position]):
            continue
        before = words[:position]
        if before and not (len(before) == 1 and before[0] in GREETINGS):
            return None
        return text[spans[position].end() :].lstrip(" ,;:.!-–—").strip()
    return None


class WakeWatcher:
    """Cuts the microphone's sound into phrases and asks ``judge`` about each.

    ``detector`` says whether a piece holds speech (``SpeechDetector``);
    ``judge`` gets the samples of one short phrase and returns what to do with
    it (the transcript match), and the samples are zeroed afterwards.
    """

    def __init__(
        self,
        detector: Callable[[Sequence[float]], bool],
        judge: Callable[[array], None],
        *,
        rate: int = RATE,
        max_phrase: float = MAX_PHRASE,
        min_phrase: float = MIN_PHRASE,
        pause_after: float = PAUSE_AFTER,
        pre_roll: float = PRE_ROLL,
    ) -> None:
        self.detector = detector
        self.judge = judge
        self.rate = rate
        self.max_phrase = int(max_phrase * rate)
        self.min_phrase = int(min_phrase * rate)
        self.pause_after = int(pause_after * rate)
        self._ring: deque[array] = deque()
        self._ring_len = 0
        self._ring_max = int(pre_roll * rate)
        self._phrase: array | None = None
        self._quiet = 0
        self._dropped = False  # the phrase is too long; wait for silence

    def feed(self, samples: Sequence[float]) -> None:
        piece = array("f", samples)
        if not len(piece):
            return
        speech = self.detector(piece)
        if self._phrase is None:
            if speech:
                self._phrase = array("f")
                for old in self._ring:
                    self._phrase.extend(old)
                self._ring.clear()
                self._ring_len = 0
                self._quiet = 0
                self._dropped = False
                self._add(piece, speech)
            else:
                self._remember(piece)
            return
        self._add(piece, speech)

    def _remember(self, piece: array) -> None:
        self._ring.append(piece)
        self._ring_len += len(piece)
        while self._ring_len - len(self._ring[0]) >= self._ring_max:
            self._ring_len -= len(self._ring.popleft())

    def _add(self, piece: array, speech: bool) -> None:
        phrase = self._phrase
        if phrase is None:
            return
        self._quiet = 0 if speech else self._quiet + len(piece)
        if not self._dropped:
            phrase.extend(piece)
            if len(phrase) - self._quiet > self.max_phrase:  # the pause does not count
                self._dropped = True
                self._wipe(phrase)
                phrase = self._phrase = array("f")
        if self._quiet >= self.pause_after:
            self._phrase = None
            if not self._dropped and len(phrase) - self._quiet >= self.min_phrase:
                try:
                    self.judge(phrase)
                finally:
                    self._wipe(phrase)
            self._dropped = False

    @staticmethod
    def _wipe(sound: array) -> None:
        for i in range(len(sound)):
            sound[i] = 0.0
        del sound[:]

    def wipe(self) -> None:
        """Switched off: whatever is held is overwritten."""
        if self._phrase is not None:
            self._wipe(self._phrase)
        self._phrase = None
        for old in self._ring:
            self._wipe(old)
        self._ring.clear()
        self._ring_len = 0
