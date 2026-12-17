# SPDX-License-Identifier: GPL-3.0-or-later
"""``/badanswer``: keep an answer that went wrong as a bench case, with consent.

Gloxi 0.3 testers find the real failures. This is a fixed script, not the model
(like ``/feedback``): it takes the last question and answer of the conversation,
asks what was wrong, hides personal data with the privacy gateway, shows the
whole record and, only after the person says "save", writes one small file in
``$XDG_DATA_HOME/gloxi/bad-answers/``.

Nothing is sent from here, ever. The file is a ``gloxi-bench`` task set
(``gloxi-bench --tasks <file>`` loads it as it is), so the person can read it,
delete it, or hand it to us themselves; we add the checks when we take it into
a set. Until the person says "save", nothing is written either.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from gettext import gettext as _
from pathlib import Path

from privacy_gateway import Masker, detect

from gloxi import __version__
from gloxi.backup_intro import Turn
from gloxi.feedback import _yes, home_paths, kind_name
from gloxi.i18n import N_
from gloxi.llm import Message

# Where a tester may send a saved record, if they choose to (an alias of the project mailbox).
SHARE_ADDRESS = "gloxi@vilnaos.com"

# Each part is cut to this many characters: a record is a test case, not a log.
MAX_TEXT = 1500
MAX_COMMENT = 500

# What was wrong, as the person sees it; the key goes into the record (English).
KINDS = (
    ("wrong", N_("The answer was wrong")),
    ("invented", N_("It made something up")),
    ("language", N_("It answered in the wrong language")),
    ("ignored", N_("It did not do what I asked")),
    ("other", N_("Something else")),
)


def data_dir() -> Path:
    value = os.environ.get("XDG_DATA_HOME")
    base = Path(value) if value and os.path.isabs(value) else Path.home() / ".local/share"
    return base / "gloxi" / "bad-answers"


def last_exchange(history: list[Message]) -> tuple[str, str] | None:
    """The last question and the answer to it, from the conversation history."""
    for i in range(len(history) - 1, 0, -1):
        answer = history[i]
        if answer["role"] != "assistant" or not (answer.get("content") or "").strip():
            continue
        question = history[i - 1]
        if question["role"] == "user" and (question.get("content") or "").strip():
            return question["content"] or "", answer["content"] or ""
        return None
    return None


def _toml(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # a JSON string is a valid TOML one


@dataclass
class Record:
    kind: str = "other"
    question: str = ""
    answer: str = ""
    comment: str = ""
    where: str = "local"  # "local" or "cloud": the model that answered
    hidden: list[str] = field(default_factory=list)

    def kind_label(self) -> str:
        return _(dict(KINDS).get(self.kind, KINDS[-1][1]))

    def to_toml(self, ident: str, *, when: float | None = None) -> str:
        """A ``gloxi-bench`` task file: the question is the prompt, the rest is a note."""
        month = time.strftime("%Y-%m", time.gmtime(when or time.time()))
        notes = [
            f"# Reported by a tester, {month}, Gloxi {__version__}, "
            f"answered by the {self.where} model.",
            f"# What was wrong: {self.kind}" + (f" - {self.comment}" if self.comment else ""),
            "# The answer that was reported (personal data hidden):",
            *(f"#   {line}" for line in self.answer.splitlines() or [""]),
            "# No checks yet: we add them when this goes into a set.",
        ]
        notes = [line.replace("\r", "") for line in notes]
        return (
            "\n".join(notes)
            + "\n\n[[task]]\n"
            + f"id = {_toml('bad-' + ident)}\n"
            + 'category = "bad-answer"\n'
            + f"prompt = {_toml(self.question)}\n"
        )

    def render(self) -> str:
        lines = [
            _("What was wrong:") + " " + self.kind_label(),
            _("Your question:") + " " + self.question,
            _("Gloxi's answer:") + " " + self.answer,
        ]
        if self.comment:
            lines.append(_("Your note:") + " " + self.comment)
        if self.hidden:
            lines += [
                "",
                _("Hidden before showing it here: {what}.").format(what=", ".join(self.hidden)),
            ]
        return "\n".join(lines)


@dataclass
class BadAnswerTalk:
    """Turn by turn, like :class:`gloxi.feedback.FeedbackTalk`."""

    last: Callable[[], tuple[str, str] | None] = lambda: None
    where: Callable[[], str] = lambda: "local"
    folder: Callable[[], Path] = data_dir
    step: str = "idle"
    record: Record = field(default_factory=Record)
    path: Path | None = None

    @property
    def active(self) -> bool:
        return self.step not in ("idle", "done")

    def start(self, text: str = "") -> Turn:
        self.record = Record()
        self.path = None
        pair = self.last()
        if pair is None:
            self.step = "done"
            return Turn(_("There is no answer of mine to report yet."), done=True)
        self.record.question, self.record.answer = pair
        self.record.where = self.where()
        self.step = "kind"
        return Turn(
            _("Sorry about that. What was wrong with my last answer?"),
            tuple(_(label) for _key, label in KINDS) + (_("Never mind"),),
        )

    def answer(self, text: str) -> Turn:
        step = getattr(self, f"_on_{self.step}", None)
        if step is None:
            return self.start(text)
        return step(text.strip())

    def cancel(self) -> Turn:
        return self._cancel()

    # -- steps ---------------------------------------------------------------

    def _on_kind(self, text: str) -> Turn:
        choices = tuple(_(label) for _key, label in KINDS) + (_("Never mind"),)
        if text.isdigit() and 1 <= int(text) <= len(choices):
            n = int(text) - 1
        else:
            n = next((i for i, c in enumerate(choices) if c.lower() == text.lower()), -1)
        if n < 0:
            return Turn(
                _("Please answer with a number from 1 to {n}.").format(n=len(choices)), choices
            )
        if n == len(KINDS):
            return self._cancel()
        self.record.kind = KINDS[n][0]
        self.step = "comment"
        return Turn(_("Anything to add, for example what the right answer is? (Enter to skip)"))

    def _on_comment(self, text: str) -> Turn:
        self.record.comment = text[:MAX_COMMENT]
        self._hide_personal_data()
        self.step = "confirm"
        return Turn(
            self.record.render()
            + "\n\n"
            + _(
                "Nothing has been sent and nothing is saved yet. If you save it, it stays in a "
                "file on this computer that you can read and delete; you decide whether to hand "
                "it to us. Please check that no personal data is left in it."
            ),
            (_("Save it on this computer"), _("Cancel")),
        )

    def _hide_personal_data(self) -> None:
        # Strict, like /feedback: every number that passes its check is hidden. One
        # masker for the whole record, so the same value gets the same mark.
        masker = Masker(strict=True)
        hidden: list[str] = []

        def hide(value: str) -> str:
            for finding in detect(value):
                label = kind_name(str(finding.kind))
                if label not in hidden:
                    hidden.append(label)
            return masker.mask(home_paths(value))

        rec = self.record
        rec.question = hide(rec.question[:MAX_TEXT])
        rec.answer = hide(rec.answer[:MAX_TEXT])
        rec.comment = hide(rec.comment)
        rec.hidden = hidden

    def _on_confirm(self, text: str) -> Turn:
        answer = _yes(text)
        if answer is None and text.lower().startswith(("save", "збер")):
            answer = True
        if answer is None:
            return Turn(_("Please answer 1 or 2."), (_("Save it on this computer"), _("Cancel")))
        if not answer:
            return self._cancel()
        try:
            self.path = self._write()
        except OSError:
            self.step = "done"
            return Turn(_("I could not save the file, so nothing was kept."), done=True)
        self.step = "done"
        return Turn(
            _(
                "Saved on this computer only: {path}. Nothing was sent. Thank you! If you want "
                "to share it, attach the file to an e-mail to {address}. It is your choice."
            ).format(path=self.path, address=SHARE_ADDRESS),
            done=True,
            open_uri=self.path.parent.as_uri(),  # the window shows the folder; the terminal prints
        )

    def _write(self) -> Path:
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        ident = secrets.token_hex(4)  # random: nothing ties two records to one computer
        path = folder / f"bad-{ident}.toml"
        text = self.record.to_toml(ident)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def _cancel(self) -> Turn:
        self.step = "done"
        self.path = None
        return Turn(_("All right, nothing was saved or sent."), done=True)
