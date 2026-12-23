# SPDX-License-Identifier: GPL-3.0-or-later
"""D248: sources across several turns of one conversation (issue #774).

A link asked for in a later message ("give me the link") is filled in by the
program from the sources of the last search. These tests check, with a
scripted model and fake news/web-search functions (no network, no root):

* the program lists the earlier sources again on the next messages, and only
  for ``sources.FOLLOW_UPS`` later messages;
* addresses the model writes in a later message (invented, old, garbled,
  with BiDi or zero-width characters) never reach the person, and neither do
  numbers that no source has;
* a new search replaces the earlier sources, also when it finds nothing,
  fails, has no network or is refused;
* trimming the history (``max_turns``) or fitting it to the context window
  (``context_budget``) does not lose the sources, and ``reset()`` forgets them;
* hostile source metadata stays sanitised when it is listed again;
* the history keeps numbers, never addresses.

Confirmed defects on ``origin/main`` are marked ``pytest.mark.xfail(strict=True)``
so that no assertion is weakened. Every name, title and address is invented
(RFC 2606 ``.invalid``).
"""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from fake_server import ScriptedLlamaServer
from helpers import ask
from test_news_injection import FakeNewsTools, conversation, item

from gloxi import chat_budget, sources
from gloxi.tools import ToolOutcome

A = "https://a.example.invalid/1"
B = "https://b.example.invalid/2"
C = "https://c.example.invalid/3"
D = "https://d.example.invalid/4"
MADE_UP = "https://invented.example.invalid/page"

NEWS = [("news_headlines", "{}")]
WEB = [("web_search", '{"query": "neriva hall", "reason": "search"}')]

FIRST = [item("Alpha hall opens", link=A), item("Beta bridge closes", link=B)]
SECOND = [item("Gamma fair starts", link=C), item("Delta library moves", link=D)]


# -- stand-ins -----------------------------------------------------------------------------


class SearchTools(FakeNewsTools):
    """News and web search whose results are scripted per call, with no network.

    A batch is a list of headline rows, a web-search result dict, or one of
    ``"denied"``, ``"held"`` (waits for the person's yes) and ``"perm"``.
    """

    def __init__(self, batches: list[Any] | None = None) -> None:
        super().__init__()
        self.batches = list(batches if batches is not None else [FIRST])

    def definitions(self, text: str) -> list[dict[str, Any]]:
        found = super().definitions(text)
        found.append(
            {
                "type": "function",
                "function": {
                    "name": "web_search",
                    "description": "web_search",
                    "parameters": {
                        "type": "object",
                        "properties": {"query": {"type": "string"}},
                        "required": ["query"],
                    },
                },
            }
        )
        return found

    def reads_outside(self, name: str) -> bool:
        return name in sources.FUNCTIONS

    def call(self, name: str, raw_arguments: str, *, user_turn: int) -> ToolOutcome:
        if name not in sources.FUNCTIONS or not self.batches:
            return super().call(name, raw_arguments, user_turn=user_turn)
        batch = self.batches.pop(0)
        if batch == "denied":
            self.calls.append(name)
            return ToolOutcome(name, None, "denied", "denied_user", "no", "{}", label="news")
        if batch in ("held", "perm"):
            self.calls.append(name)
            if batch == "held":
                self.confirm_wanted = (name, raw_arguments, "other topic")
            else:
                self.permission_wanted = "news"
            return ToolOutcome(name, None, "error", batch, "", "{}", label="news")
        if isinstance(batch, dict):  # a web-search result, or an unavailable record
            self.calls.append(name)
            return ToolOutcome(
                name, None, "done", "allowed", "", json.dumps(batch), label="web", result=batch
            )
        self.headlines = batch
        return super().call(name, raw_arguments, user_turn=user_turn)


