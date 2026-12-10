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
from gloxi.tools import FileTools, ToolOutcome, _folded_words, _has, plain_line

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
    languages, when Sandro lists the operations the steps need."""
    folded = _folded_words(text)
    if not (
        any(_has(folded, s) for s in TIDY_STEMS) and any(_has(folded, s) for s in DOWNLOAD_STEMS)
    ):
        return False
    return tools.flow_ready("tidy_plan", "move")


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

    def run(self, text: str) -> Iterator[str]:
        folder = download_dir(self.tools.home)
        if not folder.is_dir():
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
