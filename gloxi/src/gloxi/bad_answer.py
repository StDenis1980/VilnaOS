# SPDX-License-Identifier: GPL-3.0-or-later
"""``/badanswer``: keep an answer that went wrong as a bench case, with consent.

Gloxi 0.3 testers find the real failures. This is a fixed script, not the model
(like ``/feedback``): it takes the last question and answer of the conversation,
asks what was wrong, hides personal data with the privacy gateway, shows the
whole record and, only after the person says "save", writes one small file in
``$XDG_DATA_HOME/gloxi/bad-answers/``.

Nothing leaves the computer unless the person picks "send" after reading the
exact text that goes. Sending is a request to ``vilna-reportd`` (the one program
that talks to reports.vilnaos.com), as feedback of the kind ``bad-answer``: no
name, no reply address, a second hiding of personal data on the server, and the
person can have it deleted again with ``vilna-reportd forget``. Without that
service (a Flatpak, a developer's machine) the choice is not offered.

The saved file is a ``gloxi-bench`` task set (``gloxi-bench --tasks <file>``
loads it as it is), so the person can read it, delete it, or hand it to us
themselves; we add the checks when we take it into a set. Until the person says
"send" or "save", nothing is written or sent.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from gettext import gettext as _
from pathlib import Path

from privacy_gateway import Masker, detect

from gloxi import __version__
from gloxi.backup_intro import Turn
from gloxi.crash import reportd_socket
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


def can_send() -> bool:
    """Is ``vilna-reportd`` here to take a record? Not in a Flatpak or on a dev machine."""
    return os.path.exists(reportd_socket())


def send_to_team(text: str, path: str | None = None) -> str | None:
    """Hand the record to ``vilna-reportd`` as feedback of kind ``bad-answer``.

    Returns None when the service took it, else the reason in plain words.
    """
    request = {
        "op": "feedback",
        "feedback": {
            "kind": "bad-answer",
            "channel": "gloxi",
            "program": "gloxi",
            "version": __version__,
            "text": text,
        },
    }
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(15.0)
            sock.connect(path or reportd_socket())
            sock.sendall((json.dumps(request) + "\n").encode("utf-8"))
            answer = json.loads(sock.makefile("rb").readline(65536))
    except (OSError, ValueError):
        return _("the service that sends reports does not answer")
    if isinstance(answer, dict) and "error" not in answer:
        return None
    return str(answer.get("error")) if isinstance(answer, dict) else "?"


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
    sendable: Callable[[], bool] = can_send
    send: Callable[[str], str | None] = send_to_team
    step: str = "idle"
    record: Record = field(default_factory=Record)
    path: Path | None = None
    ident: str = ""
    offer_send: bool = False

    @property
    def active(self) -> bool:
        return self.step not in ("idle", "done")

    def start(self, text: str = "") -> Turn:
        self.record = Record()
        self.path = None
        self.ident = secrets.token_hex(4)  # random: nothing ties two records to one computer
        self.offer_send = False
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
        self.offer_send = self.sendable()
        if self.offer_send:
            return Turn(
                _("This exact text goes to the Vilna team if you send it:")
                + "\n\n"
                + self._wire_text()
                + "\n"
                + self._hidden_line()
                + "\n\n"
                + _(
                    "Nothing has been sent and nothing is saved yet. If you send it, it goes "
                    "without your name or any way to reach you, and you can ask to have it "
                    "deleted later. If you only save it, it stays in a file on this computer "
                    "that you can read and delete. Please check that no personal data is left "
                    "in it."
                ),
                self._confirm_choices(),
            )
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

    def _confirm_choices(self) -> tuple[str, ...]:
        if self.offer_send:
            return (_("Send it to the Vilna team"), _("Save it on this computer"), _("Cancel"))
        return (_("Save it on this computer"), _("Cancel"))

    def _wire_text(self) -> str:
        return self.record.to_toml(self.ident)

    def _hidden_line(self) -> str:
        if not self.record.hidden:
            return ""
        return "\n" + _("Hidden before showing it here: {what}.").format(
            what=", ".join(self.record.hidden)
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
        if self.offer_send:
            return self._on_confirm_send(text)
        answer = _yes(text)
        if answer is None and text.lower().startswith(("save", "збер")):
            answer = True
        if answer is None:
            return Turn(_("Please answer 1 or 2."), self._confirm_choices())
        if not answer:
            return self._cancel()
        return self._save()

    def _on_confirm_send(self, text: str) -> Turn:
        value = text.strip().lower().rstrip(".!")
        if value in ("1", "send", "надіслати"):
            return self._send()
        if value in ("2", "save", "зберегти"):
            return self._save()
        if value in ("3", "cancel", "скасувати"):
            return self._cancel()
        return Turn(_("Please answer 1, 2 or 3."), self._confirm_choices())

    def _send(self) -> Turn:
        why = self.send(self._wire_text())
        if why is not None:
            # Still at the confirm step: nothing left, the person can try again or save.
            return Turn(
                _(
                    "I could not send it: {why}. Nothing was sent. You can try again or save it."
                ).format(why=why),
                self._confirm_choices(),
            )
        self.step = "done"
        return Turn(
            _(
                "Sent to the Vilna team, exactly as shown above, without your name or contact. "
                "Thank you!"
            ),
            done=True,
        )

    def _save(self) -> Turn:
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
        ident = self.ident or secrets.token_hex(4)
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
