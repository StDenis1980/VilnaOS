# SPDX-License-Identifier: Apache-2.0
"""Reversible masking: hide values behind numbered placeholders and put them back.

One :class:`Masker` lives as long as one conversation. The same value always
gets the same placeholder (``[EMAIL_1]``), so the model can still tell that two
mentions are the same person, and placeholders stay stable across turns. The
real values never leave the device: they live only in this object's memory.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any

from privacy_gateway.detectors import Kind, detect, plain
from privacy_gateway.limits import (
    _ACTIVE,
    InputTooLargeError,
    UnmaskableContentError,
    check_limit_value,
    check_text,
    limit_from_env,
    utf8_size,
)

PLACEHOLDER_RE = re.compile(r"\[([A-Z_]+?)_(\d+)\]")
# What a model may make of a placeholder: another case, brackets or separator,
# a letter or two changed ("[Email_1]", "{EMAIL 1}", "[[EMIAL_1]]", "EMAIL_1").
# Measured on 2026-11-05: Mistral models turned {PERSON_2} into {Person_2} and
# {ОСОБА_1} into {ОСАБА_1}, so the real value was not put back.
LOOSE_RE = re.compile(
    r"(?P<open>[\[{(]{1,2})\s*(?P<kind>[^\W\d_]{2,}(?:[ _-][^\W\d_]+)*)(?P<sep>[ _-]*)"
    r"(?P<n>\d{1,4})\s*(?P<close>[\]})]{1,2})"
)
_PAIRS = {"[": "]", "{": "}", "(": ")"}
# Without brackets only the exact form counts, in any case: "EMAIL_1", "email_1".
BARE_RE = re.compile(
    r"(?<![\w\[{(])(?P<kind>[A-Za-z]{2,}(?:_[A-Za-z]+)*)(?P<sep>_)(?P<n>\d{1,4})(?![\w\]})])"
)
# Told to the cloud model whenever a request carries placeholders. Measured on
# 2026-11-09 (bench/README.md): with it, 280 of 280 tasks on four providers kept
# every value; without it, 277, and changed placeholders went from 60 to 9.
PLACEHOLDER_HINT = (
    "Some values in the user's message were replaced on the user's device with "
    "placeholders such as {example}. Wherever a value belongs in your answer, copy its "
    "placeholder exactly as written, character for character: do not translate, rename, "
    "renumber, re-case or re-bracket it, even when you translate or rewrite the rest of "
    "the text."
)
# The longest placeholder a model may return, to know how much of a stream to hold back.
_MAX_PLACEHOLDER = max(len(k.value) for k in Kind) + 16


def _count_stream(seen: int, chunk: object, limit: int | None) -> int:
    """Add one streamed chunk to the byte count; refuse when the stream is too large."""
    if limit is None or not isinstance(chunk, str):
        return seen
    seen += utf8_size(chunk)
    if seen > limit:
        raise InputTooLargeError(seen, limit, "streamed answer")
    return seen


def _normalise(kind: Kind, value: str) -> str:
    # Read the value as the rules do, so "+٣٨٠ ٦٧ …" and "+٣٨٠ ٥٠ …" are two
    # numbers, not one empty key, and an invisible character does not make a new value.
    value = plain(value)[0]
    if kind is Kind.EMAIL:
        return value.lower()
    if kind in (Kind.PHONE, Kind.CARD, Kind.IBAN):
        return re.sub(r"[^0-9A-Za-z]", "", value).upper()
    return value.strip()


class Masker:
    def __init__(
        self,
        kinds: Iterable[Kind] | None = None,
        *,
        strict: bool = False,
        max_input_bytes: int | None = None,
    ) -> None:
        """``strict`` hides every number that passes its check, even with nothing
        tying it to a person; see :func:`privacy_gateway.detect`.

        ``max_input_bytes`` turns the input-size limit on for this masker, in
        UTF-8 bytes. ``None`` (the default) reads the environment instead:
        the limit is off unless ``VILNA_PRIVACY_INPUT_LIMIT`` is on.
        """
        self.kinds = frozenset(kinds) if kinds is not None else frozenset(Kind)
        self.strict = strict
        self._placeholder_of: dict[tuple[Kind, str], str] = {}
        self._value_of: dict[str, str] = {}
        self._count: dict[Kind, int] = {}
        self._by_number: dict[int, list[tuple[str, str]]] = {}
        self._reserved: set[str] = set()
        self._known_values: set[str] = set()
        self._max_input_bytes = (
            None
            if max_input_bytes is None
            else check_limit_value(max_input_bytes, "max_input_bytes")
        )

    def _input_limit(self) -> int | None:
        if self._max_input_bytes is not None:
            return self._max_input_bytes
        return limit_from_env()

    def __repr__(self) -> str:
        # Never print the values: this object ends up in logs and tracebacks.
        return f"Masker(kinds={len(self.kinds)}, masked={len(self._value_of)})"

    def __len__(self) -> int:
        return len(self._value_of)

    def mask(self, text: str) -> str:
        """Replace every finding in ``text`` with its placeholder."""
        limit = self._input_limit()
        check_text(text, limit)
        token = _ACTIVE.set((limit,))
        try:
            return self._mask(text)
        finally:
            _ACTIVE.reset(token)

    def _mask(self, text: str) -> str:
        known = self._known_values
        # A placeholder already in the text (put there by another masker, such as
        # Gloxi's password hider) is not a value: masking it again gave [[SECRET_1]].
        placed = [m.span() for m in PLACEHOLDER_RE.finditer(text)]
        placed_starts = [start for start, _ in placed]
        found = [
            f
            for f in detect(text, self.kinds, strict=self.strict, known=known)
            if not _overlaps(placed, placed_starts, f.start, f.end)
        ]
        self._reserve(text, found)
        parts: list[str] = []
        pos = 0
        for f in found:
            parts.append(text[pos : f.start])
            parts.append(self._placeholder(f.kind, f.value))
            pos = f.end
        parts.append(text[pos:])
        return "".join(parts)

    def mask_messages(
        self, messages: Iterable[Mapping[str, Any]], *, hint: bool = True
    ) -> list[dict[str, Any]]:
        """Mask the ``content`` of chat messages (OpenAI-style dicts); copies, never edits.

        When the result carries placeholders and ``hint`` is on, the model is
        told to copy them unchanged (:data:`PLACEHOLDER_HINT`): appended to the
        leading system message, or as a new one in front.
        """
        limit = self._input_limit()
        items = list(messages)
        if limit is not None:
            # Measure everything before masking anything, so a refusal leaves
            # this masker as it was and no partly masked list is returned.
            total = 0
            for message in items:
                content = message.get("content")
                if content is None or isinstance(content, str):
                    total += check_text(content, limit, "message content")
                else:
                    # Bytes, lists of parts and other content are not masked
                    # here; passing them on could pass text on unmasked.
                    raise UnmaskableContentError(
                        "message content is not text and cannot be masked; "
                        "nothing was masked or returned"
                    )
            if total > limit:
                raise InputTooLargeError(total, limit, "messages together")
        out = []
        for message in items:
            copy = dict(message)
            if isinstance(copy.get("content"), str):
                copy["content"] = self.mask(copy["content"])
            out.append(copy)
        if hint and self._carries_placeholders(out):
            text = PLACEHOLDER_HINT.format(example=next(iter(self._value_of)))
            first = out[0]
            if first.get("role") == "system" and isinstance(first.get("content"), str):
                out[0] = {**first, "content": f"{first['content'].rstrip()}\n\n{text}"}
            else:
                out.insert(0, {"role": "system", "content": text})
        return out

    def _carries_placeholders(self, messages: list[dict[str, Any]]) -> bool:
        """Does any message hold one of this masker's own placeholders?"""
        return any(
            m.group(0) in self._value_of
            for message in messages
            if isinstance(message.get("content"), str)
            for m in PLACEHOLDER_RE.finditer(message["content"])
        )

    def unmask(self, text: str) -> str:
        """Put real values back, also where the model changed a placeholder a little.

        Only this masker's own placeholders are restored; anything else that
        looks like one is left as it is (see :meth:`unresolved`).
        """

        check_text(text, self._input_limit(), "answer")

        def put_back(m: re.Match) -> str:
            placeholder = self._known(m)
            if placeholder is None:
                return m.group(0)
            before, after = _kept_brackets(m)
            return before + self._value_of[placeholder] + after

        return _substitute(text, put_back)

    def unresolved(self, text: str) -> list[str]:
        """Placeholder-like pieces of an unmasked answer that match none of ours.

        A non-empty list means a real value may be missing from the answer:
        the model changed a placeholder beyond recognition or made one up.
        """
        check_text(text, self._input_limit(), "answer")
        return [
            m.group(0)
            for m in LOOSE_RE.finditer(text)
            if self._known(m) is None
            and (m.group("kind").isupper() or "_" in m.group("sep") + m.group("kind"))
        ]

    def unmask_stream(self, chunks: Iterable[str]) -> Iterator[str]:
        """Unmask a streamed answer whose placeholders may be split across chunks."""
        limit = self._input_limit()
        seen = 0
        held = ""
        for chunk in chunks:
            seen = _count_stream(seen, chunk, limit)
            held += chunk
            cut = _safe_cut(held)
            if cut:
                yield self.unmask(held[:cut])
                held = held[cut:]
        if held:
            yield self.unmask(held)

    def conceal(self, text: str, shown: str = "••••••") -> str:
        """Show this masker's placeholders as ``shown`` instead of the real values.

        For values that must not reappear at all, such as a password the model
        repeats in its answer. Unknown placeholders are left as they are.
        """

        check_text(text, self._input_limit(), "answer")

        def hide(m: re.Match) -> str:
            if not self._known(m):
                return m.group(0)
            before, after = _kept_brackets(m)
            return before + shown + after

        return _substitute(text, hide)

    def conceal_stream(self, chunks: Iterable[str], shown: str = "••••••") -> Iterator[str]:
        """:meth:`conceal` for a streamed answer."""
        limit = self._input_limit()
        seen = 0
        held = ""
        for chunk in chunks:
            seen = _count_stream(seen, chunk, limit)
            held += chunk
            cut = _safe_cut(held)
            if cut:
                yield self.conceal(held[:cut], shown)
                held = held[cut:]
        if held:
            yield self.conceal(held, shown)

    def _known(self, m: re.Match) -> str | None:
        """Which of our placeholders a loose match stands for, if any."""
        bracketed = m.re is LOOSE_RE
        kind = re.sub(r"[ -]", "_", m.group("kind")).upper()
        exact = f"[{kind}_{int(m.group('n'))}]"
        if exact in self._value_of or not bracketed:
            return exact if exact in self._value_of else None
        best, best_distance = None, None
        # Only placeholders with the same number: at most one per kind.
        for name, placeholder in self._by_number.get(int(m.group("n")), ()):
            distance = _distance(kind, name)
            if distance <= max(1, len(name) // 4) and (
                best_distance is None or distance < best_distance
            ):
                best, best_distance = placeholder, distance
        return best

    def _placeholder(self, kind: Kind, value: str) -> str:
        key = (kind, _normalise(kind, value))
        placeholder = self._placeholder_of.get(key)
        if placeholder is None:
            n = self._count.get(kind, 0) + 1
            # A placeholder the person wrote themselves ("[EMAIL_1]" as text) is not
            # given to a value: putting values back would replace their text too.
            while f"[{kind.value}_{n}]" in self._reserved:
                n += 1
            self._count[kind] = n
            placeholder = f"[{kind.value}_{n}]"
            self._placeholder_of[key] = placeholder
            self._known_values.add(key[1])
            self._value_of[placeholder] = value
            self._by_number.setdefault(n, []).append((kind.value, placeholder))
        return placeholder

    def _reserve(self, text: str, found: list) -> None:
        """Remember placeholder-like text the person wrote and the model will see,
        in any of the forms read back (a value that is hidden is not seen)."""
        if not any(c.isdigit() for c in text):
            return
        hidden = sorted((f.start, f.end) for f in found)
        hidden_starts = [start for start, _ in hidden]
        for pattern in (LOOSE_RE, BARE_RE):
            for m in pattern.finditer(text):
                if _overlaps(hidden, hidden_starts, m.start(), m.end()):
                    continue
                kind = re.sub(r"[ -]", "_", m.group("kind")).upper()
                exact = f"[{kind}_{int(m.group('n'))}]"
                if exact not in self._value_of:
                    self._reserved.add(exact)


