# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ``gloxi.context_budget``: history selected by a token budget."""

from __future__ import annotations

import json

import pytest

from gloxi.context_budget import (
    CYRILLIC_CHARS_PER_TOKEN,
    DEFAULT_ANSWER_RESERVE,
    DEFAULT_CLOUD_CONTEXT_SIZE,
    DEFAULT_CONTEXT_SIZE,
    LATIN_CHARS_PER_TOKEN,
    MESSAGE_OVERHEAD_TOKENS,
    PROTECTED_EXCHANGES,
    SHORTENED_MARK,
    TOO_LONG,
    FitResult,
    estimate_tokens,
    first_diff_index,
    first_paragraph,
    fit,
    message_tokens,
    request_text,
    shorten_reply,
    too_long_notice,
    tools_tokens,
)
from gloxi.llm import Message

# Gloxi's 15 languages (ADR 0009). Names and places are invented.
LANGUAGES = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)

# A two-paragraph assistant reply in each language, so shortening can drop
# the second paragraph. The first paragraph is a complete sentence.
REPLIES: dict[str, str] = {
    "uk": (
        "У понеділку Марина Коваль з Києва зустрінеться з Олегом у кав'ярні «Липа».\n\n"
        "Пізніше вони зайдуть до бібліотеки на вулиці Садовій, 12, і візьмуть дві книжки."
    ),
    "en": (
        "On Monday, Marina Koval from Kyiv will meet Oleh at the Linden café.\n\n"
        "Later they will visit the library at 12 Garden Street and borrow two books."
    ),
    "es": (
        "El lunes, Marina Koval de Kyiv se encontrará con Oleh en el café Tilo.\n\n"
        "Después irán a la biblioteca de la calle Jardín 12 y tomarán dos libros."
    ),
    "pl": (
        "W poniedziałek Maryna Kowal z Kijowa spotka się z Olehą w kawiarni Lipa.\n\n"
        "Później zajdą do biblioteki przy ulicy Ogrodowej 12 i wezmą dwie książki."
    ),
    "de": (
        "Am Montag trifft Marina Koval aus Kyjiw Oleh im Café Linde.\n\n"
        "Später gehen sie in die Bibliothek in der Gartenstraße 12 und leihen zwei Bücher."
    ),
    "fr": (
        "Lundi, Marina Koval de Kyiv retrouvera Oleh au café Tilleul.\n\n"
        "Ensuite ils passeront à la bibliothèque du 12, rue du Jardin, et prendront deux livres."
    ),
    "it": (
        "Lunedì Marina Koval di Kyiv incontrerà Oleh al caffè Tiglio.\n\n"
        "Poi andranno alla biblioteca di via del Giardino 12 e prenderanno due libri."
    ),
    "ro": (
        "Luni, Marina Koval din Kyiv se va întâlni cu Oleh la cafeneaua Tei.\n\n"
        "Apoi vor trece pe la biblioteca din strada Grădinii 12 și vor lua două cărți."
    ),
    "cs": (
        "V pondělí se Maryna Koval z Kyjeva setká s Olehem v kavárně Lípa.\n\n"
        "Pak zajdou do knihovny v Zahradní 12 a půjčí si dvě knihy."
    ),
    "lt": (
        "Pirmadienį Maryna Koval iš Kyjivo susitiks su Olehu kavinėje Liepa.\n\n"
        "Vėliau jie užeis į biblioteką Sodo gatvėje 12 ir paims dvi knygas."
    ),
    "ca": (
        "Dilluns, la Marina Koval de Kyiv es trobarà amb l'Oleh al cafè Til·ler.\n\n"
        "Després aniran a la biblioteca del carrer del Jardí 12 i agafaran dos llibres."
    ),
    "ca@valencia": (
        "Dilluns, Marina Koval de Kyiv es trobarà amb Oleh al café Til·ler.\n\n"
        "Després aniran a la biblioteca del carrer del Jardí 12 i agafaran dos llibres."
    ),
    "gl": (
        "O luns, Marina Koval de Kyiv reunirase con Oleh no café Tilia.\n\n"
        "Despois irán á biblioteca da rúa do Xardín 12 e levarán dous libros."
    ),
    "eu": (
        "Astelehenan, Kyiveko Marina Koval-ek Oleh ezagutuko du Ezkia kafetegian.\n\n"
        "Gero Lorategia kaleko 12ko liburutegira joango dira eta bi liburu hartuko dituzte."
    ),
    "pt": (
        "Na segunda-feira, Marina Koval de Kyiv encontra-se com Oleh no café Tília.\n\n"
        "Depois irão à biblioteca da Rua do Jardim 12 e levarão dois livros."
    ),
}

