# SPDX-License-Identifier: GPL-3.0-or-later
"""What the cards say: an icon, a heading and short paragraphs.

No cloud offer and nothing to decide: the cards only say where things are.
"""

from __future__ import annotations

from vilna_welcome.i18n import N_

TITLE = N_("Welcome")
SKIP = N_("Skip the cards")
BACK = N_("Back")
NEXT = N_("Next card")
START = N_("Start")
PROGRESS = N_("Card {number} of {total}")

CARDS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "view-app-grid-symbolic",
        N_("This is Vilna"),
        (
            N_(
                "To see your open windows and your programs, press the Super key (on many "
                "keyboards it has the Windows logo) or move the pointer to the top left corner."
            ),
        ),
    ),
    (
        "folder-symbolic",
        N_("Your files and programs"),
        (
            N_("Files opens your documents, pictures and downloads."),
            N_("New programs are in the Store."),
            N_("To find something, press the Super key and start typing its name."),
        ),
    ),
    (
        "edit-undo-symbolic",
        N_("You can go back"),
        (
            N_(
                "Updates take effect after a restart. Vilna keeps earlier states of the "
                "system, so the system can be taken back to one of them."
            ),
            N_("This does not protect your own files: keep a copy of what matters to you."),
        ),
    ),
    (
        "help-browser-symbolic",
        N_("Help when you need it"),
        (
            N_("Ask Gloxi in your own words, for example “How do I connect a printer?”."),
            N_("Gloxi runs on your computer and asks before a risky change."),
            N_(
                "For bigger text and a bigger pointer, open “Big and simple” in the list of "
                "programs."
            ),
            N_("To see these cards again, open “Welcome” in the list of programs."),
        ),
    ),
)
