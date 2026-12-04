# SPDX-License-Identifier: GPL-3.0-or-later
"""Process-wide cache of compact BM25 indexes (D109).

``toolpick`` and ``helpdocs`` used to rebuild the BM25 index on every
selection. On the full pick set that was many times slower than the stem
picker, and once ended in MemoryError. This module builds the index once
per document set, keys it by a hash of the document contents (operation
descriptions and example phrases, or help passages), keeps it in process
memory, and rebuilds it only when those contents change.

Term strings are interned once. Per-document postings use integer term
ids, so a term is not copied into every document that contains it. The
cache has a memory budget: it evicts least-recently-used entries, and it
will not store an index that alone exceeds the budget. A document set
that is larger than the cache is still indexed for that call, compactly;
it is just not kept.

Python standard library only. Nothing is written to disk.
"""

from __future__ import annotations

import hashlib
import math
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, TypeVar

# Default process budget for cached indexes. One reasonable set (the
# packaged help index, or the built-in program list) is well under this.
DEFAULT_BUDGET_BYTES = 32 * 1024 * 1024

# A single document set larger than this is built for the call but not kept.
# The packaged help index is a few hundred passages; the program list is
# under two hundred operations.
MAX_CACHED_DOCUMENTS = 20_000
MAX_CACHED_TERMS = 500_000
MAX_CACHED_POSTINGS = 2_000_000

# Callers prefix their keys so a CompactIndex, a tool-pick index and a help
# index that share the same document hash cannot overwrite one another.
TOOLPICK_KEY = "toolpick:"
HELPDOCS_KEY = "helpdocs:"
COMPACT_KEY = "compact:"

# Allowance used when estimating the size of a string in the vocabulary.
_TERM_OVERHEAD = 64
# Allowance used when estimating one (term_id, frequency) posting.
_POSTING_BYTES = 24

T = TypeVar("T")


class CacheError(Exception):
    """The cache could not store or build an index. Never a MemoryError."""


# ---------------------------------------------------------------------------
# Content hash
# ---------------------------------------------------------------------------


def fingerprint(*parts: object) -> str:
    """Stable SHA-256 hex digest of a document set. Order is significant."""
    hasher = hashlib.sha256()
    _feed(hasher, parts)
    return hasher.hexdigest()


def _feed(hasher: Any, value: object) -> None:
    if value is None:
        hasher.update(b"N")
        return
    if isinstance(value, bool):
        hasher.update(b"T" if value else b"F")
        return
    if isinstance(value, int):
        hasher.update(b"I")
        hasher.update(int(value).to_bytes(16, "little", signed=True))
        return
    if isinstance(value, float):
        hasher.update(b"D")
        hasher.update(value.hex().encode("ascii"))
        return
    if isinstance(value, bytes):
        hasher.update(b"B")
        hasher.update(len(value).to_bytes(8, "little"))
        hasher.update(value)
        return
    if isinstance(value, str):
        raw = value.encode("utf-8")
        hasher.update(b"S")
        hasher.update(len(raw).to_bytes(8, "little"))
        hasher.update(raw)
        return
    if isinstance(value, Mapping):
        hasher.update(b"M")
        hasher.update(len(value).to_bytes(8, "little"))
        for key, item in value.items():
            _feed(hasher, key)
            _feed(hasher, item)
        return
    if isinstance(value, (list, tuple)):
        hasher.update(b"L" if isinstance(value, list) else b"U")
        hasher.update(len(value).to_bytes(8, "little"))
        for item in value:
            _feed(hasher, item)
        return
    if isinstance(value, (set, frozenset)):
        hasher.update(b"E")
        items = sorted(_canonical(item) for item in value)
        hasher.update(len(items).to_bytes(8, "little"))
        for item in items:
            _feed(hasher, item)
        return
    raw = repr(value).encode("utf-8")
    hasher.update(b"X")
    hasher.update(len(raw).to_bytes(8, "little"))
    hasher.update(raw)


def _canonical(value: object) -> str:
    if isinstance(value, bytes):
        return "b:" + value.hex()
    return "s:" + str(value)


