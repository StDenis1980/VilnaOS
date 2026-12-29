# SPDX-License-Identifier: GPL-3.0-or-later
"""«Tidy up Downloads» as fixed steps, said in the interface language.

A small local model cannot be trusted with a hundred file names and two lists
that must match, so Gloxi takes the steps itself and asks the model nothing:

1. ``tidy_plan`` (read only): which files go into which subfolder by kind,
   which are identical copies, which installers are old;
2. Gloxi tells the person the plan in words, with the numbers;
3. ``move`` of exactly what the plan named. Sandro asks the person in its own
   window, which lists the files, before anything moves. Nothing is overwritten
   and nothing is deleted; the move is undone from the history of actions.

Old installers and copies are never deleted here: the person says so, and the
delete has its own confirmation.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from gettext import gettext as _
from pathlib import Path
from typing import Any

from gloxi.i18n import N_
from gloxi.tools import (
    FileTools,
    FolderAnswer,
    ToolOutcome,
    _folded_words,
    _has,
    plain_line,
    unexport_command,
)

# Starts of words (folded: lower case, no accents) that say "tidy / sort / clean".
TIDY_STEMS = (
    "tidy",
    "clean",
    "organi",
    "sort",
    "declutter",
    "clear",  # en
    "розбер",
    "розібр",
    "прибер",
    "впорядк",
    "відсорт",
    "почист",
    "очист",
    "розкид",
    "розклад",  # uk
    "orden",
    "limpi",
    "organiz",
    "arregl",  # es
    "uporz",
    "posprz",
    "wyczy",
    "segreg",
    "posortuj",  # pl
    "aufraum",
    "sortier",
    "ordne",
    "organisier",
    "bereinig",  # de
    "range",
    "trie",
    "nettoy",
    "organis",
    "classe",  # fr
    "riordin",
    "pulis",
    "ordina",
    "organizz",
    "sistem",  # it
    "ordon",
    "curat",
    "sortea",
    "organiz",  # ro
    "uklid",
    "utrid",
    "vycist",
    "uspor",  # cs
    "sutvark",
    "isvalyk",
    "surusiuo",
    "sutvarkyk",  # lt
    "endre",
    "neteja",
    "ordena",
    "organitz",  # ca
    "limpa",
    "arrum",  # gl, pt
    "antolatu",
    "garbitu",
    "ordenatu",  # eu
)
# ... and "Downloads".
DOWNLOAD_STEMS = (
    "download", "завантаж", "descarg", "pobran", "herunter", "telecharg", "scaric",
    "descarc", "stazen", "stahov", "atsisiunt", "parsisiunt", "descarreg", "baixad",
    "deskarga", "transfer", "pobierz",
)  # fmt: skip


def wants(tools: FileTools, text: str) -> bool:
    """A message that asks to tidy the Downloads folder, in any of the main
    languages, when Sandro lists the operations the steps need, or when no folder is
    allowed yet and Sandro can be asked for Downloads."""
    folded = _folded_words(text)
    if not (
        any(_has(folded, s) for s in TIDY_STEMS) and any(_has(folded, s) for s in DOWNLOAD_STEMS)
    ):
        return False
    if tools.flow_ready("tidy_plan", "move"):
        return True
    return not tools.roots and tools.can_ask_folder()


def download_dir(home: Path | None) -> Path:
    """The person's Downloads folder: ``XDG_DOWNLOAD_DIR`` of their user-dirs, else ~/Downloads."""
    home = home or Path.home()
    try:
        text = (home / ".config" / "user-dirs.dirs").read_text(encoding="utf-8")
    except OSError:
        text = ""
    m = re.search(r'^XDG_DOWNLOAD_DIR="([^"\n]+)"', text, re.M)
    if m:
        raw = m.group(1).replace("$HOME", str(home))
        candidate = Path(os.path.normpath(raw))
        if candidate.is_absolute() and candidate != home:
            return candidate
    return home / "Downloads"


# The documents portal path of a folder the person picked in a sandbox:
# /run/user/1000/doc/3f9a1c/Downloads (the id is not always hex).
_PORTAL = re.compile(r"^/run/(?:user/\d+|flatpak)/doc/(?:by-app/[^/]+/)?[0-9A-Za-z_-]+/[^/]+$")


