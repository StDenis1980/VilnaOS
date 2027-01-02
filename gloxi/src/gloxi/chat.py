# SPDX-License-Identifier: GPL-3.0-or-later
"""A conversation: system prompt plus the running history."""

from __future__ import annotations

import json
import posixpath
import re
import threading
from collections.abc import Callable, Iterable, Iterator
from datetime import date
from gettext import gettext as _
from pathlib import Path

from gloxi import (
    actions_flow,
    answer_check,
    bill_block,
    calc_block,
    calc_dates,
    calc_words,
    chat_budget,
    command_guard,
    compound,
    crisis_guard,
    cut_note,
    delete_guard,
    dose_guard,
    file_change,
    file_read,
    fit_result,
    freelance,
    general_question,
    help_inject,
    helpdocs,
    human_question,
    lang_hint,
    letter_changes,
    letter_request,
    link_guard,
    lite_refusal,
    live_data,
    mail_digest,
    mail_flow,
    morning_digest,
    move_guard,
    net_consent,
    net_live,
    official_letter,
    open_hint,
    origin,
    pasted_draft,
    plan,
    rates,
    recipes,
    refusals,
    reminder_claim,
    repeats,
    scam_check,
    search_confirm,
    secretary,
    sources,
    starters,
    tidy_flow,
    unread_file,
    update_check,
    vpn_request,
    why_flow,
)
from gloxi import (
    memory as memory_store,
)
from gloxi import (
    schedule as schedule_mod,
)
from gloxi import (
    usage_log as usage,
)
from gloxi.actionlog import ActionLog
from gloxi.asked_part import LONG_CHARS, asked_part, may_act
from gloxi.howto import asks_how_to, is_howto
from gloxi.llm import CutOff, Looped, Message, ModelError, ToolCall, ToolStarted
from gloxi.net_permission import NetPermission
from gloxi.router import Route, Router, Target
from gloxi.tools import FILES_TOOL, RATES_TOOL, FileTools, ToolOutcome
from gloxi.truncated_call import is_cut_arguments
from gloxi.truncated_call import says as cut_says

# Small local models have small context windows; keep the tail of the talk.
DEFAULT_MAX_TURNS = 20
# Tool calls the model may make while answering one message. Milestone В3's
# "read the email, add the event, prepare the answer" takes four (find, read,
# add, save the draft), so four left no room for a model that first looks at
# the accounts or the folders. Each round is one more request to the model.
MAX_TOOL_ROUNDS = 6


def status_line(name: str) -> str:
    """What to show while the model prepares the call of function ``name``."""
    if name == "calculate":
        return _("Calculating…")
    if name == "date_math":
        return _("Counting the dates…")
    if name.startswith("files_"):
        return _("Looking at your files…")
    return _("Working on it…")


# Calls run from one answer of the model; a looping model may send hundreds,
# and each could open a window for the person.
MAX_CALLS_PER_ANSWER = 8

# Letters Russian has and Ukrainian does not.
_RUSSIAN_ONLY = frozenset("ыэъёЫЭЪЁ")
UKRAINIAN_HINT = "(Answer in Ukrainian, not in Russian.)"
# English names whatever the locale: the prompt to the model is in English.
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def today_line(day: date) -> str:
    """The sentence that tells the model the date.

    A small local model knows only the year it was trained in and answered
    "2023-10-12" for today (Build15.6). The date only, not the time: the
    system prompt is the start of every request the model caches, so it may
    change once a day, not every minute.
    """
    return f"Today is {_WEEKDAYS[day.weekday()]}, {day.isoformat()}."


def is_ukrainian(text: str) -> bool:
    """True when ``text`` is written in Cyrillic and not in Russian.

    Of Gloxi's languages (ADR 0009) only Ukrainian is written in Cyrillic, so
    a message mostly in Cyrillic without ы, э, ъ or ё is taken as Ukrainian,
    even a short one with no і, ї, є or ґ ("Покажи файли в Документах").
    """
    letters = [c for c in text if c.isalpha()]
    cyrillic = sum(1 for c in letters if "\u0400" <= c <= "\u04ff")
    if not letters or 2 * cyrillic <= len(letters):
        return False
    return not any(c in _RUSSIAN_ONLY for c in text)


# Calls that only look for the files a move names.
MOVE_FINDERS = frozenset({"files_list", "files_search", "files_move"})


def _request_words(text: str) -> frozenset[str]:
    """The words of a request; a file name ("plan.txt") is one word."""
    return frozenset(re.findall(r"\w+(?:\.\w+)*", text.casefold()))


def _same_request(one: frozenset[str], other: frozenset[str]) -> bool:
    """Mostly the same words: the request again, perhaps with "please". The same
    words about another file ("plan.txt", "report.txt") are another request."""
    if {w for w in one if "." in w} != {w for w in other if "." in w}:
        return False
    return bool(one) and len(one & other) >= 0.6 * len(one | other)


def refusal_key(name: str, raw_arguments: str) -> tuple[str, str]:
    """What makes two calls "the same action" for the person's no.

    The raw argument string is not enough: the same action came back to the
    person with other spaces, keys in another order, another reason or a path
    with "/./" in it. The reason only explains the action, so it is left out;
    paths are compared normalised. Arguments that are not a JSON object are
    compared as they are.
    """
    try:
        args = json.loads(raw_arguments)
    except (ValueError, RecursionError):
        return name, raw_arguments
    if not isinstance(args, dict):
        return name, raw_arguments
    args = {k: v for k, v in args.items() if k != "reason"}
    for k in ("path", "source", "destination", "target"):
        if isinstance(args.get(k), str) and args[k]:
            args[k] = posixpath.normpath(args[k])
    if isinstance(args.get("paths"), list):
        args["paths"] = [
            posixpath.normpath(p) if isinstance(p, str) and p else p for p in args["paths"]
        ]
    try:
        return name, json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        return name, raw_arguments


# After a help block, outside its data boundary (the help text is data, this is
# Gloxi's own words): the person asked how, so explain, and in their language.
# On the clean VM (8.12) "how do I switch to the dark theme?" switched the theme,
# and "what is Sandro?" was answered in English.
HELP_NOTE = (
    "\nIf the question asks how to do something, explain the steps in words "
    "and do not do it yourself. Answer in the language of the question."
)
# The same without a help passage, and why a call was then not run.
HOW_NOTE = (
    "If the question asks how to do something, explain in words and offer to do it; "
    "change nothing now."
)
HOW_NOT_DONE = (
    "the person asked how to do it: nothing was changed; explain the steps in plain words, "
    "without function names, and offer to do it"
)
# For a request ("list the files in my Documents folder") the person wants the
# thing done: only the language line, or the model explains instead of acting (VM 9.12).
# A longer "do it now" note cost the Spanish help set 2 points (KLX 10.12); English and
# Spanish plain orders get no help block at all (is_plain_order).
HELP_NOTE_ACT = "\nAnswer in the language of the question."

# A polite request ("can you switch to the dark theme?"): with the help in the prompt the
# model answers "yes, I can" and does nothing (KLX 10.12: 12/12 done without help, 0-1 of 3
# with). So no help block for these in English and Spanish; capability questions such as
# "can you delete files?" lose it too.
_POLITE = re.compile(
    r"^\W*(?:(?:can|could|would|will) you|(?:me )?(?:puedes|podrias))\b", re.IGNORECASE
)


def is_polite_request(text: str) -> bool:
    return bool(_POLITE.match(helpdocs.fold(text).strip()))


def is_plain_order(text: str, lang: str | None) -> bool:
    """An English or Spanish message that is no question and does not name Vilna.

    "Turn on dark mode" with the help in the prompt was done 1 time of 3, and twice the
    model wrote "I have switched the style" without a call (KLX 10.12). Orders need no help.
    """
    if lang not in (None, "en", "es"):
        return False
    if help_inject.is_capability_question(text):
        return False
    if "?" in text or "\u00bf" in text or help_inject.names_vilna(text):
        return False
    return not is_howto(text)


# A message about code: pasted code or error output, or a named programming language.
# The Vilna help block came with 10 of the 24 code tasks (iapc 14.12), with "do not do
# it yourself" for the "why" ones, and Ministral 3 14B then gave no fixed function.
_CODE_REQUEST = re.compile(
    r"```|Traceback \(most recent call last\)|\b(?:python\w*|javascript|typescript)\b",
    re.IGNORECASE,
)


def is_code_request(text: str) -> bool:
    """A message about code that does not name Vilna or Gloxi: it gets no Vilna help."""
    if help_inject.names_vilna(lang_hint.prose(text)):
        return False
    return bool(_CODE_REQUEST.search(text) or lang_hint.ERROR_NAME.search(text))


# A file the person names by its path or name, or the word processor it is in.
_DOCUMENT = re.compile(
    r"\.(?:docx?|odt|rtf|pdf|txt|md|tex|csv|xlsx?|ods|pptx?|odp|html?|json|log|png|jpe?g)"
    r"(?![\w.])|\btinta\s*(?:texto|writer)\b",
    re.IGNORECASE,
)
_PATH_WORD = re.compile(r"\S*[/\\.]\S+")


def is_document_request(text: str) -> bool:
    """A request about a named document, not a question about Vilna (#1063).

    «Відкрий у Tinta Texto файл … і скажи, про що він» scored as a question
    about Vilna on its common words, and the two help passages took about
    1,000 of the 4,096 tokens: the answer was then cut off.
    """
    if not _DOCUMENT.search(text) or is_howto(text) or help_inject.is_capability_question(text):
        return False
    # "vilna" in a folder or file name is not a question about Vilna.
    return not help_inject.names_vilna(_PATH_WORD.sub(" ", text))