def programs_fingerprint(
    ops: Mapping[str, Any],
    examples: Mapping[tuple[str, str], Sequence[str]] | None = None,
) -> str:
    """Hash of operation names, descriptions, stems and example phrases.

    The iteration order of ``ops`` is part of the key: it is the order the
    picker uses when scores are tied. Changing a description, a stem, or an
    example phrase produces a different key, so the index is rebuilt.
    """
    rows: list[tuple[Any, ...]] = []
    for name, op in ops.items():
        rows.append(
            (
                name,
                getattr(op, "function", ""),
                getattr(op, "tool", ""),
                getattr(op, "name", ""),
                getattr(op, "description", ""),
                getattr(op, "about", ""),
                tuple(getattr(op, "stems", ()) or ()),
                tuple(getattr(op, "program_stems", ()) or ()),
            )
        )
    phrases: list[tuple[Any, ...]] = []
    if examples:
        for key, lines in examples.items():
            tool, operation = key[0], key[1]
            phrases.append((tool, operation, tuple(lines)))
    return fingerprint(tuple(rows), tuple(phrases))


def chunks_fingerprint(chunks: Sequence[Any]) -> str:
    """Hash of help passages (path, heading, language, text), in order."""
    rows = tuple(
        (
            getattr(chunk, "path", ""),
            getattr(chunk, "heading", ""),
            getattr(chunk, "lang", ""),
            getattr(chunk, "text", ""),
        )
        for chunk in chunks
    )
    return fingerprint(rows)


def toolpick_key(
    ops: Mapping[str, Any],
    examples: Mapping[tuple[str, str], Sequence[str]] | None = None,
) -> str:
    """Cache key for the program-function index of ``toolpick``."""
    return TOOLPICK_KEY + programs_fingerprint(ops, examples)


def helpdocs_key(chunks: Sequence[Any]) -> str:
    """Cache key for a helpdocs language pool."""
    return HELPDOCS_KEY + chunks_fingerprint(chunks)


# ---------------------------------------------------------------------------
# Compact index
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CompactIndex:
    """BM25 statistics with interned terms and integer postings.

    ``terms`` holds each distinct term string once. ``tf[doc_id]`` maps
    term ids to frequencies; the term string is not stored per document.
    """

    terms: tuple[str, ...]
    ids: Mapping[str, int]
    n: int
    avgdl: float
    df: tuple[int, ...]
    length: tuple[float, ...]
    tf: tuple[Mapping[int, float], ...]
    nbytes: int

    def id_of(self, term: str) -> int | None:
        """The interned id of ``term``, or None when the term is unknown."""
        tid = self.ids.get(term)
        return tid if isinstance(tid, int) else None

    def frequency(self, doc_id: int, term: str) -> float:
        """Term frequency of ``term`` in ``doc_id``, or 0.0."""
        if doc_id < 0 or doc_id >= len(self.tf):
            return 0.0
        tid = self.ids.get(term)
        if tid is None:
            return 0.0
        return float(self.tf[doc_id].get(tid, 0.0))

    def contains(self, doc_id: int, term: str) -> bool:
        """True when ``term`` has a positive frequency in ``doc_id``."""
        if doc_id < 0 or doc_id >= len(self.tf):
            return False
        tid = self.ids.get(term)
        return tid is not None and tid in self.tf[doc_id]

    def scores_for(
        self,
        query_terms: Sequence[str],
        *,
        k1: float,
        b: float,
    ) -> list[float]:
        """BM25 score of every document, same formula as toolpick and helpdocs."""
        n_docs = len(self.tf)
        out = [0.0] * n_docs
        if not query_terms or n_docs == 0:
            return out
        n = self.n
        avgdl = self.avgdl or 1.0
        seen: set[str] = set()
        for term in query_terms:
            if term in seen:
                continue
            seen.add(term)
            tid = self.ids.get(term)
            if tid is None:
                continue
            df = self.df[tid] if tid < len(self.df) else 0
            if df <= 0:
                continue
            idf = math.log(1.0 + (n - df + 0.5) / (df + 0.5))
            if idf <= 0:
                continue
            for doc_id, bag in enumerate(self.tf):
                freq = bag.get(tid, 0.0)
                if freq <= 0:
                    continue
                denom = freq + k1 * (1.0 - b + b * (self.length[doc_id] / avgdl))
                out[doc_id] += idf * (freq * (k1 + 1.0)) / denom
        return out