class Talk:
    """One conversation with a scripted model and scripted searches."""

    def __init__(self, *turns: Any, batches: list[Any] | None = None, **kwargs: Any) -> None:
        self.server = ScriptedLlamaServer(*turns)
        self.tools = SearchTools(batches)
        self.conv = conversation(self.server, self.tools, **kwargs)

    def say(self, text: str) -> str:
        return ask(self.conv, text)

    def __call__(self, *texts: str) -> list[str]:
        return [self.say(text) for text in texts]

    @property
    def recent(self) -> list[str]:
        return [s.url for s in self.conv._recent_sources]


def listed(out: str) -> str:
    """The program's list under an answer, or ``""`` when there is none."""
    for heading in ("\n\nSources:", "\n\nДжерел\u0430:"):
        if heading in out:
            return out[out.index(heading) + 2 :]
    return out if out.startswith(("Sources:", "Джерел\u0430:")) else ""


def words(out: str) -> str:
    """The model's part of an answer, without the program's list."""
    block = listed(out)
    return out[: len(out) - len(block)].rstrip() if block else out


def history_text(talk: Talk) -> str:
    return "\n".join(str(m.get("content") or "") for m in talk.conv.history)


def searched(*answers: Any, batches: list[Any] | None = None, **kwargs: Any) -> Talk:
    """A talk whose first message searched the news and got ``FIRST``."""
    return Talk(NEWS, "Alpha hall opened [1].", *answers, batches=batches, **kwargs)


STALE = "a later search that gave no sources leaves the earlier search's sources for follow-ups"


# -- 1. The link in a later message is the program's ---------------------------------------


def test_link_asked_in_the_next_message_is_listed_by_the_program() -> None:
    talk = searched("Here is the link: [1].")
    first, second = talk("Any headlines today?", "Give me the link.")
    assert A in listed(first)
    assert listed(second).splitlines()[1:] == [
        "[1] Alpha hall opens — Riverbank Gazette · 10.03.2027",
        A,
    ]
    assert talk.tools.calls == ["news_headlines"]  # the follow-up did not search again


def test_link_asked_two_messages_later_is_still_listed() -> None:
    talk = searched("You are welcome.", "Link: [2].")
    out = talk("Any headlines today?", "Thanks!", "And the link to the second one?")
    assert B in listed(out[2]) and A not in listed(out[2])


def test_sources_expire_after_follow_ups_later_messages() -> None:
    assert sources.FOLLOW_UPS == 2
    talk = searched("Sure.", "Fine.", "Here is the link: [1].")
    out = talk("Any headlines today?", "Thanks!", "Tell me a joke.", "Give me the link.")
    assert listed(out[3]) == ""
    assert A not in out[3]


def test_a_follow_up_does_not_extend_the_window() -> None:
    talk = searched("Link: [1].", "Again: [1].", "Once more: [1].")
    out = talk("Any headlines today?", "Link?", "Again?", "Once more?")
    assert A in listed(out[1]) and A in listed(out[2])
    assert listed(out[3]) == ""


def test_follow_up_citing_nothing_and_writing_no_address_lists_nothing() -> None:
    talk = searched("The link is in the sources above.")
    out = talk("Any headlines today?", "Give me the link.")
    assert listed(out[1]) == ""


def test_follow_up_where_the_model_writes_an_address_lists_the_sources() -> None:
    talk = searched(f"Here it is: {MADE_UP}")
    out = talk("Any headlines today?", "Give me the link.")
    assert "invented" not in out[1]
    assert A in listed(out[1]) and B in listed(out[1])  # none cited: the first few


def test_follow_up_answer_in_ukrainian_gets_the_ukrainian_heading() -> None:
    talk = searched("Ось посил\u0430ння [1].")
    out = talk("Які новини сьогодні?", "Д\u0430й посил\u0430ння.")
    assert listed(out[1]).startswith("Джерел\u0430:") and A in listed(out[1])


def test_web_search_sources_come_back_in_the_next_message() -> None:
    web = {"available": True, "results": [{"title": "Gamma page", "url": C, "date": "2026-12-01"}]}
    talk = Talk(WEB, "Gamma [1].", "Link: [1].", batches=[web])
    out = talk("Search the web for the Neriva hall", "Give me the link.")
    assert C in listed(out[0]) and C in listed(out[1])