QUESTIONS: dict[str, str] = {
    "uk": "Що планує Марина на понеділок?",
    "en": "What is Marina planning for Monday?",
    "es": "¿Qué planea Marina para el lunes?",
    "pl": "Co Maryna planuje na poniedziałek?",
    "de": "Was plant Marina für Montag?",
    "fr": "Que prévoit Marina pour lundi?",
    "it": "Cosa prevede Marina per lunedì?",
    "ro": "Ce planifică Marina pentru luni?",
    "cs": "Co plánuje Maryna na pondělí?",
    "lt": "Ką Maryna planuoja pirmadieniui?",
    "ca": "Què planeja la Marina per dilluns?",
    "ca@valencia": "Què planeja Marina per a dilluns?",
    "gl": "Que planea Marina para o luns?",
    "eu": "Zer planeatzen du Marinak astelehenerako?",
    "pt": "O que é que a Marina planeia para segunda-feira?",
}


def chars(text: str) -> int:
    """A deterministic counter: one token per character, no overhead hidden."""
    return len(text)


def user(text: str) -> Message:
    return {"role": "user", "content": text}


def assistant(text: str) -> Message:
    return {"role": "assistant", "content": text}


def history_of(*turns: tuple[str, str]) -> list[Message]:
    out: list[Message] = []
    for question, reply in turns:
        out.append(user(question))
        out.append(assistant(reply))
    return out


def packed(result: FitResult) -> list[str]:
    return [m.get("content") or "" for m in result.messages]


# -- estimate_tokens ------------------------------------------------------------


def test_empty_text_is_zero_tokens():
    assert estimate_tokens("") == 0
    assert estimate_tokens("", count_tokens=chars) == 0


def test_latin_uses_four_characters_per_token():
    # "abcd" is exactly one token at 4 characters; "abcde" rounds up to 2.
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2
    assert LATIN_CHARS_PER_TOKEN == 4.0


def test_cyrillic_uses_two_and_a_half_characters_per_token():
    # 5 Cyrillic letters → 2 tokens at 2.5 characters each (rounded up).
    assert estimate_tokens("абвгд") == 2
    assert estimate_tokens("абвг") == 2  # 4 / 2.5 → 2
    assert estimate_tokens("аб") == 1
    assert CYRILLIC_CHARS_PER_TOKEN == 2.5


def test_cyrillic_of_the_same_length_costs_more_than_latin():
    latin = "abcdefghij"  # 10 chars → 3 tokens
    cyrillic = "абвгдежзий"  # 10 chars → 4 tokens
    assert estimate_tokens(cyrillic) > estimate_tokens(latin)
    assert estimate_tokens(latin) == 3
    assert estimate_tokens(cyrillic) == 4


def test_mixed_latin_and_cyrillic_are_counted_separately():
    # 4 Latin (1) + 5 Cyrillic (2) = 3, not 9/4 rounded as one bucket.
    assert estimate_tokens("abcdабвгд") == 3


def test_custom_counter_is_used_and_not_the_heuristic():
    seen: list[str] = []

    def counter(text: str) -> int:
        seen.append(text)
        return 7

    assert estimate_tokens("abcdefghij", count_tokens=counter) == 7
    assert seen == ["abcdefghij"]


def test_custom_counter_negative_is_clamped_to_zero():
    assert estimate_tokens("hello", count_tokens=lambda t: -3) == 0


def test_message_tokens_add_chatml_overhead():
    assert MESSAGE_OVERHEAD_TOKENS == 4
    assert message_tokens(user("abcd"), count_tokens=chars) == 8


def test_message_tokens_count_tool_calls_and_none_content():
    message: Message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "c1",
                "type": "function",
                "function": {"name": "files_list", "arguments": "{}"},
            }
        ],
    }
    encoded = json.dumps(message["tool_calls"], ensure_ascii=False)
    assert message_tokens(message, count_tokens=chars) == len(encoded) + MESSAGE_OVERHEAD_TOKENS