def build_compact(
    bags: Sequence[Mapping[str, float]],
    *,
    int_lengths: bool = False,
) -> CompactIndex:
    """Intern the terms of ``bags`` and compute df, length and avgdl.

    Each bag is a term → frequency map for one document, in document order.
    When ``int_lengths`` is true, a document's length is ``max(sum(tf), 1)``
    as an integer (helpdocs). Otherwise it is ``sum(tf) or 1.0`` (toolpick).
    """
    terms: list[str] = []
    ids: dict[str, int] = {}
    postings: list[dict[int, float]] = []
    lengths: list[float] = []
    df_counts: list[int] = []

    def intern(term: str) -> int:
        existing = ids.get(term)
        if existing is not None:
            return existing
        index = len(terms)
        # Store one canonical string; later bags reuse this object as the key.
        ids[term] = index
        terms.append(term)
        df_counts.append(0)
        return index

    for bag in bags:
        compact_bag: dict[int, float] = {}
        total = 0.0
        for term, raw in bag.items():
            freq = float(raw)
            if freq <= 0 or not term:
                continue
            tid = intern(term)
            compact_bag[tid] = compact_bag.get(tid, 0.0) + freq
            total += freq
        for tid in compact_bag:
            df_counts[tid] += 1
        if int_lengths:
            lengths.append(float(max(int(total), 1)))
        else:
            lengths.append(total if total > 0 else 1.0)
        postings.append(compact_bag)

    n = max(len(postings), 1)
    avgdl = (sum(lengths) / n) if postings else 1.0
    frozen_tf = tuple(MappingProxyType(bag) for bag in postings)
    frozen_ids = MappingProxyType(ids)
    nbytes = _estimate_compact(terms, frozen_tf, n)
    return CompactIndex(
        terms=tuple(terms),
        ids=frozen_ids,
        n=n,
        avgdl=avgdl or 1.0,
        df=tuple(df_counts),
        length=tuple(lengths),
        tf=frozen_tf,
        nbytes=nbytes,
    )


def _estimate_compact(
    terms: Sequence[str],
    postings: Sequence[Mapping[int, float]],
    n_docs: int,
) -> int:
    term_bytes = sum(len(term.encode("utf-8")) + _TERM_OVERHEAD for term in terms)
    posting_bytes = sum(len(bag) for bag in postings) * _POSTING_BYTES
    # df + length arrays, object overhead.
    return int(term_bytes + posting_bytes + n_docs * 16 + len(terms) * 8 + 1024)


def estimate_bytes(obj: object) -> int:
    """A conservative size used by the cache budget, in bytes."""
    if isinstance(obj, CompactIndex):
        return max(int(obj.nbytes), 1)
    known = getattr(obj, "nbytes", None)
    if isinstance(known, int) and known > 0:
        return known
    compact = getattr(obj, "compact", None)
    if isinstance(compact, CompactIndex):
        extra = 0
        names = getattr(obj, "names", None)
        if isinstance(names, (list, tuple)):
            extra += sum(len(str(name).encode("utf-8")) + _TERM_OVERHEAD for name in names)
        return compact.nbytes + extra + 1024
    return _walk_size(obj)


def _walk_size(obj: object, *, budget: int = DEFAULT_BUDGET_BYTES * 2) -> int:
    seen: set[int] = set()
    total = 0
    stack: list[object] = [obj]
    while stack and total < budget:
        item = stack.pop()
        ident = id(item)
        if ident in seen:
            continue
        seen.add(ident)
        total += sys.getsizeof(item)
        if isinstance(item, Mapping):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, (list, tuple, set, frozenset)):
            stack.extend(item)
        elif isinstance(item, str):
            continue
        else:
            payload = getattr(item, "__dict__", None)
            if isinstance(payload, dict):
                stack.append(payload)
    return max(int(total), 1)