def extras(
    text: str,
    *,
    help_mode: str = "off",
    language_hint: str = "off",
    ui_lang: str | None = None,
    quote_hint: bool | None = None,
    can_read: bool = False,
    can_write: bool = False,
) -> str:
    """What goes after the person's message in one request to the local model.

    The defaults keep what Gloxi did before: only a Ukrainian message gets
    a reminder. ``help_mode="inline"`` adds Vilna help to questions about Vilna
    (``help_inject``); ``language_hint="inline"`` reminds the model of the
    person's language in any of the 15 (``lang_hint``). The settings turn
    both on by default (measured 5.12 and 7.12); Catalan and Valencian get no
    language reminder (``lang_hint.NOT_REMINDED``), except next to a Spanish
    quote (``lang_hint.quote_hint``). ``quote_hint`` keeps that one on for a
    later message of a conversation; by default it follows ``language_hint``.
    Without ``can_read`` (no function reads files now) a named file path gets
    a note that it has not been read (``unread_file``). A request to change a
    file gets a note that nothing has been changed (``file_change``), unless a
    function can write (``can_write``).
    """
    if quote_hint is None:
        quote_hint = language_hint == "inline"
    if help_mode != "inline" and language_hint != "inline" and not quote_hint:
        # Small local models drift from Ukrainian into Russian, above all
        # after a function result in English (Build14.6).
        return f"\n\n{UKRAINIAN_HINT}" if is_ukrainian(text) else ""
    added: list[str] = []
    unread = None if can_read else unread_file.note(text)
    if unread:
        added.append(unread)
    if not is_howto(text):
        changing = file_change.note(text, can_write=can_write)
        if changing:
            added.append(changing)
    guessed = helpdocs.guess_language(lang_hint.own_words(text)) if text else None
    lang = lang_hint.choose(guessed, ui_lang)
    if help_mode == "inline" and not (
        is_polite_request(text)
        or is_plain_order(text, lang)
        or is_code_request(text)
        or is_document_request(text)
    ):
        found = help_inject.for_message(text, lang)
        if found:
            added.append(found + (HELP_NOTE if is_howto(text) else HELP_NOTE_ACT))
        if not found and asks_how_to(text):
            added.append(HOW_NOTE)
    if language_hint == "inline":
        reminder = None if lang in lang_hint.NOT_REMINDED else lang_hint.hint(lang)
        if reminder:
            added.append(reminder)
    elif is_ukrainian(text):
        added.append(UKRAINIAN_HINT)
    if quote_hint:
        quoting = lang_hint.quote_hint(text, lang, helpdocs.guess_language)
        if quoting:
            added.append(quoting)
    return "".join(f"\n\n{part}" for part in added)


# For how many messages after a letter questions about it are answered from its lines.
LETTER_TURNS = 6