def _overlaps(spans: list[tuple[int, int]], starts: list[int], start: int, end: int) -> bool:
    """Does ``[start, end)`` overlap one of ``spans`` (sorted, not overlapping each other)?

    Only the last span that starts before ``end`` can reach into the range, so the
    check is logarithmic instead of a scan of every span."""
    i = bisect.bisect_left(starts, end) - 1
    return i >= 0 and spans[i][1] > start


def _substitute(text: str, fn: Callable[[re.Match], str]) -> str:
    """Replace bracketed then bare placeholders in one pass, so that a value put
    back is never read again ("Name: EMAIL_1" inside a restored value stays)."""
    out: list[str] = []
    pos = 0
    for m in LOOSE_RE.finditer(text):
        out.append(BARE_RE.sub(fn, text[pos : m.start()]))
        out.append(fn(m))
        pos = m.end()
    out.append(BARE_RE.sub(fn, text[pos:]))
    return "".join(out)


def _kept_brackets(m: re.Match) -> tuple[str, str]:
    """The brackets around a placeholder that are the person's, not the placeholder's.

    The placeholder takes one bracket on each side, or two of the same kind when
    the model doubled them ("[[EMAIL_1]]"); "([EMAIL_1])" keeps its round brackets
    and "[EMAIL_1]]" its extra one.
    """
    if m.re is not LOOSE_RE:
        return "", ""
    opened, closed = m.group("open"), m.group("close")
    doubled = (
        len(opened) == 2
        and len(closed) == 2
        and opened[0] == opened[1]
        and closed == _PAIRS[opened[0]] * 2
    )
    if doubled:
        return "", ""
    return opened[:-1], closed[1:]