# ---------------------------------------------------------------------------
# Process cache
# ---------------------------------------------------------------------------


@dataclass
class CacheStats:
    """Counters for one cache (hits, builds, evictions, stored bytes)."""

    hits: int = 0
    builds: int = 0
    evictions: int = 0
    skips: int = 0
    entries: int = 0
    bytes: int = 0


@dataclass
class _Entry:
    key: str
    value: Any
    nbytes: int
    used: int


class Cache:
    """In-process LRU cache of indexes, bounded by a memory budget."""

    def __init__(
        self,
        budget_bytes: int = DEFAULT_BUDGET_BYTES,
        *,
        max_documents: int = MAX_CACHED_DOCUMENTS,
        max_terms: int = MAX_CACHED_TERMS,
        max_postings: int = MAX_CACHED_POSTINGS,
    ) -> None:
        self._budget = max(0, int(budget_bytes))
        self._max_documents = max(0, int(max_documents))
        self._max_terms = max(0, int(max_terms))
        self._max_postings = max(0, int(max_postings))
        self._lock = threading.RLock()
        self._entries: dict[str, _Entry] = {}
        self._enabled = True
        self._clock = 0
        self._hits = 0
        self._builds = 0
        self._evictions = 0
        self._skips = 0

    @property
    def budget_bytes(self) -> int:
        return self._budget

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = bool(enabled)

    def set_budget(self, budget_bytes: int) -> None:
        with self._lock:
            self._budget = max(0, int(budget_bytes))
            self._evict_until(0)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(
                hits=self._hits,
                builds=self._builds,
                evictions=self._evictions,
                skips=self._skips,
                entries=len(self._entries),
                bytes=sum(entry.nbytes for entry in self._entries.values()),
            )

    def memory_bytes(self) -> int:
        with self._lock:
            return sum(entry.nbytes for entry in self._entries.values())

    def __contains__(self, key: object) -> bool:
        with self._lock:
            return isinstance(key, str) and key in self._entries

    def get_or_build(
        self,
        key: str,
        builder: Callable[[], T],
        *,
        n_docs: int | None = None,
        n_terms: int | None = None,
        n_postings: int | None = None,
        size: int | None = None,
    ) -> T:
        """Return the cached value for ``key``, or build it and maybe store it.

        The builder always runs when the key is missing (or the cache is
        disabled). The result is kept only when it fits the budget after LRU
        eviction, and only when the document set is within the size caps.
        A value that does not fit is still returned, so a reasonable set
        never fails with MemoryError just because the cache is full.
        """
        if not isinstance(key, str) or not key:
            raise CacheError("cache key must be a non-empty string")
        with self._lock:
            if self._enabled:
                entry = self._entries.get(key)
                if entry is not None:
                    self._hits += 1
                    self._clock += 1
                    entry.used = self._clock
                    return entry.value
            self._builds += 1
            value = builder()
            if not self._enabled:
                self._skips += 1
                return value
            nbytes = int(size) if size is not None else estimate_bytes(value)
            docs = self._count_docs(value) if n_docs is None else int(n_docs)
            terms = self._count_terms(value) if n_terms is None else int(n_terms)
            posts = self._count_postings(value) if n_postings is None else int(n_postings)
            if not self._fits_caps(docs, terms, posts, nbytes):
                self._skips += 1
                return value
            self._evict_until(nbytes)
            if nbytes > self._budget or nbytes > self._free():
                self._skips += 1
                return value
            self._clock += 1
            self._entries[key] = _Entry(key=key, value=value, nbytes=nbytes, used=self._clock)
            return value

    def _fits_caps(self, docs: int, terms: int, posts: int, nbytes: int) -> bool:
        if docs < 0 or terms < 0 or posts < 0 or nbytes < 0:
            return False
        if self._budget <= 0:
            return False
        if docs > self._max_documents:
            return False
        if terms > self._max_terms:
            return False
        if posts > self._max_postings:
            return False
        return nbytes <= self._budget

    def _free(self) -> int:
        used = sum(entry.nbytes for entry in self._entries.values())
        return max(self._budget - used, 0)

    def _evict_until(self, needed: int) -> None:
        # Evict the least recently used entries until ``needed`` bytes fit,
        # or the cache is empty. A single entry larger than the budget is
        # never stored (see get_or_build).
        while self._entries and self._free() < needed:
            oldest = min(self._entries.values(), key=lambda entry: entry.used)
            del self._entries[oldest.key]
            self._evictions += 1

    @staticmethod
    def _count_docs(value: object) -> int:
        if isinstance(value, CompactIndex):
            return len(value.tf)
        compact = getattr(value, "compact", None)
        if isinstance(compact, CompactIndex):
            return len(compact.tf)
        names = getattr(value, "names", None)
        if isinstance(names, (list, tuple)):
            return len(names)
        chunks = getattr(value, "chunks", None)
        if isinstance(chunks, (list, tuple)):
            return len(chunks)
        return 0

    @staticmethod
    def _count_terms(value: object) -> int:
        if isinstance(value, CompactIndex):
            return len(value.terms)
        compact = getattr(value, "compact", None)
        if isinstance(compact, CompactIndex):
            return len(compact.terms)
        return 0

    @staticmethod
    def _count_postings(value: object) -> int:
        if isinstance(value, CompactIndex):
            return sum(len(bag) for bag in value.tf)
        compact = getattr(value, "compact", None)
        if isinstance(compact, CompactIndex):
            return sum(len(bag) for bag in compact.tf)
        return 0