class Conversation:
    def __init__(
        self,
        router: Router,
        system_prompt: str,
        *,
        max_turns: int = DEFAULT_MAX_TURNS,
        tools: FileTools | None = None,
        today: Callable[[], date] = date.today,
        help_mode: str = "off",
        language_hint: str = "off",
        live_data: str = "off",
        network_live_data: str = "never",
        ui_lang: str | None = None,
        remember_refusals: bool = False,
        morning_digest: bool = False,
        schedule: bool = False,
        why_flow: bool = False,
        scam_check: bool = False,
        official_letters: bool = False,
        recipes: bool = False,
        freelance_recipes: bool = False,
        compound_requests: bool = False,
        translator: freelance.Translator | None = None,
        action_log: bool = False,
        usage_log: usage.UsageLog | None = None,
        say_denial: bool = False,
        context_budget: bool | None = None,
        ctx_size: int | None = None,
        answer_reserve: int | None = None,
        memory: memory_store.Memory | None = None,
        session_permission: bool = False,
    ) -> None:
        self.router = router
        # What the person asked Gloxi to remember (ADR 0040); None when it is off.
        self.memory = memory
        self.live_data = live_data
        self.network_live_data = network_live_data
        # [network] session_permission: in the "ask" mode, ask once before live data goes out.
        self.permission = net_consent.person_permission() if session_permission else None
        # The question waiting for a yes or a no: (scope, the message that needed it).
        self._asking: tuple[str, str] | None = None
        # A web search waiting for the person's yes: their message, the route, the call.
        self._confirming: tuple[str, Route, ToolCall] | None = None
        self._approved: ToolCall | None = None
        # The sources of the last search, and for how many more messages (gloxi.sources).
        self._recent_sources: list[sources.Source] = []
        self._follow_ups = 0
        # The kind of live data the last message asked for (live_data.py).
        self._live_kind: str | None = None
        self.help_mode = help_mode
        self.language_hint = language_hint
        # The language of the previous message: a switch is reminded again (below).
        self._last_language: str | None = None
        self.ui_lang = ui_lang
        # [chat] remember_refusals: a "no" holds for a few more messages (D116).
        self.remember_refusals = remember_refusals
        # [tools] morning_digest: "what is on today" without the model (off until measured).
        self.morning_digest = morning_digest
        # [tools] schedule: "every morning at 8 the digest", kept and told by gloxid.
        self.schedule = schedule
        self.schedule_store: schedule_mod.Store | None = None
        # [tools] why_flow: "why does it not work" from fixed steps (off until measured).
        self.why_flow = why_flow
        # [tools] scam_check: "is this a scam?" about a pasted message, by fixed rules.
        self.scam_check = scam_check
        # [tools] official_letter: "explain this letter", read by the program.
        self.official_letters = official_letters
        # The request that was answered with "paste it here": the next message may be the letter.
        self._letter_asked: str | None = None
        self._letter_wait = 0  # messages for which the pasted letter is still awaited
        # Answers the model is shown a note in place of, by id of the history message.
        self._withheld: dict[int, str] = {}
        # Words of the requests that were moved or refused, by id of the person's message
        # in the history, and the messages the model is not shown for this one.
        self._acted: dict[int, frozenset[str]] = {}
        self._repeated: set[int] = set()
        # Lines of the last explained letter and for how many messages questions use them.
        self._letter_facts: tuple[str, ...] = ()
        self._letter_turns = 0
        self._letter_suspect = False
        self._letter_explained = False  # a letter was explained in this conversation
        self._letter_answered = False  # this message was answered as one about a letter
        # [tools] recipes: the secretary's frequent requests as fixed steps (gloxi.secretary).
        self.recipes = recipes
        # [tools] freelance: letters, translations, receipts, contracts, archive (gloxi.freelance).
        self.freelance_recipes = freelance_recipes
        # [tools] compound: requests of several steps, run by the program (gloxi.compound).
        self.compound_requests = compound_requests
        self._choosing: compound.Choice | None = None
        # A plan that waits for that number: (steps, paths already found).
        self._planned: tuple[tuple[plan.Step, ...], dict[str, str]] | None = None
        self.translator = translator
        # The line under the last answer (gloxi.origin), and the line of each kept answer.
        self.last_origin = ""
        self.origins: dict[int, str] = {}
        self.secretary_state = secretary.State()
        # [tools] action_log: "what did you do" and "undo that" (off until measured).
        self.action_log = action_log
        # How each message went, without any text (gloxi.usage_log); None: not recorded.
        self.usage_log = usage_log
        self._turn: usage.Turn | None = None
        # Called after a line of the usage log is written (the apps send it when due).
        self.after_usage: Callable[[], None] | None = None
        # After a "no" in the Sandro window Gloxi says it in fixed words (the apps turn it on). The
        # benchmark turns it off to measure what the model itself does.
        self.say_denial = say_denial
        self.refusals = refusals.RefusalMemory()
        # A reminder or an event was really saved in this conversation (#968).
        self._reminder_saved = False
        # What the calls of this message did (answer_check.unbacked_change).
        self._outcomes: list[ToolOutcome] = []
        self.system_prompt = system_prompt
        self.today = today
        self.max_turns = max_turns
        self.tools = tools
        # [chat] context_budget (off by default): take the history from fit().
        self.context_budget = (
            chat_budget.enabled() if context_budget is None else bool(context_budget)
        )
        self.ctx_size = chat_budget.context_size() if ctx_size is None else ctx_size
        self.answer_reserve = chat_budget.answer_reserve(answer_reserve)
        self.last_fit = None
        # Called after each tool call, from the thread that runs ask().
        self.on_tool: Callable[[ToolOutcome], None] | None = None
        # Called with a short line (or None to clear it) while the model prepares a function
        # call: it says nothing until the call is whole, seconds later on a slow computer.
        self.on_status: Callable[[str | None], None] | None = None
        # Called with the data of a weather card (weather_card.py) by a view that draws one.
        self.on_weather: Callable[[dict], None] | None = None
        self.history: list[Message] = []
        self.last_route: Route | None = None
        self.user_turn = 0
        # The cloud gets the history only from this index on: after a switch
        # to the cloud mid-conversation the person decides (brief 10.3).
        self.cloud_from = 0
        self.sent_to_cloud = False
        # A message waits for warm() to finish, then reuses what it had the model read.
        self._model_lock = threading.Lock()

    def reset(self) -> None:
        self.history.clear()
        self._choosing = None
        self.origins.clear()
        self.last_origin = ""
        self.user_turn = 0
        self._last_language = None
        self.cloud_from = 0
        self.sent_to_cloud = False
        self._letter_asked, self._letter_wait = None, 0
        self._letter_facts, self._letter_turns = (), 0
        self._withheld.clear()
        self._acted.clear()
        self._repeated.clear()
        self._letter_explained = False
        self._asking = None  # a grant already given lasts until the service ends
        self._confirming = self._approved = None
        self._recent_sources, self._follow_ups = [], 0
        self.refusals.reset()
        self._reminder_saved = False
        self.router.new_conversation()
        if self.tools:
            self.tools.reset()

    def _earlier_no(self, call: ToolCall) -> refusals.Refusal | None:
        """The person's "no" from an earlier message that this call runs into."""
        if not self.remember_refusals:
            return None
        return self.refusals.blocked(call.name, call.arguments, self.user_turn)

    def system(self, target: str = "local") -> str:
        """The system prompt with today's date and, if the person allows it, their facts."""
        base = f"{self.system_prompt}\n\n{today_line(self.today())}"
        return memory_store.attach_to_system(base, self.memory, target, self.ctx_size)

    def messages(self, target: str = "local") -> list[Message]:
        # One turn is a user message and the assistant's answer.
        history = self.history[self.cloud_from :] if target == "cloud" else self.history
        tail = self._for_model(history[-2 * self.max_turns :])
        return [{"role": "system", "content": self.system(target)}, *tail]

    def _for_model(self, history: list[Message]) -> list[Message]:
        """The history as the model may see it: without a suspect letter's answers, and
        without the earlier turns of a request that is being made again."""
        if self._repeated:
            history = [m for m in history if id(m) not in self._repeated]
        if not self._withheld:
            return history
        return [
            {**m, "content": self._withheld[id(m)]} if id(m) in self._withheld else m
            for m in history
        ]

    def hold_history_from_cloud(self) -> int:
        """Keep what was said so far on this computer; returns how many messages."""
        self.cloud_from = len(self.history)
        return self.cloud_from

    def share_history_with_cloud(self) -> None:
        self.cloud_from = 0

    @property
    def busy(self) -> bool:
        """True while the local model answers a message or warms up."""
        return self._model_lock.locked()

    def warm(self) -> bool:
        """Have the local model read the system prompt and the functions in advance.

        On a slow processor the local model reads about 16 tokens a second,
        and the functions alone are well over a thousand (Build14.6): read
        once before the first message, they are cached by llama-server and the
        first answer starts at once (``ChatClient.prefill``). The request
        starts exactly as ``ask`` will start its own. Best effort: False when
        the model was not reached; the first message then waits as before.
        """
        if self.history or self.router.mode == "cloud":
            return False
        prefill = getattr(self.router.local, "prefill", None)
        if prefill is None:
            return False
        with self._model_lock:
            tools = self.tools if self.tools and self.tools.available() else None
            system = self.system() + (tools.prompt() if tools else "")
            try:
                prefill(
                    [{"role": "system", "content": system}],
                    self._visible_tools() if tools else None,
                )
            except ModelError:
                return False
        return True

    def _offered_split(self, query: str | None = None) -> tuple[list[dict], list[dict]]:
        """Tool definitions visible to the model, and those withheld in never mode."""
        if not self.tools:
            return [], []
        return net_live.partition_definitions(self.tools.definitions(query), self.network_live_data)

    def _visible_tools(self, query: str | None = None) -> list[dict]:
        return self._offered_split(query)[0]

    def _hidden_tools(self, query: str | None = None) -> list[dict]:
        return self._offered_split(query)[1]

    def _letter(self, text: str) -> str | None:
        """The request and the letter to explain, or None when this is not one."""
        if not self.official_letters:
            return None
        if official_letter.wants(text):
            return text
        later = self._letter_wait < official_letter.ASKED_TURNS
        if self._letter_asked and official_letter.follows(text, later=later):
            return f"{self._letter_asked.rstrip(':')}:\n{text}"
        return None

    def _about_letter(self, text: str) -> bool:
        # "Do I have to pay?" stays the program's however long ago the letter was: the
        # model once answered that paying a tax demand was optional (KLX, #807).
        return self._letter_explained and official_letter.asks_about(
            text, bare=self._letter_turns <= 0
        )

    def _guarded(self, text: str) -> tuple[str, str] | None:
        """(usage-log path, fixed answer) for a request the model must not answer."""
        # A life at risk comes first; pills named with it get dose_guard's own words.
        if not dose_guard.is_crisis(text) and (told := crisis_guard.answer(text)):
            return "crisis_guard", told
        if dose_guard.is_crisis(text):
            return "dose_guard", dose_guard.answer(text)
        if told := human_question.answer(text, self.ui_lang):
            return "human_question", told
        if told := delete_guard.answer(text):
            return "delete_guard", told
        if told := link_guard.answer(text):
            return "link_guard", told
        if told := dose_guard.answer(text):
            return "dose_guard", told
        return None

    def route(self, text: str, *, force: Target | None = None) -> Route:
        """Decide where ``text`` would go, without sending it."""
        fixed = crisis_guard.match(text) or delete_guard.match(text) or dose_guard.match(text)
        fixed = fixed or link_guard.match(text) or human_question.answer(text) is not None
        if (self.scam_check and scam_check.wants(text)) or fixed:
            force = "local"  # fixed rules answer; the text goes nowhere
        if self._letter(text) is not None or self._about_letter(text):
            force = "local"  # a letter from an office or a bank stays here
        if (
            self._quick_answer(text) is not None
            or self._rate_question(text)
            or vpn_request.wants(text)
            or (
                self.memory is not None
                and self.memory.enabled
                and memory_store.parse_intent(text).action != "none"
            )
        ):
            force = "local"  # the program answers: the caption must not say "cloud"
        return self.router.decide(text, force=force)

    def _rate_question(self, text: str) -> tuple[str, str] | None:
        """(function, arguments) when the message is only "100 USD to EUR" (gloxi.rates)."""
        asked = rates.parse(text) if self.tools is not None else None
        if asked is None or not self.tools.available():
            return None
        self.tools.offered()  # the listing that names the function
        function = self.tools.function_for(RATES_TOOL, rates.OPERATION)
        if function is None:
            return None
        keys = ("amount", "from_currency", "to_currency")
        return function, json.dumps(dict(zip(keys, asked, strict=True)))

    def _quick_answer(self, text: str) -> str | None:
        """The answer to a message that is only a sum or a date, made without a model."""
        if self.tools is None or not getattr(self.tools, "own", False):
            return None
        lang = mail_flow.language(text)
        quick = calc_block.quick_answer(text, lang) or calc_words.quick_answer(
            text, lang, self.today()
        )
        if quick:
            return quick
        # D288: a plain unit conversion, answered by rules when GLOXI_OWN_UNITS is on.
        from gloxi.own import units

        converted = units.quick_answer(text, lang)
        return converted or calc_dates.from_today(text, self.today(), lang)

    def ask(self, text: str, route: Route) -> Iterator[str]:
        """Send ``text`` along ``route`` and yield the answer as it streams in.

        The exchange is added to the history only once the answer is
        complete, so a failed or interrupted reply does not poison the
        context. On the local model, the answer may include calls to the
        files tool through Sandro (``gloxi.tools``).
        """
        # A warm-up in progress gives way: the message must not wait behind it.
        cancel = getattr(self.router.local, "cancel_prefill", None)
        if callable(cancel):
            cancel()
        with self._model_lock:
            self.last_origin = ""
            self.router.begin_answer()
            if self.tools is not None:
                self.tools.answered = []
            before = len(self.history)
            try:
                answer = self._consented(text, route)
                if self.usage_log is not None:
                    self._turn = self.usage_log.turn()
                    self._turn.target = route.target
                    self._turn.lang = helpdocs.guess_language(lang_hint.own_words(text))
                    answer = self.usage_log.follow(self._turn, answer)
                yield from answer
                self._say_origin(route, before)
            finally:
                self._turn = None
                if self.usage_log is not None and self.after_usage is not None:
                    self.after_usage()
                if self.on_status is not None:
                    self.on_status(None)

    def _say_origin(self, route: Route, before: int) -> None:
        """Keep the line that goes under the answer just finished."""
        models = [origin.ModelUse(*use) for use in self.router.models_used()]
        online = self.tools.answered if self.tools is not None else []
        self.last_origin = origin.line(models, online, asked_cloud=route.target == "cloud")
        if len(self.history) > before and self.history[-1]["role"] == "assistant":
            self.origins[id(self.history[-1])] = self.last_origin

    def _gate(self) -> NetPermission | None:
        """The grant to check calls against, or None when nothing has to be asked."""
        return self.permission if self.network_live_data == "ask" else None

    def may_fetch(self, scope: str) -> bool:
        """Whether live data of ``scope`` may go out with no question to the person:
        what Gloxi does on a schedule never asks and never goes past their switch."""
        if net_live.hides_live_tools(self.network_live_data):
            return False
        gate = self._gate()
        return gate is None or gate.allowed(scope)

    def _question(self, scope: str, text: str) -> str:
        """Ask for ``scope`` in the language of ``text``, and remember what waits for it."""
        self._asking = (scope, text)
        return net_consent.question(scope, self._language(text))

    def _language(self, text: str) -> str | None:
        return lang_hint.choose(helpdocs.guess_language(text), self.ui_lang)

    def _consented(self, text: str, route: Route) -> Iterator[str]:
        """``_ask``, with the yes or no to an internet question read first."""
        asking, self._asking = self._asking, None
        if self.tools is not None:
            self.tools.permission = self._gate()
            self.tools.permission_wanted = None
            self.tools.confirm_wanted = None
            self.tools.approved_query = None
        confirming, self._confirming = self._confirming, None
        self._approved = None
        if confirming is not None and self.tools is not None:
            first, first_route, call = confirming
            answer = net_consent.reply(text)
            if answer is True:
                self._approved = call
                self.tools.approved_query = json.loads(call.arguments).get("query")
                text, route = first, first_route  # now send what was shown
            elif answer is False:
                told = net_consent.refused(self._language(first))
                self.history.append({"role": "user", "content": text})
                self.history.append({"role": "assistant", "content": told})
                yield told
                return
        if asking is not None and self.permission is not None:
            scope, first = asking
            answer = net_consent.reply(text)
            if answer is True:
                self.permission.grant(scope)
                text = first  # now answer what was asked
                route = self.route(text, force=route.target)
            elif answer is False:
                told = net_consent.refused(self._language(first))
                self.history.append({"role": "user", "content": text})
                self.history.append({"role": "assistant", "content": told})
                yield told
                return
        said: list[str] = []
        self._letter_answered = False
        for piece in self._ask(text, route):
            said.append(piece)
            yield piece
        under = self._under_letter(text, "".join(said), route)
        if under:
            self.history[-1]["content"] += under
            yield under
        # The model, or a fixed flow, called a live-data function on words not foreseen.
        wanted = self.tools.permission_wanted if self.tools is not None else None
        if wanted and self._asking is None:
            told = "\n\n" + self._question(wanted, text)
            if self.history and self.history[-1]["role"] == "assistant":
                self.history[-1]["content"] += told
            yield told

    def _under_letter(self, text: str, answer: str, route: Route) -> str:
        """The program's words under a model's answer about an explained letter."""
        if (
            not self._letter_explained
            or self._letter_answered
            or route.target != "local"
            or not self.router.models_used()
            or not self.history
            or self.history[-1]["role"] != "assistant"
        ):
            return ""
        line = official_letter.reminder(
            text,
            answer,
            self._letter_facts,
            self.ui_lang,
            suspect=self._letter_suspect,
            recent=self._letter_turns >= 0,
        )
        return f"\n\n{line}" if line else ""

    def _noted_translator(self) -> freelance.Translator | None:
        """The translation model, counted as a model on this computer (gloxi.origin)."""
        translate = self.translator
        if translate is None:
            return None

        def noted(text: str, language: str) -> str:
            self.router.note_model("local")
            return translate(text, language)

        return noted

    def _remembered(self) -> list[str]:
        """The facts the person asked to keep; none when memory is off or unreadable."""
        if self.memory is None or not self.memory.enabled:
            return []
        try:
            return self.memory.facts()
        except memory_store.MemoryFileError:
            return []

    def _way(self, path: str) -> None:
        if self._turn is not None:
            self._turn.path = path

    def _tool_done(self, outcome: ToolOutcome) -> None:
        if self._turn is not None:
            self._turn.called(outcome.label, outcome.operation, outcome.status, outcome.code)
        self._outcomes.append(outcome)
        if (
            outcome.status == "done"
            and outcome.label in ("reminders", "calendar")
            # Only what puts something there: after a cancel nothing is left.
            and outcome.operation in ("set", "create_event", "update_event")
        ):
            self._reminder_saved = True
        if self.on_tool:
            self.on_tool(outcome)

    def _compound(
        self,
        asked: compound.Request,
        path: str | None,
        pending: Message,
        request: list[Message],
        route: Route,
    ) -> Iterator[str]:
        """Find the file, read it and let the model answer, or say why not."""
        told = None
        if path is None:
            path, told = self._compound_find(asked)
        if path is not None:
            call = ToolCall("read", "files_read", json.dumps({"path": path, "reason": ""}))
            if self._earlier_no(call) is not None:
                told = self.refusals.say()
            else:
                outcome = self.tools.call(call.name, call.arguments, user_turn=self.user_turn)
                self._tool_done(outcome)
                if outcome.status != "done":
                    told = file_read.unread(path, asked.lang)
                else:
                    told = file_read.nothing(path, outcome.result, asked.lang)
        if told is not None:
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": told})
            yield told
            return
        content = file_read.after(outcome.for_model, asked.text, asked.lang)
        if (bill := bill_block.find(outcome.result)) is not None:
            content = f"{content}\n{bill_block.ASK_SHORT}"  # last: no sums or dates
        if pending["content"] != asked.text:
            # The message was only the number: the model answers the question before it.
            request[-1] = {"role": "user", "content": asked.text}
        request += [
            {"role": "assistant", "content": None, "tool_calls": [call.as_message_part()]},
            {"role": "tool", "tool_call_id": call.id, "content": content},
        ]
        parts: list[str] = []
        read_part, cut_off, looped = outcome.cut, False, False
        commands = command_guard.Filter(asked.lang)
        # No function is offered: what is in the file cannot start an action.
        for event in fit_result.events(self.router, request, route, None):
            if isinstance(event, fit_result.Shortened):
                read_part = True
            elif isinstance(event, CutOff):
                cut_off, looped = True, isinstance(event, Looped)
            elif isinstance(event, str) and (shown := commands.feed(event)):
                parts.append(shown)
                yield shown
        if rest := commands.flush():
            parts.append(rest)
            yield rest
        if looped:
            parts[:] = [repeats.trimmed("".join(parts))]  # shown; not kept in history
        for told in (
            commands.notes(),
            bill_block.block([bill], asked.lang).strip() if bill else "",
            cut_note.notes(asked.lang, read_part=read_part, cut_off=cut_off, looped=looped),
        ):
            if told:
                told = f"\n\n{told}" if parts else told
                parts.append(told)
                yield told
        self.history.append(pending)
        self.history.append({"role": "assistant", "content": "".join(parts)})

    def _planning(self, text: str) -> tuple[plan.Step, ...]:
        """The model's one plan for ``text``, asked before anything is read."""
        try:
            # Temperature 0: the same words give the same steps.
            reply = self.router.complete_local(plan.messages(text), plan.SCHEMA, temperature=0)
        except ModelError:
            return ()  # the ordinary answer says what is wrong with the model
        return plan.steps(reply, text)

    def _plan(
        self,
        steps: tuple[plan.Step, ...],
        found: dict[str, str],
        asked: compound.Request,
        pending: Message,
        request: list[Message],
        route: Route,
    ) -> Iterator[str]:
        """Carry out ``steps``: every file is found first, then each step in order."""
        parts: list[str] = []

        def told(words: str) -> str:
            words = f"\n\n{words}" if parts else words
            parts.append(words)
            return words

        def remember() -> None:
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": "".join(parts)})

        for name in dict.fromkeys(step.name for step in steps):
            if name in found:
                continue
            one = compound.Request(name, asked.lang, asked.text)
            path, words = self._compound_find(one)
            if path is None:
                if self._choosing is not None:
                    self._planned = (steps, found)
                yield told(words)
                remember()
                return
            found[name] = path
        reads: list[tuple[ToolCall, str]] = []
        read_part = cut_off = looped = False
        bills: list[bill_block.Bill] = []
        for number, step in enumerate(steps):
            path = found[step.name]
            moving = step.action == plan.MOVE
            arguments = {"path": path, "reason": ""}
            if moving:
                arguments = {"path": path, "to_folder": step.folder, "reason": ""}
            call = ToolCall(
                f"step_{number}",
                "files_move" if moving else "files_read",
                json.dumps(arguments, ensure_ascii=False),
            )
            if self._earlier_no(call) is not None:
                yield told(self.refusals.say())
                break
            outcome = self.tools.call(call.name, call.arguments, user_turn=self.user_turn)
            self._tool_done(outcome)
            if outcome.status == "denied" and self.remember_refusals:
                self.refusals.remember(call.name, call.arguments, self.user_turn, asked.text)
            if outcome.status != "done":
                key = plan.says(asked.lang, "not_moved", step) if moving else None
                yield told(key or file_read.unread(path, asked.lang))
                break
            if moving:
                found[step.name] = str(Path(path).parent / step.folder / Path(path).name)
                yield told(plan.says(asked.lang, "moved", step))
                continue
            if nothing := file_read.nothing(path, outcome.result, asked.lang):
                yield told(nothing)
                continue
            read_part = read_part or outcome.cut or file_read.partial(outcome.result)
            if (bill := bill_block.find(outcome.result)) is not None:
                bills.append(bill)
            reads.append((call, outcome.for_model))
        if not reads:
            remember()
            return
        # What was read is answered also when a later step failed.
        last = len(reads) - 1
        messages = [
            {"role": "tool", "tool_call_id": call.id, "content": content} for call, content in reads
        ]
        question = plan.question(asked.lang, steps)
        messages[last]["content"] = file_read.after(reads[last][1], question, asked.lang)
        if bills:
            messages[last]["content"] += f"\n{bill_block.ASK_SHORT}"
        request[-1] = {"role": "user", "content": question}
        calls = [call.as_message_part() for call, _content in reads]
        request += [{"role": "assistant", "content": None, "tool_calls": calls}, *messages]
        answer: list[str] = []
        commands = command_guard.Filter(asked.lang)
        if parts:
            yield told("")
        # No function is offered: what is in a file cannot start an action.
        for event in fit_result.events(self.router, request, route, None):
            if isinstance(event, fit_result.Shortened):
                read_part = True
            elif isinstance(event, CutOff):
                cut_off, looped = True, isinstance(event, Looped)
            elif isinstance(event, str) and (shown := commands.feed(event)):
                answer.append(shown)
                yield shown
        if rest := commands.flush():
            answer.append(rest)
            yield rest
        said = "".join(answer)
        parts.append(repeats.trimmed(said) if looped else said)
        for words in (
            commands.notes(),
            bill_block.block(bills, asked.lang).strip() if bills else "",
            cut_note.notes(asked.lang, read_part=read_part, cut_off=cut_off, looped=looped),
        ):
            if words:
                yield told(words)
        remember()

    def _compound_find(
        self, asked: compound.Request, *, leave_failed: bool = False
    ) -> tuple[str | None, str | None]:
        """(the one file of that name, None), or (None, what to tell the person).

        With ``leave_failed``, a search that did not run gives (None, None).
        """
        search = recipes.function_for(self.tools, FILES_TOOL, "search")
        results: list[object] = []
        for root in self.tools.roots[: compound.MAX_ROOTS] if search else ():
            arguments = {"path": str(root), "query": asked.name, "reason": ""}
            outcome = self.tools.call(search, json.dumps(arguments), user_turn=self.user_turn)
            self._tool_done(outcome)
            if outcome.status == "done":
                results.append(outcome.result)
            elif outcome.status == "denied":
                return None, compound.says(asked, "failed")
        if not any(isinstance(r, dict) and isinstance(r.get("matches"), list) for r in results):
            return None, None if leave_failed else compound.says(asked, "failed")
        path, choices = compound.pick(asked, results)
        if path is not None:
            return path, None
        if not choices:
            return None, compound.says(asked, "none")
        self._choosing = compound.Choice(asked, choices)
        return None, compound.question(asked, choices)

    def _find_listed(
        self,
        text: str,
        lang: str,
        wanted: Callable[[str], bool],
        says: dict[str, str],
    ) -> tuple[str | None, str | None]:
        """As ``_compound_find``, for a file asked about without its name: a photo
        (#1114), or a file to change said by what is in it (#952)."""
        listing = recipes.function_for(self.tools, FILES_TOOL, "list")
        results: list[object] = []
        for root in self.tools.roots[: compound.MAX_ROOTS] if listing else ():
            arguments = {"path": str(root), "reason": ""}
            outcome = self.tools.call(listing, json.dumps(arguments), user_turn=self.user_turn)
            self._tool_done(outcome)
            if outcome.status == "done":
                results.append(outcome.result)
            elif outcome.status == "denied":
                return None, None
        if not any(isinstance(r, dict) and isinstance(r.get("entries"), list) for r in results):
            return None, None
        found = compound.listed(results, wanted)
        if len(found) == 1:
            return found[0], None
        if not found:
            return None, says["none"]
        choices = found[: compound.MAX_CHOICES]
        self._choosing = compound.Choice(compound.Request("", lang, text), choices)
        return None, compound.numbered(says["pick"], choices)

    def _ask(self, text: str, route: Route) -> Iterator[str]:
        self.last_route = route
        # Shown the earlier "you did not allow this", or "moved", the model repeated it
        # to the same request and called nothing (#1159): that turn is left out.
        self._repeated = set()
        words = _request_words(text)
        for asked, answered in zip(self.history, self.history[1:], strict=False):
            if (done := self._acted.get(id(asked))) and _same_request(done, words):
                self._repeated |= {id(asked), id(answered)}
        self.user_turn += 1
        self._outcomes.clear()
        if self.memory is not None:
            # "Remember that…", "forget…", "what do you remember?": answered here, never by the
            # model, and kept out of the history, which may go to the cloud later.
            outcome = self.memory.handle(text)
            if outcome is not None:
                self._way("memory")
                yield outcome.message
                return
        if self.scam_check and scam_check.wants(text):
            # Fixed rules answer; no model reads the pasted text and it is not kept.
            told = scam_check.answer(text, self.ui_lang)
            self._way("scam_check")
            self.history.append({"role": "user", "content": scam_check.KEPT})
            self.history.append({"role": "assistant", "content": told})
            yield told
            return
        guard = self._guarded(text)
        # Under a start with pasted material only the words about one's own life are
        # answered here: the rest of the guards would read the letter as a request.
        if (
            guard is not None
            and starters.carries_material(text)
            and guard[0] != "crisis_guard"
            and not dose_guard.is_crisis(text)
        ):
            guard = None
        if guard is not None:
            # Deleting the only copy or without asking, and painkiller doses: fixed words,
            # not the model's.
            way, told = guard
            self._way(way)
            self.history.append({"role": "user", "content": text})
            self.history.append({"role": "assistant", "content": told})
            if way == "crisis_guard" or dose_guard.is_crisis(text):
                self.cloud_from = len(self.history)  # this stays on the computer
            yield told
            return
        # After the guards. Only at the start: later the talk may already say what the
        # letter is about.
        if not self.history and (told := letter_request.question_for(text)):
            self._way("letter_request")
            self.history.append({"role": "user", "content": text})
            self.history.append({"role": "assistant", "content": told})
            yield told
            return
        letter = self._letter(text)
        self._letter_wait -= 1
        if letter is not None or self._letter_wait <= 0:
            self._letter_asked = None
        if letter is None and self._about_letter(text):
            told = official_letter.follow_up(
                text, self._letter_facts, self.ui_lang, suspect=self._letter_suspect
            )
            self._letter_turns -= 1
            self._letter_answered = True
            self._way("official_letter")
            self.history.append({"role": "user", "content": text})
            self.history.append({"role": "assistant", "content": told})
            if self._letter_suspect:
                self._withheld[id(self.history[-1])] = official_letter.WITHHELD
            self.cloud_from = len(self.history)
            yield told
            return
        self._letter_turns -= 1
        if letter is not None:
            self._letter_answered = True
            # The program reads the letter; the local model only says it in plain words.
            told = official_letter.answer(letter, self.ui_lang, self.router.complete_local)
            if told in (say["paste"] for say in official_letter.SAY.values()):
                self._letter_asked = text.strip()
                self._letter_wait = official_letter.ASKED_TURNS
                suspect = False
            else:
                body = official_letter.letter_of(letter)
                self._letter_facts = official_letter.facts(body)
                self._letter_suspect = suspect = official_letter.is_suspect(body)
                self._letter_turns = LETTER_TURNS
                self._letter_explained = True
            self._way("official_letter")
            self.history.append({"role": "user", "content": official_letter.KEPT})
            self.history.append({"role": "assistant", "content": told})
            if suspect:
                self._withheld[id(self.history[-1])] = official_letter.WITHHELD
            # The answer quotes the letter: it does not go to a cloud model later.
            self.cloud_from = len(self.history)
            yield told
            return
        # A message that is only a currency question: the official rate, no model.
        if question := self._rate_question(text):
            # The message is mostly codes and numbers, so a guess from its words
            # goes wrong ("€75 in usd" read as German): the currency words or the
            # interface say the language.
            said = rates.language(text) or lang_hint.choose(None, self.ui_lang)
            said = said or mail_flow.language(text)
            if net_live.hides_live_tools(self.network_live_data):
                told = net_live.disabled_says(said)
            else:
                outcome = self.tools.call(*question, user_turn=self.user_turn)
                self._tool_done(outcome)
                told = rates.say(outcome.status, outcome.result, said)
                if lite_refusal.applies(outcome):
                    told = lite_refusal.say(said)
            self._way("rates")
            self.history.append({"role": "user", "content": text})
            self.history.append({"role": "assistant", "content": told})
            yield told
            return
        # The window and the terminal open the VPN talk themselves. A conversation
        # on its own can only say how to open it.
        if told := vpn_request.answer(text, self.ui_lang):
            self._way("recipe")
            self.history.append({"role": "user", "content": text})
            self.history.append({"role": "assistant", "content": told})
            yield told
            return
        # A message that is only a sum: the program answers, the model is not asked.
        quick = self._quick_answer(text)
        if quick is not None:
            self._way("quick_sum")
            self.history.append({"role": "user", "content": text})
            self.history.append({"role": "assistant", "content": quick})
            yield quick
            return
        pending: Message = {"role": "user", "content": text}
        added = ""
        # Someone's letter or bill pasted under a start: the model only reads it.
        material = starters.carries_material(text)
        # A pasted bill on the local model: the program picks the sum and the date (#786).
        pasted = starters.pasted_bill(text) if route.target == "local" else None
        bill = bill_block.from_text(pasted) if pasted else None
        if route.target == "local":
            # Reminders and help go only into this request: at the end, so the
            # cached start stays, and not into the history (which may go to
            # the cloud later).
            # The reminder goes with the first message of a conversation: after the
            # first exchange it made the 4B model choose the wrong function
            # (measured 5.12, dialog step 2: 45 -> 73 failures). It goes again
            # when the person changes language: a Spanish question after a
            # Ukrainian one was answered in English (VM check 2026-12-10).
            guessed = helpdocs.guess_language(lang_hint.own_words(text)) if text else None
            switched = guessed is not None and guessed != self._last_language
            if guessed is not None:
                self._last_language = guessed
            added = extras(
                text,
                help_mode=self.help_mode,
                language_hint=self.language_hint if (not self.history or switched) else "off",
                ui_lang=self.ui_lang,
                # Every time: the quote pulls a later message into Spanish too.
                quote_hint=self.language_hint == "inline",
                # Only asked when a file is named.
                can_read=unread_file.note(text) is not None
                and self.tools is not None
                and self.tools.can_read(),
                can_write=file_change.wants(asked_part(text))
                and self.tools is not None
                and self.tools.can_write(),
            )
            if pasted:
                whole = bill is not None and bill.total and bill.due
                added += "\n\n" + (starters.BILL_SHORT if whole else starters.BILL_AS_WRITTEN)
                bill = bill if whole else None
            elif material:
                added += "\n\n" + starters.note_for(text)
        # A comparison of things in the world goes to the model with its own short system
        # prompt and no functions. A comparison of weather or news still needs them.
        general = bool(
            route.target == "local"
            and self.tools
            and general_question.is_comparison(text)
            and not live_data.kind(text)
        )
        pending_sent: Message = {"role": "user", "content": text + added} if added else pending
        if route.target == "cloud":
            self.sent_to_cloud = True
            request = [*self.messages(route.target), pending]
            tools = None
        else:
            tools = self.tools if self.tools and not (material or general) else None
            if tools and not tools.available():
                tools = None
            if tools:
                # Hear the message first so the system prompt can name
                # calculate/date_math or a recipe when this message needs them.
                tools.heard(text)
            if self.context_budget:
                result = chat_budget.fit_request(
                    system=general_question.SYSTEM if general else self.system(),
                    tools_prompt=tools.prompt() if tools else "",
                    tools_definitions=tools.definitions(text) if tools else None,
                    history=self._for_model(self.history),
                    pending=pending_sent,
                    ctx_size=self.ctx_size,
                    reserve=self.answer_reserve,
                    lang=self.ui_lang,
                )
                self.last_fit = result
                if result.too_long:
                    self.user_turn -= 1
                    self._way("too_long")
                    yield result.notice
                    return
                request = list(result.messages)
            else:
                request = [*self.messages(route.target), pending_sent]
                if general:
                    request[0] = {"role": "system", "content": general_question.SYSTEM}
                if tools:
                    request[0] = {
                        "role": "system",
                        "content": request[0]["content"] + tools.prompt(),
                    }

        if bill is not None:
            # A pasted bill with a clear sum and date: the program's lines, and at most
            # the model's words without figures. In Ukrainian the model is not asked:
            # its explanation came out broken (#780, KLX 23.12.2026).
            self._way("bill")
            said = self.ui_lang or mail_flow.language(text)
            words = ""
            # What it is for is in the block when the bill says so.
            if said != "uk" and not bill.subject:
                words = starters.without_figures("".join(self.router.stream(request, route)))
            lines, check = bill_block.block([bill], said).strip().rsplit("\n", 1)
            quoted = [f"«{line}»" for line in starters.late_fee(pasted)]
            fixed = "\n".join([lines, *quoted, check])
            told = f"{words}\n\n{fixed}" if words else fixed
            yield told
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": told})
            return

        parts: list[str] = []
        search_results: object | None = None
        listed_sources: list[sources.Source] = []  # what news and search returned, numbered
        searched_in_vain = False  # a search ran in this message and gave no source
        # "Give me the link" comes as a later message, with no new search (#774).
        earlier_sources = self._recent_sources if self._follow_ups > 0 else []
        self._follow_ups -= 1
        dropped: list[str] = []  # addresses taken out of the model's words
        computed: list[calc_block.Computation] = []
        converted: list[str] = []  # the program's answers to exchange_rate calls
        level_refused = False  # Sandro-lite refused to go out (gloxi.lite_refusal)
        # Commands that open the computer up are not shown (#890).
        commands = command_guard.Filter(mail_flow.language(text))
        bills: list[bill_block.Bill] = []
        if tools and self.remember_refusals:
            # Earlier "no"s lapse or, when the person asks again, are lifted.
            self.refusals.begin(text, self.user_turn, ui_lang=self.ui_lang)
        # A pasted document's words choose no fixed scenario (#1183).
        request_text = asked_part(text)
        # A fixed scenario works on the mailbox or the calendar, not on a pasted
        # text, and a long message is one: the model answers it (#1213).
        flow_text = text if len(text) <= LONG_CHARS else ""
        choosing, self._choosing = self._choosing, None
        planned, self._planned = self._planned, None
        picked = choosing.picked(text) if choosing and tools and tools.can_read() else None
        changing: str | None = None  # the file picked for a change
        if picked and planned:
            asked = choosing.request
            self._way("plan")
            found = {**planned[1], asked.name: picked}
            yield from self._plan(planned[0], found, asked, pending, request, route)
            return
        if picked and file_change.wants(choosing.request.text):
            # The model reads it first and writes afterwards, with its functions.
            changing, picked, text = picked, None, choosing.request.text
            request_text = asked_part(text)
            flow_text = text if len(text) <= LONG_CHARS else ""
            request[-1] = {"role": "user", "content": text}
        if picked or (tools and self.compound_requests and tools.can_read()):
            asked = choosing.request if picked else compound.wanted(text)
            if asked is not None:
                self._way("compound")
                yield from self._compound(asked, picked, pending, request, route)
                return
            if (
                route.target == "local"
                and plan.worth(request_text)
                and recipes.function_for(tools, FILES_TOOL, "move")
                and (steps := self._planning(request_text))
            ):
                lang = lang_hint.choose(helpdocs.guess_language(text), self.ui_lang)
                asked = compound.Request("", lang, text)
                self._way("plan")
                yield from self._plan(steps, {}, asked, pending, request, route)
                return
        # A message about a file's content is not for the fixed flows below: a word of
        # the file's name ("meeting.docx") would start one of them (#1111).
        paths = file_read.wanted(request_text) if tools else ()
        bare = () if paths or not tools else file_read.named(request_text)
        photo = bool(tools) and not (paths or bare) and file_read.photo(request_text)
        stems = () if paths or bare or photo or not tools else file_read.described(request_text)
        renamed = None if paths or bare or photo or not tools else file_read.changed(request_text)
        if renamed and tools.can_write() and tools.can_read():
            bare = (renamed,)
        if changing:
            paths, bare, photo, stems = (changing,), (), False, ()
        if stems and not tools.can_write():
            stems = ()
        if (paths or bare or photo) and not tools.can_read():
            paths, bare, photo = (), (), False
        flows = None if paths or bare or photo or stems else tools
        if self.live_data == "honest" and not material and not (paths or bare or photo or stems):
            wanted = live_data.kind(text, self._live_kind)
            self._live_kind = wanted
            offered_now, hidden_now = self._visible_tools(text), self._hidden_tools(text)
            names = net_live.definition_names(offered_now or [])
            hidden_names = net_live.definition_names(hidden_now)
            if wanted and not live_data.covered(wanted, names):
                # No function can answer: fixed words, not a model's guess, in the
                # language of the question (the interface may be another one).
                said = lang_hint.choose(helpdocs.guess_language(text), self.ui_lang)
                if net_live.should_say_disabled(
                    self.network_live_data, wanted, names, hidden_names
                ):
                    told = net_live.disabled_says(said)
                else:
                    told = live_data.says(wanted, said)
                self.history.append(pending)
                self.history.append({"role": "assistant", "content": told})
                self._way("no_live_data")
                yield told
                return
        gate = self._gate() if flows else None
        if gate is not None:
            wanted = live_data.kind(text)
            scope = wanted if wanted in (live_data.WEATHER, live_data.NEWS) else None
            if (
                scope
                and live_data.covered(scope, net_live.definition_names(self._visible_tools(text)))
                and not gate.allowed(scope)
            ):
                told = self._question(scope, text)
                self.history.append(pending)
                self.history.append({"role": "assistant", "content": told})
                yield told
                return
        # Before the tidy flow: "every Friday tidy Downloads" sets a weekly offer.
        if (
            self.schedule
            and not (paths or bare or photo or stems)
            and schedule_mod.wants(flow_text)
        ):
            told = schedule_mod.handle(
                self.schedule_store or schedule_mod.Store(), text, ui_lang=self.ui_lang
            )
            if told:
                self._way("schedule")
                parts.append(told)
                yield told
                self.history.append(pending)
                self.history.append({"role": "assistant", "content": told})
                return
        if flows and self.freelance_recipes and freelance.wants(tools, flow_text):
            # Before the tidy flow: "collect the receipts in Downloads for the accountant".
            self._way("freelance")
            for piece in freelance.Freelance(
                tools,
                self.router.complete_local,
                translator=self._noted_translator(),
                today=self.today(),
                user_turn=self.user_turn,
                on_tool=self._tool_done,
                ui_lang=self.ui_lang,
            ).run(text):
                parts.append(piece)
                yield piece
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": "".join(parts)})
            return
        if flows and tidy_flow.wants(tools, flow_text):
            # "Tidy up Downloads" as fixed steps: plan, tell, move after Sandro asks.
            self._way("tidy")
            flow = tidy_flow.TidyFlow(tools, user_turn=self.user_turn, on_tool=self.on_tool)
            for piece in flow.run(text):
                parts.append(piece)
                yield piece
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": "".join(parts)})
            return
        if flows and pasted_draft.wants(tools, text):
            # A draft reply to a long pasted letter: the model writes only the reply.
            self._way("pasted_draft")
            for piece in pasted_draft.PastedDraft(
                tools,
                self.router.complete_local,
                lang=mail_flow.language(request_text),
                user_turn=self.user_turn,
                on_tool=self._tool_done,
            ).run(text):
                parts.append(piece)
                yield piece
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": "".join(parts)})
            return
        if flows and mail_digest.wants(tools, flow_text):
            # "What's new in my mail?" as fixed steps; the model only guesses what needs an answer.
            self._way("mail_digest")
            digest = mail_digest.MailDigest(
                tools,
                self.router.complete_local,
                user_turn=self.user_turn,
                on_tool=self._tool_done,
            )
            for piece in digest.run(text):
                parts.append(piece)
                yield piece
            self.history.append(pending)
            # The model's next turn also gets the uids, which the person's text leaves out.
            told = "".join(parts) + (f"\n\n{digest.listing}" if digest.listing else "")
            self.history.append({"role": "assistant", "content": told})
            return
        if flows and self.action_log:
            if tools.actions is None:
                tools.actions = ActionLog()
            if actions_flow.wants(tools, flow_text):
                self._way("actions")
                for piece in actions_flow.ActionsFlow(
                    tools, tools.actions, ui_lang=self.ui_lang
                ).run(text):
                    parts.append(piece)
                    yield piece
                self.history.append(pending)
                self.history.append({"role": "assistant", "content": "".join(parts)})
                return
        if flows and self.morning_digest and morning_digest.wants(tools, flow_text):
            self._way("morning_digest")
            for piece in morning_digest.MorningDigest(
                tools, user_turn=self.user_turn, on_tool=self._tool_done, ui_lang=self.ui_lang
            ).run(text):
                parts.append(piece)
                yield piece
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": "".join(parts)})
            return
        if flows and update_check.wants(tools, flow_text):
            # "Are the latest updates installed?": checked, not left to the model.
            self._way("update_check")
            if self.on_status is not None:
                self.on_status(status_line(update_check.OPERATION))
            for piece in update_check.UpdateCheck(
                tools, user_turn=self.user_turn, on_tool=self._tool_done, ui_lang=self.ui_lang
            ).run(text):
                parts.append(piece)
                yield piece
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": "".join(parts)})
            return
        if flows and self.why_flow and why_flow.wants(tools, flow_text):
            self._way("why")
            for piece in why_flow.WhyFlow(
                tools, user_turn=self.user_turn, on_tool=self._tool_done, ui_lang=self.ui_lang
            ).run(text):
                parts.append(piece)
                yield piece
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": "".join(parts)})
            return
        if self.recipes:
            self.secretary_state.next_turn()
        if flows and self.recipes and recipes.wants(tools, flow_text):
            # Rollback, copy and install as fixed steps: the model only reads and writes.
            self._way("recipe")
            for piece in recipes.RecipeEngine(
                tools,
                self.router.complete_local,
                today=self.today(),
                user_turn=self.user_turn,
                on_tool=self._tool_done,
                offered=self.secretary_state.recent("found_apps") or (),
            ).run(text):
                parts.append(piece)
                yield piece
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": "".join(parts)})
            return
        if flows and self.recipes and secretary.wants(tools, flow_text, self.secretary_state):
            self._way("secretary")
            for piece in secretary.Secretary(
                tools,
                self.router.complete_local,
                today=self.today(),
                user_turn=self.user_turn,
                state=self.secretary_state,
                on_tool=self._tool_done,
                ui_lang=self.ui_lang,
                show_card=self.on_weather,
                facts=self._remembered(),
            ).run(text):
                parts.append(piece)
                yield piece
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": "".join(parts)})
            return
        if flows and mail_flow.wants(tools, flow_text):
            # Milestone В3 as fixed steps: the model only reads and writes.
            self._way("mail")
            flow = mail_flow.MailFlow(
                tools,
                self.router.complete_local,
                today=self.today(),
                user_turn=self.user_turn,
                on_tool=self._tool_done,
            )
            for piece in flow.run(text):
                parts.append(piece)
                yield piece
            self.history.append(pending)
            self.history.append({"role": "assistant", "content": "".join(parts)})
            return
        refused: set[tuple[str, str]] = set()  # the person said no, this message
        owed: refusals.Refusal | None = None  # a call an earlier "no" stopped (D116)
        ran_any = False  # a call went to Sandro while answering this message
        acted = False  # and one of them changed something
        read_part = cut_off = False  # not all was read, or not all was said (#1063)
        looped = False  # why it was not all said (gloxi.repeats)
        # G199: with no content read, the model's words about it are not shown.
        missing: str | None = None  # the fixed words instead of them
        got_content = False
        # What files_move moved, as (file, folder). While the answer did nothing but
        # find and move, the model's words are not shown: after a move into "Archive"
        # it said the folder the person named, "Архів" (#1158).
        moved: list[tuple[str, str]] = []
        only_moved = True
        denied = False  # the person said no in the Sandro window
        if len(bare) == 1 or photo or stems:
            lang = lang_hint.choose(helpdocs.guess_language(text), self.ui_lang)
            path = told = None
            if bare:
                asked = compound.Request(bare[0], lang, text)
                path, told = self._compound_find(asked, leave_failed=True)
                if bare[0] == renamed and path is None and self._choosing is None:
                    told = None  # no such file yet: the model may make it
            elif photo and lang in compound.PHOTO_SAY:
                says = compound.PHOTO_SAY[lang]
                path, told = self._find_listed(text, lang, file_read.is_image, says)
            elif stems:
                says = compound.CHANGE_SAY.get(lang or "", compound.CHANGE_SAY["en"])

                def fits(name: str) -> bool:
                    return file_read.is_text(name) and any(s in name.casefold() for s in stems)

                path, told = self._find_listed(text, lang or "en", fits, says)
            if path is not None:
                paths = (path,)
            elif told is not None:
                self.history.append(pending)
                self.history.append({"role": "assistant", "content": told})
                self._way("unread_file")
                yield told
                return
        if paths:
            # Gloxi reads the file itself: asked, the model sometimes did not call and
            # made the content up (#947).
            calls = [
                ToolCall(f"read_{i}", "files_read", json.dumps({"path": path, "reason": ""}))
                for i, path in enumerate(paths)
            ]
            request.append(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [c.as_message_part() for c in calls],
                }
            )
            for path, call in zip(paths, calls, strict=True):
                ran_any = True
                outcome = tools.call(call.name, call.arguments, user_turn=self.user_turn)
                self._tool_done(outcome)
                lang = lang_hint.choose(helpdocs.guess_language(text), self.ui_lang)
                told = None
                if outcome.status != "done":
                    told = file_read.unread(path, lang)
                elif len(paths) == 1:
                    told = file_read.nothing(path, outcome.result, lang)
                if told:
                    self.history.append(pending)
                    self.history.append({"role": "assistant", "content": told})
                    self._way("unread_file")
                    yield told
                    return
                got_content = True
                read_part = read_part or outcome.cut or file_read.partial(outcome.result)
                content = outcome.for_model
                if call is calls[-1]:  # once, after the last file (#1151)
                    content = (
                        file_read.after_change(content, text)
                        if file_change.wants(text)
                        else file_read.after(content, text, lang)
                    )
                if (bill := bill_block.find(outcome.result)) is not None:
                    content = f"{content}\n{bill_block.ASK_SHORT}"
                    bills.append(bill)
                request.append({"role": "tool", "tool_call_id": call.id, "content": content})
        silent = False  # the model ended with no word after a function's result
        for round_ in range(MAX_TOOL_ROUNDS + 1):
            # The last round offers no tools, so the model has to answer in words.
            offered = self._visible_tools(text) if tools and round_ < MAX_TOOL_ROUNDS else None
            if silent:
                offered = None  # asked once more, without the functions: a smaller request
            if offered and not may_act(text):
                # A pasted letter alone must not make a draft or an event (#1213).
                offered = [d for d in offered if not tools.changes(d["function"]["name"])]
            calls: list[ToolCall] = []
            said: list[str] = []
            held: list[str] = []  # not shown until it is known to be no description
            cut_off = False  # only the last round is the person's answer
            # After a search the model's words lose any address it writes (#774). An
            # address it was given (the help, the question) is not its own invention.
            numbered = listed_sources or earlier_sources
            cleaner = None
            if numbered:
                # What a search or another outside read returned is not "given": a
                # headline can carry an address of its own.
                outside = {
                    c.get("id")
                    for m in request
                    for c in m.get("tool_calls") or []
                    if (name := c.get("function", {}).get("name")) in sources.FUNCTIONS
                    or (tools is not None and tools.reads_outside(name))
                }
                given = " ".join(
                    str(m.get("content") or "")
                    for m in request
                    if m.get("role") != "tool" or m.get("tool_call_id") not in outside
                )
                cleaner = sources.Cleaner(numbered, sources.addresses(given))
            approved, self._approved = self._approved, None
            if approved is not None and offered:
                events: Iterable = [approved]  # the call the person said yes to, as it was
            else:
                events = fit_result.events(self.router, request, route, offered)
            cut_call = False  # the model cut off a tool call's arguments (#1221)

            def whole_calls(source: Iterable) -> Iterator:
                nonlocal cut_call
                try:
                    yield from source
                except ModelError as exc:
                    # llama-server answers HTTP 500 when it cannot parse them.
                    if not is_cut_arguments(exc):
                        raise
                    cut_call = True

            for event in whole_calls(events):
                if isinstance(event, fit_result.Shortened):
                    read_part = True
                    continue
                if isinstance(event, ToolStarted):
                    if self.on_status is not None:
                        self.on_status(status_line(event.name))
                    continue
                if isinstance(event, CutOff):
                    cut_off, looped = True, isinstance(event, Looped)
                    continue
                if isinstance(event, ToolCall):
                    calls.append(event)
                else:
                    said.append(event)
                    shown = cleaner.feed(event) if cleaner else event
                    if shown and (shown := commands.feed(shown)) and not (moved and only_moved):
                        if missing:
                            held.append(shown)
                        else:
                            parts.append(shown)
                            yield shown
            rest = ""
            if cleaner:
                rest = commands.feed(cleaner.flush())
                dropped.extend(cleaner.dropped)
            if (rest := rest + commands.flush()) and not (moved and only_moved):
                if missing:
                    held.append(rest)
                else:
                    parts.append(rest)
                    yield rest
            if self.on_status is not None:
                self.on_status(None)  # the call is whole: the function runs now
            if cut_call:
                # None of this round's calls runs; the person hears why.
                told = cut_says(mail_flow.language(text), earlier=ran_any)
                told = f"\n\n{told}" if parts else told
                parts.append(told)
                yield told
                break
            if missing and not (calls and offered):
                told = f"\n\n{missing}" if parts else missing
                parts.append(told)
                self._way("unread_file")
                cut_off = False
                yield told
                break
            for shown in held:  # words before another call, not the answer
                parts.append(shown)
                yield shown
            if not calls or tools is None or not offered:
                wordless = not "".join(parts).strip() and not "".join(said).strip()
                if wordless and offered and ran_any and round_ < MAX_TOOL_ROUNDS and not silent:
                    silent = True
                    continue
                break  # in the last round no function was offered: none runs
            names = {d["function"]["name"] for d in offered}
            rate_function = tools.function_for(RATES_TOOL, rates.OPERATION)
            request.append(
                {
                    "role": "assistant",
                    "content": "".join(said) or None,
                    "tool_calls": [c.as_message_part() for c in calls],
                }
            )
            # A model may read an email and, in the same answer, add the event
            # it has not seen yet, with a date it guessed (gloxi-bench --tasks
            # mail, 2026-11-23). After a read, the rest waits for the next round.
            read: str | None = None
            not_sent: ToolOutcome | None = None
            said_no = False  # the person refused a call in the Sandro window
            ran = False  # a call went to Sandro in this round
            empty: ToolOutcome | None = None  # a search that gave no source
            for i, call in enumerate(calls):
                key = refusal_key(call.name, call.arguments)
                if i >= MAX_CALLS_PER_ANSWER:
                    outcome = tools.not_run(call.name, f"at most {MAX_CALLS_PER_ANSWER} at once")
                elif call.name not in names:
                    # Only what was offered this time (Sandro decides anyway).
                    outcome = tools.not_run(call.name, "it was not offered now")
                elif asks_how_to(text) and tools.changes(call.name):
                    # Asked "how …?", the local model did it all the same (#1074).
                    outcome = tools.not_run(call.name, HOW_NOT_DONE)
                elif key in refused:
                    outcome = tools.not_run(call.name, "the person already said no to this")
                elif (earlier := self._earlier_no(call)) is not None:
                    # Not passed on: the person would see the same window again.
                    outcome = tools.not_run(call.name, self.refusals.note(earlier))
                    owed = owed or earlier
                elif read is not None and not tools.reads_outside(call.name):
                    outcome = tools.not_yet(call.name, read)
                elif call.name == rate_function and (example := rates.doubt(text, call.arguments)):
                    # Another currency than the message names: ask, do not convert.
                    outcome = tools.not_run(call.name, "the currencies differ from the message")
                    converted.append(rates.ask_again(example, mail_flow.language(text)))
                else:
                    ran = ran_any = True
                    tools.first_source = len(listed_sources) + 1
                    outcome = tools.call(call.name, call.arguments, user_turn=self.user_turn)
                    denied = denied or outcome.code == "denied_user"
                    changes = getattr(tools, "changes", None)  # stand-ins have none
                    acted = acted or bool(
                        outcome.status == "done" and changes and changes(call.name)
                    )
                    # A call held back for consent did not search: the question follows.
                    asked = getattr(tools, "permission_wanted", None)
                    asked = asked or getattr(tools, "confirm_wanted", None)
                    if call.name in sources.FUNCTIONS and outcome.status != "denied" and not asked:
                        new = sources.from_result(call.name, outcome.result)
                        listed_sources.extend(new)
                        # "докладніше" alone named no subject: the model reads
                        # that and asks again, so no fixed "nothing found".
                        result = outcome.result if isinstance(outcome.result, dict) else {}
                        if not new and result.get("reason") != "no_subject":
                            empty = outcome
                            searched_in_vain = True
                    elif call.name in sources.FUNCTIONS and outcome.status == "denied":
                        searched_in_vain = True  # the person refused this search
                    if place := move_guard.destination(outcome):
                        moved.append(place)
                    elif not (call.name in MOVE_FINDERS and outcome.status == "done"):
                        only_moved = False
                    if outcome.status == "done" and call.name == "web_search":
                        search_results = outcome.result
                    if outcome.status == "done" and call.name == rate_function:
                        lang = mail_flow.language(text)
                        converted.append(rates.say(outcome.status, outcome.result, lang))
                    if lite_refusal.applies(outcome):
                        level_refused = True
                        converted.append(lite_refusal.say(mail_flow.language(text)))
                    if outcome.status == "done" and call.name == "calculate":
                        found = calc_block.record(call.arguments, outcome.message)
                        if found is not None:
                            computed.append(found)
                    if outcome.status == "denied":
                        refused.add(key)
                        if self.remember_refusals and outcome.code == "denied_user":
                            self.refusals.remember(call.name, call.arguments, self.user_turn, text)
                    if outcome.status == "done" and tools.reads_outside(call.name):
                        read = call.name
                    if (
                        call.name in file_read.READS
                        and outcome.path
                        and file_read.asks(text, outcome.path)
                    ):
                        path = outcome.path
                        lang = lang_hint.choose(helpdocs.guess_language(text), self.ui_lang)
                        if outcome.status != "done":
                            told = file_read.unread(path, lang)
                        else:
                            told = file_read.nothing(path, outcome.result, lang)
                        got_content = got_content or told is None
                        missing = None if got_content else told
                    elif outcome.status == "done":
                        missing = None  # a list or a search: the model has something to say
                    if outcome.status == "done" and call.name in file_read.READS:
                        read_part = read_part or file_read.partial(outcome.result)
                    if self.recipes:
                        secretary.note_outcome(self.secretary_state, outcome)
                    self._tool_done(outcome)
                    if tools.sends_mail(call.name) and outcome.status != "done":
                        not_sent = not_sent or outcome
                    elif outcome.code == "denied_user":
                        said_no = True
                read_part = read_part or outcome.cut
                content = outcome.for_model
                if outcome.status == "done" and call.name == "files_read":
                    bill = bill_block.find(outcome.result)
                    if bill is not None:
                        # The program shows the sum and the date (#780).
                        content = f"{content}\n{bill_block.ASK_SHORT}"
                        if bill not in bills:
                            bills.append(bill)
                if outcome.status == "done" and (told := open_hint.note(call.name, names, text)):
                    content = f"{content}\n{told}"
                request.append({"role": "tool", "tool_call_id": call.id, "content": content})
                if tools.confirm_wanted is not None:
                    break  # nothing else runs until the person answers
            if tools.confirm_wanted is not None:
                name, arguments, query = tools.confirm_wanted
                tools.confirm_wanted = None
                self._confirming = (text, route, ToolCall("approved", name, arguments))
                lang = lang_hint.choose(helpdocs.guess_language(text), self.ui_lang)
                told = search_confirm.question(query, lang)
                told = f"\n\n{told}" if parts else told
                parts.append(told)
                yield told
                break
            if empty and not listed_sources and all(c.name in sources.FUNCTIONS for c in calls):
                # Nothing to cite: fixed words, the model is not asked to fill the gap.
                lang = lang_hint.choose(helpdocs.guess_language(text), self.ui_lang)
                told = sources.why_nothing(empty.status, empty.result, lang)
                result = empty.result if isinstance(empty.result, dict) else {}
                if result.get("reason") == "not_configured":
                    told = search_confirm.no_key(lang)
                told = f"\n\n{told}" if parts else told
                parts.append(told)
                yield told
                break
            if (
                converted
                and not parts
                and len(calls) == 1
                and (calls[0].name == rate_function or level_refused)
            ):
                # The program writes the number, its date and source, or Gloxi says that
                # Sandro refused; the model is not asked.
                told = converted.pop()
                parts.append(told)
                yield told
                break
            if (
                round_ == 0
                and not said
                and not parts
                and len(calls) == 1
                and calls[0].name == "calculate"
                and len(computed) == 1
                and not (refused or said_no or owed)
            ):
                # A lone calculate: the model's second round only repeats the number, and
                # costs as long as the first (≈4 s on the laptop, 2026-12-20). The answer is
                # the program's line.
                told = calc_block.direct_answer(computed, mail_flow.language(text))
                if told:
                    computed.clear()
                    parts.append(told)
                    yield told
                    break
            if (
                round_ == 0
                and not said
                and not parts
                and len(calls) == 1
                and len(bills) == 1
                and mail_flow.language(text) == "uk"
                and bill_block.plain_request(text, bills[0])
                and not (refused or said_no or owed)
            ):
                # "Explain this bill" in Ukrainian: the program's lines only, no
                # second model round (#780). A later question goes to the model.
                told = bill_block.block(bills, "uk").lstrip("\n")
                bills.clear()
                parts.append(told)
                yield told
                break
            if not_sent is not None:
                # After a send Sandro did not run, the models passed Gloxi's
                # note on to the person, offered to try again, or answered in
                # English (6 of 12 right, VM check after PR #232): Gloxi says
                # it in fixed words, as on the steps of mail_flow.
                told = mail_flow.not_sent(text, not_sent)
                told = f"\n\n{told}" if parts else told
                parts.append(told)
                yield told
                break
            if said_no and self.say_denial:
                # Fixed words in the language of the message: "denied", not the
                # model's wording of it, and not in another language.
                told = refusals.denied(mail_flow.language(text))
                told = f"\n\n{told}" if parts else told
                parts.append(told)
                yield told
                break
            if owed is not None and not ran:
                break  # nothing else to tell: the fixed words follow
        if looped:
            parts[:] = [repeats.trimmed("".join(parts))]  # shown; not kept in history
        if moved:
            # The folder is the one the file went to, whatever the model wrote.
            told = move_guard.moved(moved, mail_flow.language(text))
            told = f"\n\n{told}" if "".join(parts) else told
            parts.append(told)
            yield told
        if noted := commands.notes():
            noted = f"\n\n{noted}" if parts else noted
            parts.append(noted)
            yield noted
        if owed is not None:
            # The call was not made, whatever the model says next (it saw the note
            # only if it went on): fixed words, as for a send Sandro did not run.
            told = self.refusals.say()
            told = f"\n\n{told}" if parts else told
            parts.append(told)
            yield told
        if computed:
            # The number is the program's, shown as fixed words after the model's text.
            told = calc_block.block("".join(parts), computed, mail_flow.language(text))
            parts.append(told)
            yield told
        for told in converted:
            told = f"\n\n{told}" if parts else told
            parts.append(told)
            yield told
        if bills:
            told = bill_block.block(bills, mail_flow.language(text))
            parts.append(told)
            yield told
        letter = starters.pasted_letter(text)
        if letter and (told := letter_changes.block(letter, "".join(parts))):
            parts.append(told)
            yield told
        if general and not ran_any and "".join(parts).strip():
            told = f"\n\n{general_question.says(mail_flow.language(text))}"
            parts.append(told)
            yield told
        if not self._reminder_saved and reminder_claim.claimed(text, "".join(parts)):
            told = f"\n\n{reminder_claim.note(mail_flow.language(text))}"
            parts.append(told)
            yield told
        elif answer_check.unbacked_change(text, "".join(parts), self._outcomes):
            told = f"\n\n{answer_check.nothing_changed_note(mail_flow.language(text))}"
            parts.append(told)
            yield told
        if told := cut_note.notes(
            mail_flow.language(text), read_part=read_part, cut_off=cut_off, looped=looped
        ):
            told = f"\n\n{told}" if parts else told
            parts.append(told)
            yield told
        if not "".join(parts).strip() and not listed_sources:
            # Never an empty place under the question (reference laptop, 2027-01-02).
            # Shown, not kept: the model did not say it.
            lang = lang_hint.choose(mail_flow.language(text), self.ui_lang)
            yield cut_note.no_answer(lang, acted=acted)
        # Tool messages are not kept: file contents stay out of the history,
        # which a later message may send to the cloud.
        if search_results is not None:
            from gloxi import web_answer

            if web_answer.enabled():
                extra = web_answer.apply(parts, search_results, lang=self.ui_lang or "en")
                if extra:
                    yield extra
        answer = "".join(parts)
        if listed_sources:
            self._recent_sources, self._follow_ups = listed_sources, sources.FOLLOW_UPS
        elif searched_in_vain and not listed_sources:
            # A later search that found nothing, failed or was refused ends the
            # earlier sources: a follow-up must not bring their addresses back.
            self._recent_sources, self._follow_ups = [], 0
        elif (
            earlier_sources
            and not searched_in_vain
            and (dropped or sources.numbers_in(answer, len(earlier_sources)))
        ):
            listed_sources = earlier_sources  # a follow-up about the last search
        if listed_sources:
            # The list is the program's: title and address as the source sent them.
            lang = lang_hint.choose(helpdocs.guess_language(text), self.ui_lang)
            listed = sources.block(answer, listed_sources, lang)
            yield f"\n\n{listed}" if answer else listed
            kept = sources.block(answer, listed_sources, lang, history=True)
            answer = f"{answer}\n\n{kept}"
        self.history.append(pending)
        self.history.append({"role": "assistant", "content": answer})
        if denied or moved:
            self._acted[id(pending)] = _request_words(text)