def test_tools_tokens_for_definitions_and_for_a_string():
    tools = [
        {
            "type": "function",
            "function": {"name": "files_list", "description": "List files", "parameters": {}},
        }
    ]
    assert tools_tokens(None) == 0
    assert tools_tokens([]) == 0
    assert tools_tokens("abcd") == 1
    assert tools_tokens(tools, count_tokens=chars) == len(json.dumps(tools, ensure_ascii=False))


# -- paragraphs and shortening --------------------------------------------------


def test_first_paragraph_stops_at_a_blank_line():
    assert first_paragraph("one\n\ntwo\n\nthree") == "one"
    assert first_paragraph("one\ntwo") == "one"
    assert first_paragraph("just one") == "just one"


def test_shorten_reply_adds_the_mark_and_keeps_the_first_paragraph():
    text = "First paragraph.\n\nSecond paragraph, much longer than the first."
    assert shorten_reply(text) == f"First paragraph.\n{SHORTENED_MARK}"
    assert SHORTENED_MARK == "[shortened]"


def test_shorten_reply_does_not_lengthen_a_single_paragraph():
    assert shorten_reply("Only one paragraph.") is None
    assert shorten_reply("") is None


# -- fit: nothing to trim -------------------------------------------------------


def test_short_history_is_kept_in_full():
    history = history_of(("hi", "hello"), ("again", "ok"))
    result = fit("SYS", None, history, user("next"), budget=4096, reserve_for_answer=512)
    assert result.too_long is False
    assert result.dropped == 0
    assert result.shortened == 0
    assert result.notice == ""
    assert packed(result) == ["SYS", "hi", "hello", "again", "ok", "next"]
    assert result.messages[0]["role"] == "system"
    assert result.messages[-1] == user("next")
    assert result.tokens > 0
    assert result.tokens <= 4096 - 512


def test_pending_may_be_a_string():
    result = fit("SYS", None, [], "hello", budget=200, reserve_for_answer=10)
    assert packed(result) == ["SYS", "hello"]
    assert result.messages[-1]["role"] == "user"


def test_system_and_tools_are_returned_unchanged():
    tools = [{"type": "function", "function": {"name": "files_list", "description": "X" * 20}}]
    system = "You are Gloxi.\nDo not invent buttons."
    result = fit(
        system, tools, history_of(("q", "a")), user("n"), budget=2000, reserve_for_answer=50
    )
    assert result.messages[0]["content"] is system or result.messages[0]["content"] == system
    # tools stay out of the messages (API field) and are only counted
    assert all(m["role"] != "tool" for m in result.messages)
    assert result.tokens >= tools_tokens(tools) + estimate_tokens(system) + MESSAGE_OVERHEAD_TOKENS


# -- last two exchanges stay complete -------------------------------------------


@pytest.mark.parametrize("lang", LANGUAGES)
def test_long_talks_in_every_language_keep_the_last_two_exchanges(lang: str):
    question = QUESTIONS[lang]
    reply = REPLIES[lang]
    # Several older long replies, then two recent ones that must stay intact.
    turns = [(f"{question} {i}", reply) for i in range(6)]
    history = history_of(*turns)
    # Tight room: force shortening and/or dropping, but not so tight that the
    # last two exchanges plus the new question overflow.
    result = fit(
        "SYS",
        None,
        history,
        user(question),
        budget=220,
        reserve_for_answer=20,
        lang=lang,
    )
    assert result.too_long is False
    contents = packed(result)
    assert contents[0] == "SYS"
    assert contents[-1] == question
    # The last two completed replies and their questions are word-for-word.
    assert contents[-5:-1] == [f"{question} 4", reply, f"{question} 5", reply]
    # Older kept replies, if shortened, still start with the first paragraph.
    first = first_paragraph(reply)
    for i, text in enumerate(contents[1:-5]):
        if i % 2 == 1 and text != reply:
            assert text == f"{first}\n{SHORTENED_MARK}"
            assert reply not in text or text.startswith(first)
    assert result.tokens <= 220 - 20


