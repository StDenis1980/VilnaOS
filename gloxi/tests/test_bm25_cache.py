# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for gloxi.bm25_cache: one compact BM25 index per document set (D109).

The cache is a new module. These tests compare it with the existing
toolpick and helpdocs builders (the path without a cache) and do not
need the hook in those files, though they still pass after it is applied.
Names and places in the cases are invented.
"""

from __future__ import annotations

import inspect
import math
import threading
import tracemalloc
from collections import Counter
from types import SimpleNamespace

import pytest
from helpers import needs_checkout

from gloxi import bm25_cache
from gloxi.bm25_cache import (
    DEFAULT_BUDGET_BYTES,
    Cache,
    CacheError,
    CompactIndex,
    build_compact,
    chunks_fingerprint,
    clear,
    estimate_bytes,
    fingerprint,
    get_or_build,
    is_enabled,
    memory_bytes,
    programs_fingerprint,
    reset,
    set_budget,
    set_enabled,
    stats,
)
from gloxi.helpdocs import (
    BM25_B as HELP_B,
)
from gloxi.helpdocs import (
    BM25_K1 as HELP_K1,
)
from gloxi.helpdocs import (
    Bm25,
    Chunk,
    default_chunks,
    search,
    stems,
)
from gloxi.toolpick import (
    BM25_B,
    BM25_K1,
    apply,
    build_index,
    load_examples,
    scores,
)
from gloxi.toolpick import (
    _bm25 as toolpick_bm25,
)
from gloxi.toolpick import (
    _query_terms as toolpick_query_terms,
)

# A little slack for allocator noise in the 10 000-query check.
MEMORY_SLACK_BYTES = 2 * 1024 * 1024


@pytest.fixture(autouse=True)
def _clean_cache():
    reset()
    yield
    reset()


# ---------------------------------------------------------------------------
# Compact storage and scores
# ---------------------------------------------------------------------------


def test_compact_index_interns_terms_and_uses_integer_postings():
    first = "shared"
    bags = [
        {first: 2.0, "only-a": 1.0},
        {first: 1.0, "only-b": 3.0},
        {"only-c": 1.0},
    ]
    index = build_compact(bags)
    assert isinstance(index, CompactIndex)
    assert index.n == 3
    assert len(index.terms) == 4
    assert len(set(index.terms)) == 4
    assert "shared" in index.ids
    # Every posting key is an int; the term string is not stored per document.
    for bag in index.tf:
        assert bag
        assert all(isinstance(key, int) for key in bag)
    # The interned string is the same object the lookup uses.
    tid = index.id_of("shared")
    assert tid is not None
    assert index.terms[tid] == "shared"
    assert index.ids["shared"] == tid
    assert index.frequency(0, "shared") == 2.0
    assert index.frequency(1, "shared") == 1.0
    assert index.frequency(0, "only-b") == 0.0
    assert index.contains(0, "only-a")
    assert not index.contains(0, "only-b")
    assert index.df[tid] == 2
    assert index.nbytes > 0


def test_compact_index_does_not_copy_term_strings_per_document():
    term = "volume"
    index = build_compact([{term: 1.0} for _ in range(50)])
    assert index.terms.count(term) == 1
    interned = index.terms[0]
    assert interned == term
    for bag in index.tf:
        assert list(bag) == [0]
    # A fresh string with the same text still finds the interned id.
    assert index.id_of("volume") == 0
    # There is one vocabulary entry, not fifty copies in the postings.
    assert sum(len(bag) for bag in index.tf) == 50


def test_build_compact_skips_empty_and_nonpositive_terms():
    index = build_compact([{"keep": 2.0, "": 5.0, "drop": 0.0, "neg": -1.0}, {}])
    assert "keep" in index.ids
    assert "" not in index.ids
    assert "drop" not in index.ids
    assert "neg" not in index.ids
    assert index.length[0] == 2.0
    assert index.length[1] == 1.0
    assert index.n == 2


def test_build_compact_int_lengths_match_helpdocs():
    bags = [Counter(["aa", "aa", "bb"]), Counter()]
    index = build_compact(bags, int_lengths=True)
    assert index.length[0] == 3.0
    assert index.length[1] == 1.0
    # Fractional weights: integer lengths floor the sum, float lengths keep it.
    fractional = [{"aa": 1.7, "bb": 0.4}]
    as_int = build_compact(fractional, int_lengths=True)
    as_float = build_compact(fractional, int_lengths=False)
    assert as_int.length[0] == 2.0
    assert as_float.length[0] == 2.1


def test_build_compact_merges_duplicate_keys_in_one_bag():
    # A Mapping should not have duplicate keys; a custom bag might report them
    # through items() if it is not a dict. A dict already merges. Check the
    # intern path still produces one posting.
    index = build_compact([{"x": 1.0, "x": 4.0}])  # noqa: F601
    assert index.frequency(0, "x") == 4.0
    assert len(index.terms) == 1


def test_compact_scores_match_the_shared_formula():
    bags = [{"cat": 3.0, "dog": 1.0}, {"cat": 1.0, "bird": 2.0}, {"fish": 4.0}]
    index = build_compact(bags)
    k1, b = 1.5, 0.45
    got = index.scores_for(["cat", "bird", "cat"], k1=k1, b=b)
    expect = _reference_scores(bags, ["cat", "bird", "cat"], k1=k1, b=b)
    assert got == expect
    assert got[0] > 0 and got[1] > 0
    assert got[2] == 0.0
    # Unknown terms and an empty query do not move the scores.
    assert index.scores_for([], k1=k1, b=b) == [0.0, 0.0, 0.0]
    assert index.scores_for(["missing"], k1=k1, b=b) == [0.0, 0.0, 0.0]


def test_compact_scores_match_toolpick_on_handmade_operations(tmp_path):
    from gloxi.tools import ProgramOperation

    def op(function: str, description: str, stems: tuple[str, ...] = ()) -> ProgramOperation:
        return ProgramOperation(
            function=function,
            tool="org.vilna.mcp.demo",
            name=function.split("_", 1)[-1],
            label="Demo",
            description=description,
            parameters={"type": "object", "properties": {}},
            resource_args=(),
            external=False,
            about="A demo program used only in tests.",
            stems=stems,
            program_stems=("demo",),
        )

    ops = {
        "demo_volume": op("demo_volume", "Set the volume of the speakers", ("volume", "vol")),
        "demo_quiet": op("demo_quiet", "Make the sound quieter", ("quiet", "quieter")),
        "demo_bright": op("demo_bright", "Set the brightness of the screen", ("bright",)),
        "demo_dark": op("demo_dark", "Use a dark theme", ("dark", "theme")),
        "demo_mail": op("demo_mail", "Search mail messages", ("mail", "inbox")),
        "demo_cal": op("demo_cal", "List calendar events", ("calendar", "event")),
        "demo_files": op("demo_files", "List files in a folder", ("files", "folder")),
        "demo_vpn": op("demo_vpn", "Show the status of the VPN", ("vpn",)),
        "demo_apps": op("demo_apps", "Install an application", ("install", "app")),
    }
    examples = {
        ("org.vilna.mcp.demo", "volume"): ("set the volume to 30 percent", "зроби гучніше"),
        ("org.vilna.mcp.demo", "quiet"): ("make it quieter", "тихіше"),
    }
    packed = build_index(ops, examples=examples, **_cache_kw(False))
    bags = [dict(packed.tf[name].items()) for name in packed.names]
    compact = build_compact(bags)
    queries = [
        "set the volume to 30 percent",
        "make it quieter please",
        "dark theme",
        "search my mail",
        "hello",
        "Дякую",
    ]
    for query in queries:
        terms = toolpick_query_terms(packed, query)
        old = toolpick_bm25(packed, query)
        new = compact.scores_for(terms, k1=BM25_K1, b=BM25_B)
        assert list(old.values()) == new, query


def test_compact_scores_match_helpdocs_on_handmade_chunks():
    chunks = [
        Chunk("docs/en.md", "Files", "en", "Copy a file into another folder without a network."),
        Chunk("docs/en.md", "Mail", "en", "Search mail messages in the local inbox."),
        Chunk("docs/uk.md", "Файли", "uk", "Скопіювати файл у іншу теку без мережі."),
        Chunk("docs/en.md", "Empty", "en", ""),
    ]
    reference = _help_from_chunks(chunks)
    bags = [Counter(stems(f"{chunk.heading}\n{chunk.text}")) for chunk in chunks]
    compact = build_compact(bags, int_lengths=True)
    for query in ("copy a file", "search mail", "тека", "xyzxyz"):
        query_stems = stems(query)
        got = compact.scores_for(query_stems, k1=HELP_K1, b=HELP_B)
        expect = [reference.score(query_stems, i) for i in range(len(chunks))]
        assert got == expect, query


# ---------------------------------------------------------------------------
# Fingerprints
# ---------------------------------------------------------------------------


def test_fingerprint_is_stable_and_order_sensitive():
    first = fingerprint("a", "b", 3)
    assert first == fingerprint("a", "b", 3)
    assert first != fingerprint("b", "a", 3)
    assert first != fingerprint("a", "b", 4)
    assert fingerprint(None) != fingerprint("")
    assert fingerprint(b"ab") != fingerprint("ab")
    assert len(first) == 64
    int(first, 16)  # a hex digest, not Python's salted hash()


def test_programs_fingerprint_changes_with_descriptions_stems_examples_and_order():
    from gloxi.tools import ProgramOperation

    def make(name: str, description: str, stems: tuple[str, ...] = ()) -> ProgramOperation:
        return ProgramOperation(
            function=name,
            tool="org.vilna.mcp.demo",
            name=name,
            label="Demo",
            description=description,
            parameters={"type": "object", "properties": {}},
            resource_args=(),
            external=False,
            about="about",
            stems=stems,
            program_stems=("demo",),
        )

    ops = {"a": make("a", "one", ("vol",)), "b": make("b", "two")}
    examples = {("org.vilna.mcp.demo", "a"): ("set the volume",)}
    base = programs_fingerprint(ops, examples)
    # Same content, new mapping: same order → same key.
    assert programs_fingerprint(dict(ops), examples) == base
    # Description, stems, examples, or order all change the key.
    other = dict(ops)
    other["a"] = make("a", "changed", ("vol",))
    assert programs_fingerprint(other, examples) != base
    stemmed = dict(ops)
    stemmed["a"] = make("a", "one", ("quiet",))
    assert programs_fingerprint(stemmed, examples) != base
    more = {("org.vilna.mcp.demo", "a"): ("set the volume", "quieter")}
    assert programs_fingerprint(ops, more) != base
    swapped = {"b": ops["b"], "a": ops["a"]}
    assert programs_fingerprint(swapped, examples) != base


def test_chunks_fingerprint_changes_when_a_passage_changes():
    a = Chunk("docs/en.md", "Files", "en", "Copy a file.")
    b = Chunk("docs/en.md", "Mail", "en", "Search mail.")
    base = chunks_fingerprint([a, b])
    assert chunks_fingerprint([a, b]) == base
    assert chunks_fingerprint([b, a]) != base
    assert chunks_fingerprint([Chunk("docs/en.md", "Files", "en", "Moved."), b]) != base
    assert chunks_fingerprint([a]) != base


# ---------------------------------------------------------------------------
# Cache: one build, rebuild on change, memory cap
# ---------------------------------------------------------------------------


def test_get_or_build_builds_once_for_the_same_key():
    builds: list[int] = []

    def builder() -> CompactIndex:
        builds.append(1)
        return build_compact([{"hello": 1.0}])

    key = fingerprint("hello-docs")
    first = get_or_build(key, builder)
    second = get_or_build(key, builder)
    assert first is second
    assert len(builds) == 1
    report = stats()
    assert report.builds == 1
    assert report.hits == 1
    assert report.entries == 1
    assert key in bm25_cache._CACHE


def test_namespaced_keys_keep_different_objects_apart():
    bags = [{"hello": 1.0}]
    chunks = [SimpleNamespace(path="p", heading="h", lang="en", text="hello")]
    compact = get_or_build("compact:" + chunks_fingerprint(chunks), lambda: build_compact(bags))
    other = get_or_build("helpdocs:" + chunks_fingerprint(chunks), lambda: {"kind": "help"})
    assert compact is not other
    assert isinstance(compact, CompactIndex)
    assert other == {"kind": "help"}
    assert stats().entries == 2
    from gloxi.bm25_cache import helpdocs_key, toolpick_key

    dummy = {
        "demo": SimpleNamespace(
            function="demo",
            tool="org.vilna.mcp.demo",
            name="demo",
            description="d",
            about="",
            stems=(),
            program_stems=(),
        )
    }
    assert toolpick_key(dummy, {}).startswith("toolpick:")
    assert toolpick_key(dummy, {}) != programs_fingerprint(dummy, {})
    assert helpdocs_key(chunks).startswith("helpdocs:")
    assert helpdocs_key(chunks) != chunks_fingerprint(chunks)


def test_index_is_rebuilt_when_the_program_list_changes():
    from gloxi.tools import ProgramOperation

    def make(name: str, description: str) -> ProgramOperation:
        return ProgramOperation(
            function=name,
            tool="org.vilna.mcp.demo",
            name=name,
            label="Demo",
            description=description,
            parameters={"type": "object", "properties": {}},
            resource_args=(),
            external=False,
        )

    ops = {"a": make("a", "volume"), "b": make("b", "mail")}
    builds: list[str] = []

    def cached(ops_now, examples_now):
        key = programs_fingerprint(ops_now, examples_now)

        def builder():
            builds.append(key)
            return build_index(ops_now, examples=examples_now, **_cache_kw(False))

        return get_or_build(key, builder)

    first = cached(ops, {})
    again = cached(ops, {})
    assert first is again
    changed = {"a": make("a", "volume"), "b": make("b", "mail"), "c": make("c", "vpn")}
    third = cached(changed, {})
    assert third is not first
    # An example phrase is also part of the document set.
    fourth = cached(ops, {("org.vilna.mcp.demo", "a"): ("turn it up",)})
    assert fourth is not first
    assert len(builds) == 3


def test_ten_thousand_queries_do_not_grow_memory():
    bags = [{f"term-{i}": 1.0, "shared": 2.0} for i in range(80)]
    index = get_or_build(fingerprint("grow-check"), lambda: build_compact(bags))
    queries = [[f"term-{i % 80}", "shared", "missing"] for i in range(64)]
    # Warm the allocator and the query path.
    for query in queries:
        index.scores_for(query, k1=1.5, b=0.45)
    tracemalloc.start()
    try:
        baseline = tracemalloc.get_traced_memory()[0]
        peak_before = tracemalloc.get_traced_memory()[1]
        for i in range(10_000):
            index.scores_for(queries[i % len(queries)], k1=1.5, b=0.45)
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    # The cache still holds a single entry; scoring must not accumulate.
    assert stats().entries == 1
    assert current - baseline < MEMORY_SLACK_BYTES
    assert peak - peak_before < MEMORY_SLACK_BYTES
    assert memory_bytes() == estimate_bytes(index)


def test_cache_evicts_lru_when_the_budget_is_tight():
    built: list[str] = []

    def make(tag: str, weight: float = 1.0) -> CompactIndex:
        built.append(tag)
        # Enough unique terms that each index is a few kilobytes.
        bags = [{f"{tag}-{i}": weight, "pad": 1.0} for i in range(80)]
        return build_compact(bags)

    probe = make("probe")
    # Room for two of these indexes, not three.
    cache = Cache(budget_bytes=probe.nbytes * 2 + probe.nbytes // 4)
    a = cache.get_or_build("a", lambda: make("a"))
    b = cache.get_or_build("b", lambda: make("b"))
    assert "a" in cache and "b" in cache
    # Touch a so b is the older of the two after the next insert.
    cache.get_or_build("a", lambda: make("a-again"))
    c = cache.get_or_build("c", lambda: make("c"))
    # With a tight budget at least one earlier entry was evicted; a was
    # used more recently than b, so b should go first.
    report = cache.stats()
    assert report.evictions >= 1
    assert "c" in cache
    assert "a" in cache or "b" not in cache
    # Values already in hand still work after eviction.
    assert a.scores_for(["pad"], k1=1.2, b=0.5)[0] > 0
    assert b.n == c.n
    assert "a-again" not in built


def test_an_index_larger_than_the_budget_is_returned_but_not_stored():
    cache = Cache(budget_bytes=512)
    index = cache.get_or_build("huge", lambda: build_compact([{f"t{i}": 1.0} for i in range(40)]))
    assert isinstance(index, CompactIndex)
    assert index.n == 40
    assert "huge" not in cache
    assert cache.stats().skips == 1
    assert cache.stats().entries == 0
    # A second call builds again, because nothing was kept.
    again = cache.get_or_build("huge", lambda: build_compact([{f"t{i}": 1.0} for i in range(40)]))
    assert again is not index
    assert cache.stats().builds == 2


def test_a_document_set_over_the_cap_is_not_cached():
    cache = Cache(budget_bytes=DEFAULT_BUDGET_BYTES, max_documents=3)
    index = cache.get_or_build(
        "wide",
        lambda: build_compact([{"x": 1.0} for _ in range(5)]),
        n_docs=5,
    )
    assert index.n == 5
    assert "wide" not in cache
    assert cache.stats().skips == 1


def test_disabled_cache_always_rebuilds_and_stores_nothing():
    set_enabled(False)
    assert is_enabled() is False
    first = get_or_build("k", lambda: build_compact([{"a": 1.0}]))
    second = get_or_build("k", lambda: build_compact([{"a": 1.0}]))
    assert first is not second
    assert stats().entries == 0
    assert stats().builds == 2
    set_enabled(True)
    third = get_or_build("k", lambda: build_compact([{"a": 1.0}]))
    fourth = get_or_build("k", lambda: build_compact([{"a": 1.0}]))
    assert third is fourth
    assert stats().entries == 1


def test_clear_and_reset_drop_entries_and_restore_the_budget():
    set_budget(2048)
    get_or_build("k", lambda: build_compact([{"a": 1.0}]))
    assert stats().entries == 1
    clear()
    assert stats().entries == 0
    # clear keeps the budget; reset restores the default.
    assert bm25_cache.budget() == 2048
    set_enabled(False)
    reset()
    assert is_enabled() is True
    assert bm25_cache.budget() == DEFAULT_BUDGET_BYTES
    assert stats().builds == 0


def test_empty_key_is_rejected():
    with pytest.raises(CacheError, match="key"):
        get_or_build("", lambda: build_compact([{"a": 1.0}]))


def test_builder_error_is_not_cached():
    def boom() -> CompactIndex:
        raise RuntimeError("invented failure")

    with pytest.raises(RuntimeError, match="invented failure"):
        get_or_build("bad", boom)
    assert "bad" not in bm25_cache._CACHE
    # A later successful build still works.
    index = get_or_build("bad", lambda: build_compact([{"ok": 1.0}]))
    assert index.frequency(0, "ok") == 1.0
    assert stats().builds == 2


def test_parallel_lookups_of_the_same_key_do_not_grow_the_cache():
    barrier = threading.Barrier(8)
    built = threading.Semaphore(0)

    def builder() -> CompactIndex:
        built.release()
        return build_compact([{f"t{i}": 1.0} for i in range(20)])

    def worker() -> None:
        barrier.wait()
        get_or_build("shared", builder)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # Some threads may race and build more than once; the cache keeps one entry.
    assert stats().entries == 1
    assert memory_bytes() == estimate_bytes(get_or_build("shared", builder))


# ---------------------------------------------------------------------------
# Pick results: cached path vs the existing builder, on every pick case
# ---------------------------------------------------------------------------


def _cache_kw(use_cache: bool) -> dict[str, bool]:
    """Pass use_cache only when the hooked build_index accepts it."""
    try:
        params = inspect.signature(build_index).parameters
    except (TypeError, ValueError):
        return {}
    if "use_cache" in params:
        return {"use_cache": use_cache}
    return {}


def _help_from_chunks(chunks: list[Chunk]) -> Bm25:
    kwargs = {}
    try:
        params = inspect.signature(Bm25.from_chunks).parameters
    except (TypeError, ValueError):
        params = {}
    if "use_cache" in params:
        kwargs["use_cache"] = False
    return Bm25.from_chunks(chunks, **kwargs)


def _apply_state(ops, query, state, *, index, examples):
    chosen, asked, queries, previous = apply(
        ops,
        query,
        chosen=state[0],
        asked=state[1],
        queries=state[2],
        previous=state[3],
        examples=examples,
        index=index,
    )
    return (chosen, asked, queries, previous)


def _warm_and_pick(ops, text, *, index, examples):
    state = ([], {}, 0, "")
    state = _apply_state(ops, None, state, index=index, examples=examples)
    return _apply_state(ops, text, state, index=index, examples=examples)


@needs_checkout
def test_cached_pick_matches_the_uncached_path_on_every_case():
    from gloxi.bench import pick

    cases = pick.load_cases()
    assert len(cases) >= 375
    listed = pick.listed_programs(root=pick.repo_root())
    tools = pick.file_tools(listed)
    tools.offered()
    ops = dict(tools._programs)
    assert len(ops) > 8
    examples = load_examples()
    fresh = build_index(ops, examples=examples, **_cache_kw(False))
    key = programs_fingerprint(ops, examples)
    cached = get_or_build(key, lambda: build_index(ops, examples=examples, **_cache_kw(False)))
    # Isolated: a new conversation for every wording, as the pick measurer does.
    for case in cases:
        old = _warm_and_pick(ops, case.text, index=fresh, examples=examples)
        new = _warm_and_pick(ops, case.text, index=cached, examples=examples)
        assert old[0] == new[0], f"{case.intent}/{case.lang}/{case.variant}"
        assert old[1] == new[1], f"{case.intent}/{case.lang}/{case.variant}"
    # Sequential: one conversation, sticky set, in case-file order.
    old_state = ([], {}, 0, "")
    new_state = ([], {}, 0, "")
    old_state = _apply_state(ops, None, old_state, index=fresh, examples=examples)
    new_state = _apply_state(ops, None, new_state, index=cached, examples=examples)
    assert old_state[0] == new_state[0]
    for case in cases:
        old_state = _apply_state(ops, case.text, old_state, index=fresh, examples=examples)
        new_state = _apply_state(ops, case.text, new_state, index=cached, examples=examples)
        assert old_state[0] == new_state[0], f"seq {case.intent}/{case.lang}/{case.variant}"
        assert old_state[1] == new_state[1], f"seq {case.intent}/{case.lang}/{case.variant}"


@needs_checkout
def test_cached_scores_match_toolpick_scores_on_the_real_program_list():
    from gloxi.bench import pick

    listed = pick.listed_programs(root=pick.repo_root())
    tools = pick.file_tools(listed)
    tools.offered()
    ops = dict(tools._programs)
    examples = load_examples()
    packed = build_index(ops, examples=examples, **_cache_kw(False))
    bags = [dict(packed.tf[name].items()) for name in packed.names]
    compact = get_or_build(
        "compact:" + programs_fingerprint(ops, examples),
        lambda: build_compact(bags),
    )
    cases = pick.load_cases()
    # A slice of languages plus a few phatic lines, not a second full pick run.
    sample = [c for c in cases if c.lang in {"uk", "en", "gl", "eu"} and c.variant == 0]
    sample += [c for c in cases if c.intent in {"chat_hello", "chat_thanks"} and c.lang == "es"]
    assert len(sample) >= 50
    for case in sample:
        old = scores(ops, case.text, examples=examples, index=packed)
        terms = toolpick_query_terms(packed, case.text)
        new = compact.scores_for(terms, k1=BM25_K1, b=BM25_B)
        assert list(old.values()) == new, f"{case.intent}/{case.lang}"


@needs_checkout
def test_cached_help_search_matches_the_uncached_path():
    chunks = list(default_chunks())
    assert len(chunks) >= 100
    # Language pools as search() builds them: the person's language, then English.
    uk = [c for c in chunks if c.lang == "uk" or c.lang.startswith("uk")]
    en = [c for c in chunks if c.lang == "en"]
    assert uk and en
    # search() builds a BM25 index per language pool, not over the whole
    # corpus (IDF would change). Compare like-for-like on those pools,
    # and also on the full set of passages as a single index.
    for pool, query, lang in (
        (uk, "як скопіювати файл", "uk"),
        (en, "copy a file without a network", "en"),
        (en, "night light", "en"),
        (chunks, "VPN", None),
    ):
        old = _help_from_chunks(pool)
        key = "compact:" + chunks_fingerprint(pool)
        bags = [Counter(stems(f"{c.heading}\n{c.text}")) for c in pool]
        compact = get_or_build(key, lambda bags=bags: build_compact(bags, int_lengths=True))
        query_stems = stems(query)
        old_scores = [old.score(query_stems, i) for i in range(len(pool))]
        new_scores = compact.scores_for(query_stems, k1=HELP_K1, b=HELP_B)
        assert old_scores == new_scores, query
        # On a single-language pool, search() ranks that pool alone, so it
        # must agree with a fresh Bm25 (hook or not).
        if lang is None:
            continue
        hits_search = search(query, pool, lang=lang, limit=5)
        hits_fresh = old.ranked(query, limit=5)
        assert [(h.path, h.heading, h.text, h.score) for h in hits_search] == [
            (h.path, h.heading, h.text, h.score) for h in hits_fresh
        ]


def test_helpdocs_search_on_handmade_chunks_is_unchanged_when_the_cache_is_used():
    chunks = [
        Chunk("guide/en.md", "Copy", "en", "Copy a file into another folder."),
        Chunk("guide/en.md", "Paste", "en", "Paste the copied file into the folder."),
        Chunk("guide/uk.md", "Копія", "uk", "Скопіювати файл у іншу теку."),
    ]
    queries = ("copy a file", "paste the file", "скопіювати файл", "xyzxyz")
    for query in queries:
        for lang in (None, "en", "uk"):
            off = search(query, chunks, lang=lang, limit=3)
            set_enabled(True)
            # Even before the hook, search() must not be broken by a live cache.
            on = search(query, chunks, lang=lang, limit=3)
            assert [(h.path, h.heading, h.text, h.score) for h in off] == [
                (h.path, h.heading, h.text, h.score) for h in on
            ]


# ---------------------------------------------------------------------------
# Hook (applied in the temporary copy): apply() and search() use the cache
# ---------------------------------------------------------------------------


def _build_index_is_hooked() -> bool:
    try:
        return "use_cache" in inspect.signature(build_index).parameters
    except (TypeError, ValueError):
        return False


def test_hooked_build_index_reuses_the_cache_and_rebuilds_when_ops_change():
    if not _build_index_is_hooked():
        pytest.skip("toolpick hook is not applied in this tree")
    from gloxi.tools import ProgramOperation

    def make(name: str, description: str) -> ProgramOperation:
        return ProgramOperation(
            function=name,
            tool="org.vilna.mcp.demo",
            name=name,
            label="Demo",
            description=description,
            parameters={"type": "object", "properties": {}},
            resource_args=(),
            external=False,
        )

    ops = {f"f{i}": make(f"f{i}", f"operation {i}") for i in range(10)}
    reset()
    first = build_index(ops, examples={})
    second = build_index(ops, examples={})
    assert first is second
    assert stats().builds == 1
    assert stats().hits == 1
    disabled = build_index(ops, examples={}, use_cache=False)
    assert disabled is not first
    # The uncached object is not stored as a second entry with the same key.
    changed = dict(ops)
    changed["f0"] = make("f0", "operation 0 changed")
    third = build_index(changed, examples={})
    assert third is not first
    assert stats().builds >= 2


def test_hooked_helpdocs_from_chunks_reuses_the_cache():
    params = inspect.signature(Bm25.from_chunks).parameters
    if "use_cache" not in params:
        pytest.skip("helpdocs hook is not applied in this tree")
    chunks = [
        Chunk("guide/en.md", "Copy", "en", "Copy a file into another folder."),
        Chunk("guide/en.md", "Mail", "en", "Search mail messages."),
    ]
    reset()
    first = Bm25.from_chunks(chunks)
    second = Bm25.from_chunks(chunks)
    assert first is second
    assert stats().builds == 1
    fresh = Bm25.from_chunks(chunks, use_cache=False)
    assert fresh is not first
    assert [h.score for h in first.ranked("copy a file", limit=2)] == [
        h.score for h in fresh.ranked("copy a file", limit=2)
    ]


# ---------------------------------------------------------------------------
# Hostile and boring edges
# ---------------------------------------------------------------------------


def test_fingerprint_does_not_follow_object_identity_or_the_environment():
    # Two equal passages are the same document set, even as new objects.
    a = Chunk("docs/files.en.md", "Files", "en", "Copy a file.")
    b = Chunk("docs/files.en.md", "Files", "en", "Copy a file.")
    assert a is not b
    assert chunks_fingerprint([a]) == chunks_fingerprint([b])
    # A different path is different content: the path is part of the passage,
    # not taken from the environment.
    c = Chunk("notes/files.en.md", "Files", "en", "Copy a file.")
    assert chunks_fingerprint([c]) != chunks_fingerprint([a])


def test_cache_does_not_write_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    get_or_build("disk", lambda: build_compact([{"a": 1.0}]))
    assert list(tmp_path.iterdir()) == []


def test_zero_budget_never_stores_but_still_scores():
    set_budget(0)
    index = get_or_build("z", lambda: build_compact([{"hello": 2.0}]))
    assert stats().entries == 0
    assert index.scores_for(["hello"], k1=1.2, b=0.5)[0] > 0


def test_build_compact_on_an_empty_corpus():
    index = build_compact([])
    assert index.n == 1
    assert index.tf == ()
    assert index.scores_for(["x"], k1=1.2, b=0.5) == []
    assert index.frequency(0, "x") == 0.0


def test_estimate_bytes_is_positive_and_grows_with_the_corpus():
    small = build_compact([{"a": 1.0}])
    large = build_compact([{f"t{i}": 1.0, "shared": 2.0} for i in range(200)])
    assert estimate_bytes(small) >= 1
    assert estimate_bytes(large) > estimate_bytes(small)
    assert estimate_bytes(large) == large.nbytes


def _reference_scores(
    bags: list[dict[str, float]],
    query_terms: list[str],
    *,
    k1: float,
    b: float,
) -> list[float]:
    n = max(len(bags), 1)
    lengths = [sum(bag.values()) or 1.0 for bag in bags]
    avgdl = (sum(lengths) / n) if bags else 1.0
    df: Counter[str] = Counter()
    for bag in bags:
        df.update(bag.keys())
    out = [0.0] * len(bags)
    for term in dict.fromkeys(query_terms):
        freq_df = df.get(term, 0)
        if freq_df <= 0:
            continue
        idf = math.log(1.0 + (n - freq_df + 0.5) / (freq_df + 0.5))
        if idf <= 0:
            continue
        for i, bag in enumerate(bags):
            freq = bag.get(term, 0.0)
            if freq <= 0:
                continue
            denom = freq + k1 * (1.0 - b + b * (lengths[i] / avgdl))
            out[i] += idf * (freq * (k1 + 1.0)) / denom
    return out


def test_simple_namespace_chunks_are_accepted_by_the_fingerprint():
    chunk = SimpleNamespace(path="p", heading="h", lang="en", text="hello")
    assert chunks_fingerprint([chunk]) == chunks_fingerprint([Chunk("p", "h", "en", "hello")])