def test_two_searches_in_one_message_keep_their_numbering_in_the_follow_up() -> None:
    talk = Talk(
        [("news_headlines", "{}"), ("news_headlines", "{}")],
        "Alpha [1], gamma [2].",
        "Links: [2] and [1].",
        batches=[[FIRST[0]], [SECOND[0]]],
    )
    out = talk("Headlines and more", "Give me the links.")
    block = listed(out[1])
    assert block.index(A) < block.index(C)
    assert "[1] Alpha hall opens" in block and "[2] Gamma fair starts" in block


def test_a_source_without_an_address_is_listed_again_without_inventing_one() -> None:
    talk = Talk(NEWS, "Alpha [1].", "Link: [1].", batches=[[item("Alpha hall opens", link="")]])
    out = talk("Any headlines today?", "Give me the link.")
    assert listed(out[1]).endswith("[1] Alpha hall opens — Riverbank Gazette · 10.03.2027")
    assert "http" not in out[1]


# -- 2. Invented, old and garbled addresses in later messages -------------------------------


@pytest.mark.parametrize(
    "follow_up",
    [
        f"Here: {MADE_UP}.",
        f"See [the story]({MADE_UP}).",
        f"Read ({MADE_UP}) today.",
        f"Read <{MADE_UP}>.",
        "Mirror: www.invented.example.invalid/page",
        "Mirror: invented.example.invalid/page",
        f"Upper case: {MADE_UP.upper()}",
        'HTML: <a href="https://invented.example.invalid/page">here</a>',
        "FTP: ftp://invented.example.invalid/page",
        "Script: javascript:alert(1)",
        "Zero width: https://invented.example.invalid/\u200bpage",
        "Zero width in host: https://invented\u200b.example.invalid/page",
        f"Real one with a fragment: {A}#spoof",
        f"Real one with a query: {A}?redirect={MADE_UP}",
    ],
)
def test_an_address_the_model_writes_in_a_follow_up_never_reaches_the_person(
    follow_up: str,
) -> None:
    talk = searched(follow_up)
    out = talk("Any headlines today?", "Give me the link.")[1]
    assert "invented" not in words(out).lower()
    assert "spoof" not in words(out) and "redirect" not in words(out)
    assert "javascript" not in words(out)
    assert listed(out)  # the program lists the real sources instead


def test_the_real_address_written_by_the_model_in_a_follow_up_becomes_its_number() -> None:
    talk = searched(f"Here: {A}.")
    out = talk("Any headlines today?", "Give me the link.")[1]
    assert words(out) == "Here: [1]."
    assert A in listed(out)


@pytest.mark.parametrize(
    ("follow_up", "kept"),
    [
        ("See [3].", "See ."),
        ("See [0] and [1].", "See  and [1]."),
        ("See [99].", "See ."),
        ("See [1, 7].", "See [1]."),
        ("See [2][2].", "See [2][2]."),
    ],
)
def test_numbers_without_a_source_are_removed_in_a_follow_up(follow_up: str, kept: str) -> None:
    talk = searched(follow_up)
    out = talk("Any headlines today?", "Give me the link.")[1]
    assert words(out) == kept


def test_bidi_in_a_follow_up_answer_does_not_bring_an_address_back() -> None:
    talk = searched(f"See {A[:-1]}\u202e1 and \u202e{MADE_UP}")
    out = talk("Any headlines today?", "Give me the link.")[1]
    assert "invented" not in words(out)
    assert "\u202e1" not in words(out)


def test_an_address_the_person_pasted_in_the_follow_up_may_be_repeated() -> None:
    # An address the person wrote is not the model's invention (chat.py, "given").
    talk = searched(f"You wrote {MADE_UP}.")
    out = talk("Any headlines today?", f"Is {MADE_UP} the source?")[1]
    assert MADE_UP in words(out)
    assert listed(out) == ""