# The process-wide cache that toolpick and helpdocs share.
_CACHE = Cache()


def get_or_build(
    key: str,
    builder: Callable[[], T],
    *,
    n_docs: int | None = None,
    n_terms: int | None = None,
    n_postings: int | None = None,
    size: int | None = None,
) -> T:
    """Look up or build an index in the process-wide cache."""
    return _CACHE.get_or_build(
        key,
        builder,
        n_docs=n_docs,
        n_terms=n_terms,
        n_postings=n_postings,
        size=size,
    )


def clear() -> None:
    """Drop every cached index. Tests call this between cases."""
    _CACHE.clear()


def is_enabled() -> bool:
    return _CACHE.enabled


def set_enabled(enabled: bool) -> None:
    """Turn the process-wide cache on or off (tests, measurements)."""
    _CACHE.set_enabled(enabled)


def set_budget(budget_bytes: int) -> None:
    """Change the process-wide budget and evict whatever no longer fits."""
    _CACHE.set_budget(budget_bytes)


def budget() -> int:
    return _CACHE.budget_bytes


def stats() -> CacheStats:
    return _CACHE.stats()


def memory_bytes() -> int:
    return _CACHE.memory_bytes()


def reset() -> None:
    """Restore the process-wide cache to an empty default state (tests)."""
    with _CACHE._lock:
        _CACHE._enabled = True
        _CACHE._budget = DEFAULT_BUDGET_BYTES
        _CACHE._max_documents = MAX_CACHED_DOCUMENTS
        _CACHE._max_terms = MAX_CACHED_TERMS
        _CACHE._max_postings = MAX_CACHED_POSTINGS
        _CACHE._entries.clear()
        _CACHE._clock = 0
        _CACHE._hits = 0
        _CACHE._builds = 0
        _CACHE._evictions = 0
        _CACHE._skips = 0


__all__ = [
    "DEFAULT_BUDGET_BYTES",
    "MAX_CACHED_DOCUMENTS",
    "MAX_CACHED_POSTINGS",
    "MAX_CACHED_TERMS",
    "Cache",
    "CacheError",
    "CacheStats",
    "CompactIndex",
    "budget",
    "build_compact",
    "chunks_fingerprint",
    "clear",
    "COMPACT_KEY",
    "HELPDOCS_KEY",
    "TOOLPICK_KEY",
    "helpdocs_key",
    "toolpick_key",
    "estimate_bytes",
    "fingerprint",
    "get_or_build",
    "is_enabled",
    "memory_bytes",
    "programs_fingerprint",
    "reset",
    "set_budget",
    "set_enabled",
    "stats",
]