def test_protected_replies_are_never_shortened():
    long_reply = "Keep me whole.\n\nThis second paragraph would be dropped if shortened."
    history = history_of(
        ("old", long_reply),
        ("recent-1", long_reply),
        ("recent-2", long_reply),
    )
    result = fit(
        "S", None, history, user("n"), budget=200, reserve_for_answer=10, count_tokens=chars
    )
    assert result.too_long is False
    contents = packed(result)
    # The two recent replies stay complete, even though they have two paragraphs.
    assert contents[-5:-1] == ["recent-1", long_reply, "recent-2", long_reply]
    # The older one may be shortened (and with a per-character counter, will be).
    if "old" in contents:
        assert contents[contents.index("old") + 1] == f"Keep me whole.\n{SHORTENED_MARK}"
        assert result.shortened == 1


# -- dropping whole pairs -------------------------------------------------------


def test_two_hundred_short_exchanges_are_dropped_as_whole_pairs():
    history = history_of(*(("", "ok") for _ in range(200)))
    # Per-character counter: each "ok" message is 2+4 tokens, each empty user
    # is 0+4; an exchange is 10 tokens. System "S" is 1+4. Pending "n" is 1+4.
    # reserve 10, budget 90 → room for the request is 80; 5+5+10*k ≤ 80 → k ≤ 7.
    result = fit(
        "S", None, history, user("n"), budget=90, reserve_for_answer=10, count_tokens=chars
    )
    assert result.too_long is False
    body = result.messages[1:]  # drop the system message
    assert body[-1] == user("n")
    completed = body[:-1]
    assert len(completed) % 2 == 0
    assert all(
        completed[i]["role"] == "user" and completed[i + 1]["role"] == "assistant"
        for i in range(0, len(completed), 2)
    )
    # Last two exchanges are the most recent of the 200, complete.
    assert completed[-4:] == [user(""), assistant("ok"), user(""), assistant("ok")]
    assert result.dropped == 200 - len(completed) // 2
    assert result.dropped > 0
    assert result.shortened == 0  # "ok" cannot be shortened
    assert result.tokens <= 80


def test_exchanges_are_never_split():
    history = history_of(("q0", "a0"), ("q1", "a1"), ("q2", "a2"), ("q3", "a3"))
    result = fit("S", None, history, user("n"), budget=50, reserve_for_answer=4, count_tokens=chars)
    contents = packed(result)[1:]
    # Every kept question is followed by its own answer (or is the pending one).
    kept = contents[:-1]
    assert kept in (
        ["q2", "a2", "q3", "a3"],
        ["q1", "a1", "q2", "a2", "q3", "a3"],
        ["q0", "a0", "q1", "a1", "q2", "a2", "q3", "a3"],
    )


# -- a 10 000-character message -------------------------------------------------


def test_a_ten_thousand_character_old_reply_is_shortened():
    head = "Opening sentence of the long note."
    long_reply = head + "\n\n" + ("z" * 10_000)
    assert len(long_reply) >= 10_000
    history = history_of(
        ("old", long_reply),
        ("r1", "short one"),
        ("r2", "short two"),
    )
    result = fit(
        "S", None, history, user("n"), budget=200, reserve_for_answer=10, count_tokens=chars
    )
    assert result.too_long is False
    contents = packed(result)
    assert f"{head}\n{SHORTENED_MARK}" in contents
    assert long_reply not in contents
    assert "short one" in contents and "short two" in contents
    assert result.shortened == 1
    assert all(len(c) < 10_000 for c in contents)


def test_a_ten_thousand_character_pending_message_that_does_not_fit_is_too_long():
    huge = "H" * 10_000
    result = fit(
        "S",
        None,
        history_of(("q", "a")),
        user(huge),
        budget=100,
        reserve_for_answer=10,
        count_tokens=chars,
    )
    assert result.too_long is True
    assert result.messages == []
    assert result.notice == too_long_notice("en")
    assert "start a new conversation" in result.notice.lower()


def test_a_ten_thousand_character_protected_reply_that_does_not_fit_is_too_long():
    huge = "H" * 10_000
    history = history_of(("r1", huge), ("r2", "ok"))
    result = fit(
        "S", None, history, user("n"), budget=80, reserve_for_answer=10, count_tokens=chars
    )
    assert result.too_long is True
    assert result.messages == []


# -- budget smaller than the system prompt --------------------------------------


def test_budget_smaller_than_the_system_prompt_is_too_long():
    system = "SYSTEM PROMPT THAT IS ALREADY LONG"
    result = fit(system, None, [], user("hi"), budget=8, reserve_for_answer=2, count_tokens=chars)
    assert estimate_tokens(system, chars) + MESSAGE_OVERHEAD_TOKENS > 8 - 2
    assert result.too_long is True
    assert result.messages == []
    assert result.notice == TOO_LONG