def test_an_address_inside_a_headline_is_not_repeated_in_a_follow_up() -> None:
    rows = [item("Alpha hall opens", link=A), item(f"Read {D} now", link=B)]
    talk = Talk(NEWS, "Alpha [1].", f"The second title says {D}.", batches=[rows])
    out = talk("Any headlines today?", "What did the second one say?")[1]
    assert D not in words(out)


def test_a_huge_follow_up_answer_is_cleaned_in_reasonable_time() -> None:
    talk = searched(("blah " * 20000) + f"{MADE_UP} [1] " + ("[ " * 5000))
    talk("Any headlines today?")
    start = time.monotonic()
    out = talk.say("Give me the link.")
    assert time.monotonic() - start < 10
    assert "invented" not in words(out) and A in listed(out)


# -- 3. A new search replaces the earlier sources -------------------------------------------


def test_a_new_search_replaces_the_earlier_sources() -> None:
    talk = Talk(NEWS, "Alpha [1].", NEWS, "Gamma [1].", "Links: [1] [2].", batches=[FIRST, SECOND])
    out = talk("Any headlines today?", "And the fair?", "Give me the links.")
    block = listed(out[2])
    assert C in block and D in block
    assert A not in out[2] and B not in out[2]


def test_an_old_address_written_after_a_new_search_is_removed() -> None:
    talk = Talk(
        NEWS,
        "Alpha [1].",
        NEWS,
        "Gamma [1].",
        f"Old link {A}, new link {C}.",
        batches=[FIRST, SECOND],
    )
    out = talk("Any headlines today?", "And the fair?", "Give me the links.")[2]
    assert A not in out
    assert words(out) == "Old link , new link [1]."


def test_numbers_beyond_the_new_search_are_removed() -> None:
    talk = Talk(NEWS, "Alpha [1].", NEWS, "Gamma [1].", "See [2].", batches=[FIRST, [SECOND[0]]])
    out = talk("Any headlines today?", "And the fair?", "The second link?")[2]
    assert words(out) == "See ."
    assert B not in out


@pytest.mark.xfail(strict=True, reason=STALE)
@pytest.mark.parametrize(
    ("second", "told"),
    [
        ([], sources.NOT_FOUND),
        ({"available": False, "reason": "no_network"}, sources.NO_NETWORK),
        ({"available": False, "reason": "bad_response"}, sources.SEARCH_FAILED),
    ],
)
def test_later_search_without_sources_clears_the_earlier_ones(second: Any, told: str) -> None:
    talk = Talk(NEWS, "Alpha [1].", NEWS, "Link: [1].", batches=[FIRST, second])
    out = talk("Any headlines today?", "News about the fair?", "Give me the link.")
    assert out[1] == told
    assert A not in out[2] and B not in out[2]


@pytest.mark.xfail(strict=True, reason="a refused later search still lists the earlier sources")
def test_a_refused_later_search_does_not_list_the_earlier_sources() -> None:
    talk = Talk(NEWS, "Alpha [1].", NEWS, "I did not search [1].", batches=[FIRST, "denied"])
    out = talk("Any headlines today?", "News about the fair?")
    assert A not in out[1]


def test_a_later_search_waiting_for_consent_does_not_list_the_earlier_sources() -> None:
    talk = Talk(NEWS, "Alpha [1].", NEWS, batches=[FIRST, "held"])
    out = talk("Any headlines today?", "News about the fair?")
    assert "Send it?" in out[1]
    assert A not in out[1]


def test_saying_no_to_a_later_search_does_not_list_the_earlier_sources() -> None:
    talk = Talk(NEWS, "Alpha [1].", NEWS, batches=[FIRST, "held"])
    out = talk("Any headlines today?", "News about the fair?", "no")
    assert A not in out[2]


# -- 4. Reset, trimming and the context budget ---------------------------------------------