def _may_be_folder(folder: Path) -> bool:
    """False only when Gloxi can see that there is no such folder.

    gloxid runs as its own user and cannot look into the person's home
    (ADR 0025); the files program, which runs as the person, can.
    """
    try:
        return folder.is_dir()
    except PermissionError:
        return True


def allowed_downloads(tools: FileTools, wanted: Path) -> Path | None:
    """The allowed folder that is the person's Downloads, if there is one.

    In the sandbox the folder the person picked has a portal path, not the real
    one; it counts when it is called the same.
    """
    for root in tools.roots:
        if wanted == root or wanted.is_relative_to(root):
            return wanted
    for root in tools.roots:
        if _PORTAL.match(str(root)) and root.name.casefold() == wanted.name.casefold():
            return root
    return None


# In a Flatpak the system's folder chooser gave the sandbox access that only the host
# can take back. Said in words, with the way to do it, whenever the answer was no.
KEPT_ACCESS_NOTE = N_(
    "The system still lets me see the folder you chose, although Sandro did not allow it. "
    "To take that back, run this in a terminal: {command}"
)

KINDS = {
    "Documents": N_("documents"),
    "Images": N_("images"),
    "Videos": N_("videos"),
    "Music": N_("music"),
    "Archives": N_("archives"),
    "Installers": N_("installers"),
    "Duplicates": N_("identical copies"),
}
MAX_LISTED = 5