def _distance(a: str, b: str) -> int:
    """Edit distance where swapping two neighbouring letters counts as one edit.

    The strings are short placeholder names, so the plain table is enough.
    """
    d = [[i + j if i * j == 0 else 0 for j in range(len(b) + 1)] for i in range(len(a) + 1)]
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


# An opened placeholder that is not closed yet: "[EMA", "{Person_", "[[EMAIL_1".
_OPEN_RE = re.compile(r"[\[{(]{1,2}\s*(?:[^\W\d_]+(?:[ _-][^\W\d_]*)*)?[ _-]*\d*\s*")
# A bare name that may still become "EMAIL_1": "EMAIL", "EMAIL_", "Email_1".
_BARE_TAIL_RE = re.compile(r"(?:[A-Z][A-Z_]+|[^\W\d_]+_\d*)$")


def _safe_cut(text: str) -> int:
    """How much of ``text`` can be released without splitting a placeholder."""
    window = max(0, len(text) - _MAX_PLACEHOLDER)
    start = max(text.rfind(ch, window) for ch in "[{(")
    if start != -1:
        if start > 0 and text[start - 1] in "[{(":
            start -= 1  # "[[": keep both brackets together
        if _OPEN_RE.fullmatch(text, start):
            return start
        doubled = text[start + 1 : start + 2] in ("[", "{", "(")
        if doubled and text[-1] in "]})" and text[-2:-1] not in ("]", "}", ")"):
            return start  # "[[EMAIL_1]" waits for its second bracket
    tail = _BARE_TAIL_RE.search(text, window)
    if tail and (tail.start() == 0 or not text[tail.start() - 1].isalnum()):
        return tail.start()
    return len(text)