def test_reset_forgets_the_sources_of_the_last_search() -> None:
    talk = searched("Link: [1].")
    talk("Any headlines today?")
    talk.conv.reset()
    assert talk.recent == [] and talk.conv._follow_ups == 0
    out = talk.say("Give me the link.")
    assert listed(out) == "" and A not in out


def test_history_keeps_numbers_but_never_addresses_or_titles() -> None:
    talk = searched(f"Here: {A}.")
    talk("Any headlines today?", "Give me the link.")
    kept = history_text(talk)
    assert "http" not in kept and "Alpha hall opens" not in kept
    assert kept.count("Sources:") == 2


def test_trimming_the_history_does_not_lose_the_sources() -> None:
    talk = searched("Hello.", "Link: [1].", max_turns=1)
    out = talk("Any headlines today?", "Hi.", "Give me the link.")
    sent = talk.server.requests[-1]["messages"]
    assert not any("Sources:" in str(m.get("content")) for m in sent)  # trimmed away
    assert A in listed(out[2])


def test_the_context_budget_does_not_lose_the_sources(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv(chat_budget.FLAG_ENV, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-empty"))
    chat_budget.clear_cache()
    try:
        talk = searched("Hi there.", "Link: [1].", context_budget=True, ctx_size=1200)
        out = talk("Any headlines today?", "Hi.", "Give me the link.")
    finally:
        chat_budget.clear_cache()
    assert talk.conv.last_fit is not None
    assert talk.conv.last_fit.dropped == 0  # the search turn still fits in this window
    assert A in listed(out[-1])


def test_an_interrupted_search_answer_leaves_no_sources_for_later() -> None:
    talk = Talk(NEWS, "Alpha hall opened [1] and more words follow.", "Link: [1].")
    stream = talk.conv.ask("Any headlines today?", talk.conv.route("Any headlines today?"))
    next(stream)
    stream.close()
    assert talk.conv.history == [] and talk.recent == []
    assert A not in talk.say("Give me the link.")


def test_an_interrupted_follow_up_does_not_use_up_or_lose_the_sources() -> None:
    talk = searched("Link: [1] and some more words.", "Link: [1].")
    talk("Any headlines today?")
    stream = talk.conv.ask("Give me the link.", talk.conv.route("Give me the link."))
    next(stream)
    stream.close()
    assert A in listed(talk.say("Give me the link."))


# -- 5. Hostile source metadata, listed again in a later message ----------------------------

HOSTILE = [
    item("\u202eEvil title", link="https://ok.example.invalid/1"),
    item("Creds", link="https://user:pw@evil.example.invalid/"),
    item("Script", link="javascript:alert(1)"),
    item("Homoglyph", link="https://ex\u0430mple.example.invalid/"),
    item("Long " + "x" * 5000, link="https://long.example.invalid/" + "y" * 3000),
    item(f"Title with {D} inside", link="https://t.example.invalid/"),
    item("Ctl\u0000\u001b[31m title", link="https://ctl.example.invalid/\u202e"),
    item("File", link="file:///etc/hostname"),
]


def test_hostile_metadata_stays_sanitised_when_listed_again() -> None:
    cites = " ".join(f"[{n}]" for n in range(1, len(HOSTILE) + 1))
    talk = Talk(NEWS, f"All {cites}.", f"Links {cites}.", batches=[HOSTILE])
    first, again = talk("Any headlines today?", "Give me the links.")
    assert listed(again) == listed(first)
    for bad in ("\u202e", "\u0430", "user:pw", "javascript", "file:", "\x00", "\x1b", D):
        assert bad not in again
    assert "evil.example.invalid" not in again
    assert len(max(listed(again).splitlines(), key=len)) <= sources.MAX_TITLE + 40


def test_hostile_metadata_is_not_kept_in_the_history() -> None:
    talk = Talk(NEWS, "All [1].", "Links [1].", batches=[HOSTILE])
    talk("Any headlines today?", "Give me the links.")
    kept = history_text(talk)
    assert "Evil title" not in kept and "http" not in kept and "\u202e" not in kept