@pytest.mark.parametrize("lang", LANGUAGES)
def test_too_long_notice_exists_in_every_language(lang: str):
    text = too_long_notice(lang)
    assert text
    assert "Herkos" not in text
    assert "herkos" not in text.lower()
    # Each language has its own wording; English is the gettext key.
    if lang == "en":
        assert text == TOO_LONG
        assert "too long" in text.lower()
        assert "new conversation" in text.lower()
    else:
        assert text != TOO_LONG
        # A single Latin letter does not make a translation "English".
        assert any(c.isalpha() and not ("a" <= c.lower() <= "z") for c in text) or lang in {
            "ca",
            "ca@valencia",
            "gl",
            "pt",
            "es",
            "it",
            "fr",
            "ro",
            "eu",
            "de",
            "pl",
            "cs",
            "lt",
        }


def test_too_long_notice_follows_the_interface_language(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LANGUAGE", "uk")
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.delenv("LC_MESSAGES", raising=False)
    monkeypatch.delenv("LANG", raising=False)
    assert too_long_notice() == too_long_notice("uk")
    assert "нову розмову" in too_long_notice()


# -- prefix stability -----------------------------------------------------------


def _turn_messages(
    system: str,
    tools: list[dict] | None,
    completed: list[tuple[str, str]],
    pending: str,
    budget: int,
    reserve: int,
) -> tuple[list[Message], FitResult]:
    history = history_of(*completed)
    result = fit(
        system,
        tools,
        history,
        user(pending),
        budget=budget,
        reserve_for_answer=reserve,
        count_tokens=chars,
    )
    return result.messages, result


def test_the_start_of_the_request_changes_as_little_as_possible():
    """A growing talk should keep a long common prefix between turns.

    The test counts how many times the first differing character sits at or
    before the end of the system prompt (a break that throws away the cached
    history, leaving only the system prompt and the functions). Shortening
    an old reply or dropping a pair at the start is sometimes necessary;
    it must not happen on every turn.
    """
    system = "SYSTEM"
    tools = [{"type": "function", "function": {"name": "files_list", "description": "list"}}]
    # Each exchange is short; 40 turns will overflow a modest budget and
    # force some drops, but most turns should only append at the end.
    budget = 320
    reserve = 20
    completed: list[tuple[str, str]] = []
    previous = ""
    prefixes: list[int] = []
    system_end = len(request_text([{"role": "system", "content": system}]))
    history_breaks = 0
    first_diff_moved = 0
    last_diff: int | None = None

    for turn in range(40):
        pending = f"q{turn:02d}"
        messages, result = _turn_messages(system, tools, completed, pending, budget, reserve)
        assert result.too_long is False, f"turn {turn} refused unexpectedly"
        # The system prompt is the first message, unchanged; the functions
        # are serialized at the end and stay byte-for-byte the same.
        assert messages[0]["content"] == system
        current = request_text(messages, tools)
        tools_tail = request_text([], tools)
        assert current.startswith("system\nSYSTEM\n")
        assert current.endswith(tools_tail)
        if previous:
            diff = first_diff_index(previous, current)
            prefixes.append(diff)
            if diff <= system_end:
                history_breaks += 1
            if last_diff is not None and diff != last_diff:
                first_diff_moved += 1
            last_diff = diff
        completed.append((pending, f"a{turn:02d}-answer"))
        previous = current

    # At least the first few turns only append (first difference at the end).
    assert prefixes, "need at least two turns to compare"
    # Most turns must keep some of the history in the common prefix.
    history_kept = sum(1 for d in prefixes if d > system_end)
    assert history_kept >= len(prefixes) // 2
    # A sliding window that dropped one pair every turn would break the
    # history prefix almost every overflow turn. We allow a handful of
    # breaks (a drop of the oldest pair, or the first shortening).
    assert history_breaks <= 8, f"history prefix broke {history_breaks} times: {prefixes}"
    # After a drop, the first differing position jumps down; the next turns
    # should only append (the position grows) until the headroom is used up.
    downward = [i for i in range(1, len(prefixes)) if prefixes[i] < prefixes[i - 1]]
    for i in downward:
        run = 0
        j = i
        while j + 1 < len(prefixes) and prefixes[j + 1] > prefixes[j]:
            run += 1
            j += 1
        assert run >= 2, f"no append run after a drop at {i}: {prefixes}"
    # Report the figures (they show up in a failed assertion and in -s).
    assert first_diff_moved >= 1  # the position is not stuck at the start
    print(
        f"prefix: turns={len(prefixes)} history_breaks={history_breaks} "
        f"first_diff_moved={first_diff_moved} downward={len(downward)} "
        f"diffs={prefixes}"
    )


def test_a_drop_leaves_headroom_so_the_next_turns_only_append():
    system = "S"
    completed = [(f"q{i:02d}", f"a{i:02d}") for i in range(20)]
    budget, reserve = 120, 10
    messages, first = _turn_messages(system, None, completed, "p00", budget, reserve)
    assert first.too_long is False
    assert first.dropped > 0
    previous = request_text(messages)
    start = first_diff_index(request_text([{"role": "system", "content": system}]), previous)
    # The kept history start should stay the same for the next two turns.
    for extra in range(2):
        completed.append((f"p{extra:02d}", f"b{extra:02d}"))
        messages, result = _turn_messages(
            system, None, completed, f"p{extra + 1:02d}", budget, reserve
        )
        assert result.too_long is False
        current = request_text(messages)
        diff = first_diff_index(previous, current)
        assert diff > start, (diff, start, result.dropped)
        previous = current


def test_first_diff_index_of_a_pure_append_is_the_old_length():
    assert first_diff_index("abc", "abcd") == 3
    assert first_diff_index("abc", "abX") == 2
    assert first_diff_index("abc", "abc") == 3


# -- inputs are not mutated, odd histories, bad values --------------------------


def test_fit_does_not_mutate_the_history_or_pending():
    long_reply = "Head.\n\n" + ("y" * 200)
    history = history_of(("old", long_reply), ("r1", "a1"), ("r2", "a2"))
    snapshot = json.dumps(history, ensure_ascii=False)
    pending = user("next")
    pending_snapshot = dict(pending)
    result = fit("S", None, history, pending, budget=120, reserve_for_answer=10, count_tokens=chars)
    assert result.shortened == 1 or result.dropped >= 0
    assert json.dumps(history, ensure_ascii=False) == snapshot
    assert pending == pending_snapshot


def test_odd_length_history_is_grouped_without_dropping_a_half_pair_silently():
    history = [user("q0"), assistant("a0"), user("lonely")]
    result = fit("S", None, history, None, budget=400, reserve_for_answer=10, count_tokens=chars)
    assert packed(result) == ["S", "q0", "a0", "lonely"]


def test_reserve_larger_than_budget_is_too_long():
    result = fit("S", None, history_of(("q", "a")), user("n"), budget=10, reserve_for_answer=20)
    assert result.too_long is True
    assert result.messages == []


@pytest.mark.parametrize("budget", [-1, True, 3.5, "4096"])
def test_invalid_budget_is_rejected(budget: object):
    with pytest.raises(ValueError, match="budget"):
        fit("S", None, [], None, budget=budget, reserve_for_answer=0)  # type: ignore[arg-type]


@pytest.mark.parametrize("reserve", [-1, True, 1.5])
def test_invalid_reserve_is_rejected(reserve: object):
    with pytest.raises(ValueError, match="reserve_for_answer"):
        fit("S", None, [], None, budget=100, reserve_for_answer=reserve)  # type: ignore[arg-type]


def test_default_window_matches_the_engine():
    assert DEFAULT_CONTEXT_SIZE == 4096
    assert DEFAULT_CLOUD_CONTEXT_SIZE == 128_000
    assert DEFAULT_ANSWER_RESERVE == 512
    assert PROTECTED_EXCHANGES == 2


def test_bidi_marks_are_counted_and_do_not_break_fit():
    # U+202E (right-to-left override) plus Latin letters: still a normal string.
    text = "abc\u202edef"
    result = fit("S", None, history_of((text, "ok")), user("n"), budget=200, reserve_for_answer=10)
    assert result.too_long is False
    assert result.messages[1]["content"] == text


def test_empty_history_and_no_pending():
    result = fit("SYS", None, [], None, budget=100, reserve_for_answer=10)
    assert packed(result) == ["SYS"]
    assert result.dropped == 0