class TidyFlow:
    def __init__(
        self,
        tools: FileTools,
        *,
        user_turn: int,
        on_tool: Callable[[ToolOutcome], None] | None = None,
    ) -> None:
        self.tools = tools
        self.user_turn = user_turn
        self.on_tool = on_tool

    def _call(self, name: str, arguments: dict, paths: list[Path], why: str) -> ToolOutcome:
        outcome = self.tools.call_flow(name, arguments, paths, why, self.user_turn)
        if self.on_tool:
            self.on_tool(outcome)
        return outcome

    def _get_access(self, wanted: Path) -> Iterator[str | Path]:
        """Ask the person to let Gloxi work in Downloads; the last item is the folder, or none."""
        yield (
            _(
                "I cannot see your Downloads folder yet. I will ask for it: if a window opens, "
                "choose the folder, and then Sandro asks you to confirm. Nothing is read before "
                "you agree."
            )
            + "\n\n"
        )
        answer = self.tools.ask_folder(
            wanted, _("Gloxi needs the Downloads folder to tidy it up"), name=wanted.name
        )
        if answer.code == "done" and answer.folder is not None:
            yield answer.folder
            return
        yield self._no_access(answer)

    @staticmethod
    def _no_access(answer: FolderAnswer) -> str:
        text = TidyFlow._no_access_reason(answer)
        command = unexport_command(answer.kept) if answer.kept is not None else None
        if command is not None:
            text += "\n\n" + _(KEPT_ACCESS_NOTE).format(command=command)
        return text

    @staticmethod
    def _no_access_reason(answer: FolderAnswer) -> str:
        if answer.code == "denied_user":
            return _("Nothing was changed: you did not give me access to the Downloads folder.")
        if answer.code == "denied_timeout":
            return _("Nothing was changed: nobody answered the question about Downloads in time.")
        if answer.code == "other_folder":
            return _("Nothing was changed: the folder you chose is not the Downloads folder.")
        if answer.code == "restart":
            return _(
                "You allowed the Downloads folder, but Sandro has to be restarted before I can "
                "use it: restart Gloxi and ask me again."
            )
        return _(
            "I could not get access to the Downloads folder. You can add it yourself with the "
            "folder button in the window title."
        )

    def run(self, text: str) -> Iterator[str]:
        wanted = download_dir(self.tools.home)
        folder = allowed_downloads(self.tools, wanted)
        if folder is None:
            granted: Path | None = None
            for piece in self._get_access(wanted):
                if isinstance(piece, Path):
                    granted = piece
                else:
                    yield piece
            if granted is None:
                return
            folder = allowed_downloads(self.tools, wanted) or granted
            if not self.tools.flow_ready("tidy_plan", "move"):
                yield _("I cannot tidy folders yet: the file tool is not ready.")
                return
        if not _may_be_folder(folder):
            yield _("I could not find your Downloads folder.")
            return
        outcome = self._call(
            "tidy_plan",
            {"path": str(folder)},
            [folder],
            _("Gloxi looks at the Downloads folder to plan how to tidy it up"),
        )
        plan = outcome.result if outcome.status == "done" else None
        if not isinstance(plan, dict) or not isinstance(plan.get("moves"), list):
            yield self._not_done(outcome)
            return
        moves = [m for m in plan["moves"] if _is_move(m)]
        recent = _count(plan.get("recent_files"))
        if not moves:
            if recent:
                yield self._recent(recent)
            else:
                yield _("Your Downloads folder is already tidy: there is nothing I would move.")
            yield self._old_installers(plan)
            return
        yield self._describe(plan, moves)
        sources = [m["from"] for m in moves]
        destinations = [m["to"] for m in moves]
        paths = [folder, *(Path(p) for p in sources), *(Path(p) for p in destinations)]
        moved = self._call(
            "move",
            {"folder": str(folder), "sources": sources, "destinations": destinations},
            paths,
            _("Gloxi moves the files of the Downloads folder into folders by kind"),
        )
        if moved.status != "done":
            yield "\n\n" + self._not_done(moved)
            return
        n = len(sources)
        yield "\n\n" + _(
            "Done: {n} files are in folders by kind. Nothing was deleted or overwritten, "
            "and you can undo this from the list of actions."
        ).format(n=n)
        if plan.get("truncated"):
            yield " " + _("There were more files than fit in one go: ask me again for the rest.")
        yield self._old_installers(plan)

    def _describe(self, plan: dict, moves: list[dict]) -> str:
        counts: dict[str, int] = {}
        for m in moves:
            counts[str(m.get("category"))] = counts.get(str(m.get("category")), 0) + 1
        parts = [f"{_(KINDS[k])}: {n}" for k, n in counts.items() if k in KINDS]
        out = _("In Downloads I can sort {n} files into folders by kind: {kinds}.").format(
            n=len(moves), kinds=", ".join(parts)
        )
        if plan.get("left_in_place"):
            out += " " + _("{n} files I do not know stay where they are.").format(
                n=_count(plan.get("left_in_place"))
            )
        dups = plan.get("duplicates")
        if isinstance(dups, list) and dups:
            out += " " + _(
                "{n} files are identical copies of others: they go to the folder Duplicates, "
                "not to the bin."
            ).format(n=sum(len(d.get("copies", [])) for d in dups if isinstance(d, dict)))
        recent = _count(plan.get("recent_files"))
        if recent:
            out += " " + self._recent(recent)
        return out + " " + _("I will ask you to confirm before anything moves.")

    @staticmethod
    def _recent(n: int) -> str:
        return _(
            "{n} files changed a few minutes ago and stay where they are, in case they are "
            "still downloading: ask me again later."
        ).format(n=n)

    @staticmethod
    def _old_installers(plan: dict) -> str:
        old = [o for o in plan.get("old_installers") or [] if isinstance(o, dict)]
        if not old:
            return ""
        names = [plain_line(os.path.basename(str(o.get("path", "")))) for o in old[:MAX_LISTED]]
        more = len(old) - len(names)
        listed = ", ".join(names) + (f" (+{more})" if more > 0 else "")
        return "\n\n" + _(
            "These installers are old: {names}. I only sorted them into Installers and deleted "
            "nothing; if you no longer need them, tell me and I will ask you before deleting."
        ).format(names=listed)

    @staticmethod
    def _not_done(outcome: ToolOutcome) -> str:
        if outcome.status == "denied":
            if outcome.code == "denied_timeout":
                return _("Nothing was moved: nobody answered the confirmation in time.")
            if outcome.code == "denied_user":
                return _("Nothing was moved, as you said.")
            return _("Nothing was moved: the security layer did not allow it.")
        return _("Nothing was moved: the file tool reported a problem.")


def _is_move(m: Any) -> bool:
    return isinstance(m, dict) and isinstance(m.get("from"), str) and isinstance(m.get("to"), str)


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0
