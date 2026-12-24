# SPDX-License-Identifier: GPL-3.0-or-later
""" "What's new in my mail?" as fixed steps: the unread emails, and which may need an answer.

Like ``gloxi.mail_flow``, a small local model is not left to find its way:
Gloxi lists the unread emails itself (``list_messages``, nothing is marked
read, moved or sent) and writes the summary in fixed words in the language of
the message, one line per email. The model is asked one thing only, as a JSON
object that llama-server holds to a schema: which of the listed emails
probably need an answer from the person. What Gloxi says at the end offers a
draft; sorting, marking and answering happen only when the person asks, each
through Sandro (``move_message``, ``mark_message``, ``save_draft``).

The emails reach the model only inside Keros boundaries and stay out of the
history; their senders and subjects are shown as one plain line each.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

from gloxi.llm import Message, ModelError
from gloxi.mail_flow import SAY as FLOW_SAY
from gloxi.mail_flow import Complete, MailFlow, language
from gloxi.tools import (
    CALENDAR_TOOL,
    MAIL_TOOL,
    FileTools,
    ToolOutcome,
    _folded_words,
    _has,
    _stems,
    plain_line,
)

LATEST = 10
MAX_LINE = 110
MAX_NEEDS_REPLY = 5

# "New", "unread" in the 15 languages (folded, like program_words.toml).
NEW_STEMS = (
    "нов", "непрочит",
    "new$", "unread", "latest",
    "nuev", "novedad", "nuov", "novita",
    "nowe$", "nowego", "nowych$", "nowy$", "nowa$", "nieprzeczyt",
    "neu$", "neue", "neues", "neuen", "ungelesen",
    "nouv", "novidade",
    "nou$", "noua$", "noi$", "necitit", "novetat",
    "nove$", "noveho", "novych$", "novinky", "neprect",
    "nauj", "neperskait",
    "nous$", "noves$",
    "novo$", "novos$", "novas$",
    "berri", "neuf",
)  # fmt: skip

# Forms of "mail" the program's own stems do not reach ("w poczcie", "pašte").
MAIL_EXTRA = ("poczc", "paste")

SAY: dict[str, dict[str, str]] = {
    "uk": {
        "none": "Нових листів немає.",
        "head": "Нових листів: {n}.",
        "reply": "Відповіді, схоже, потребують:",
        "offer": "Скажи, на який лист відповісти, і я підготую чернетку. Нічого не "
        "надсилаю, не переношу й не позначаю, поки ти не попросиш.",
    },
    "en": {
        "none": "There are no new emails.",
        "head": "New emails: {n}.",
        "reply": "These may need an answer:",
        "offer": "Tell me which one to answer and I'll prepare a draft. I send, move or "
        "mark nothing unless you ask.",
    },
    "es": {
        "none": "No hay correos nuevos.",
        "head": "Correos nuevos: {n}.",
        "reply": "Estos pueden necesitar respuesta:",
        "offer": "Dime a cuál responder y preparo un borrador. No envío, muevo ni marco "
        "nada si no me lo pides.",
    },
    "pl": {
        "none": "Nie ma nowych wiadomości.",
        "head": "Nowe wiadomości: {n}.",
        "reply": "Na te może trzeba odpowiedzieć:",
        "offer": "Powiedz, na którą odpowiedzieć, a przygotuję wersję roboczą. Niczego nie "
        "wysyłam, nie przenoszę ani nie oznaczam, dopóki o to nie poprosisz.",
    },
    "de": {
        "none": "Es gibt keine neuen E-Mails.",
        "head": "Neue E-Mails: {n}.",
        "reply": "Diese brauchen vielleicht eine Antwort:",
        "offer": "Sag mir, auf welche ich antworten soll, und ich bereite einen Entwurf vor. "
        "Ich sende, verschiebe oder markiere nichts, wenn du mich nicht darum bittest.",
    },
    "fr": {
        "none": "Il n'y a pas de nouveaux messages.",
        "head": "Nouveaux messages : {n}.",
        "reply": "Ceux-ci demandent peut-être une réponse :",
        "offer": "Dis-moi auquel répondre et je prépare un brouillon. Je n'envoie, ne "
        "déplace et ne marque rien sans que tu me le demandes.",
    },
    "it": {
        "none": "Non ci sono nuove email.",
        "head": "Nuove email: {n}.",
        "reply": "Queste forse richiedono una risposta:",
        "offer": "Dimmi a quale rispondere e preparo una bozza. Non invio, sposto o "
        "contrassegno nulla se non me lo chiedi.",
    },
    "ro": {
        "none": "Nu ai mesaje noi.",
        "head": "Mesaje noi: {n}.",
        "reply": "La acestea poate trebuie să răspunzi:",
        "offer": "Spune-mi la care să răspund și pregătesc o ciornă. Nu trimit, nu mut și nu "
        "marchez nimic fără să-mi ceri.",
    },
    "cs": {
        "none": "Nejsou žádné nové zprávy.",
        "head": "Nové zprávy: {n}.",
        "reply": "Na tyto je možná potřeba odpovědět:",
        "offer": "Řekni, na kterou mám odpovědět, a připravím koncept. Nic neodesílám, "
        "nepřesouvám ani neoznačuji, dokud o to nepožádáš.",
    },
    "lt": {
        "none": "Naujų laiškų nėra.",
        "head": "Nauji laiškai: {n}.",
        "reply": "Į šiuos galbūt reikia atsakyti:",
        "offer": "Pasakyk, į kurį atsakyti, ir paruošiu juodraštį. Nieko nesiunčiu, "
        "neperkeliu ir nežymiu, kol neprašai.",
    },
    "ca": {
        "none": "No hi ha correus nous.",
        "head": "Correus nous: {n}.",
        "reply": "Potser cal respondre a aquests:",
        "offer": "Digues-me a quin he de respondre i preparo un esborrany. No envio, no moc "
        "ni marco res si no m'ho demanes.",
    },
    "ca@valencia": {
        "none": "No hi ha correus nous.",
        "head": "Correus nous: {n}.",
        "reply": "Potser cal respondre a aquests:",
        "offer": "Digues-me a quin he de respondre i prepare un esborrany. No envie, no moc "
        "ni marque res si no m'ho demanes.",
    },
    "gl": {
        "none": "Non hai correos novos.",
        "head": "Correos novos: {n}.",
        "reply": "Quizais haxa que responder a estes:",
        "offer": "Dime a cal responder e preparo un borrador. Non envío, movo nin marco "
        "nada se non mo pides.",
    },
    "eu": {
        "none": "Ez dago mezu berririk.",
        "head": "Mezu berriak: {n}.",
        "reply": "Hauei agian erantzun behar zaie:",
        "offer": "Esan zeini erantzun eta zirriborro bat prestatuko dut. Ez dut ezer "
        "bidaltzen, mugitzen edo markatzen zuk eskatu arte.",
    },
    "pt": {
        "none": "Não há mensagens novas.",
        "head": "Mensagens novas: {n}.",
        "reply": "Estas talvez precisem de resposta:",
        "offer": "Diz-me a qual responder e preparo um rascunho. Não envio, movo nem "
        "marco nada sem pedires.",
    },
}

WHY: dict[str, str] = {
    "uk": "Подивитися нові листи",
    "en": "Look at the new emails",
    "es": "Mirar los correos nuevos",
    "pl": "Sprawdzić nowe wiadomości",
    "de": "Die neuen E-Mails ansehen",
    "fr": "Regarder les nouveaux messages",
    "it": "Guardare le nuove email",
    "ro": "Să mă uit la mesajele noi",
    "cs": "Podívat se na nové zprávy",
    "lt": "Peržiūrėti naujus laiškus",
    "ca": "Mirar els correus nous",
    "ca@valencia": "Mirar els correus nous",
    "gl": "Mirar os correos novos",
    "eu": "Mezu berriei begiratu",
    "pt": "Ver as mensagens novas",
}

NEEDS_PROMPT = (
    "You see the sender and subject of the user's unread emails. Pick the ones that "
    "probably need an answer from the user (a question, a request, an invitation, a "
    "person writing to them), not newsletters, receipts or notices. Answer with JSON "
    'only: {"uids": [the uids of those emails]}, or {"uids": []}.'
)


def wants(tools: FileTools, text: str) -> bool:
    """ "What's new in my mail?": the mail program's words and a word for "new" or
    "unread", and nothing about the calendar, an answer or reading one email."""
    if not tools.function_for(MAIL_TOOL, "list_messages"):
        return False
    folded = _folded_words(text)

    def said(stems: tuple[str, ...]) -> bool:
        return any(_has(folded, s) for s in stems)

    others = (
        _stems(CALENDAR_TOOL, ""),
        _stems(MAIL_TOOL, "save_draft"),
        _stems(MAIL_TOOL, "read_message"),
        _stems(MAIL_TOOL, "search_messages"),
        _stems(MAIL_TOOL, "move_message"),
        _stems(MAIL_TOOL, "mark_message"),
    )
    return (
        said(_stems(MAIL_TOOL, "") + MAIL_EXTRA)
        and said(NEW_STEMS)
        and not any(said(stems) for stems in others)
    )


def _uid(value: Any) -> bool:
    """A uid of the mail program: a positive integer, never a boolean (true is 1)."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _messages(result: dict[str, Any]) -> list[Any]:
    """The listed emails; anything but a list (a hostile or broken answer) is none."""
    messages = result.get("messages")
    return messages if isinstance(messages, list) else []


def _line(m: dict[str, Any]) -> str:
    who = plain_line(str(m.get("from") or ""))
    subject = plain_line(str(m.get("subject") or "")) or "—"
    line = f"{who}: {subject}" if who else subject
    return line if len(line) <= MAX_LINE else line[: MAX_LINE - 1] + "…"


class MailDigest:
    def __init__(
        self,
        tools: FileTools,
        complete: Complete,
        *,
        user_turn: int,
        on_tool: Callable[[ToolOutcome], None] | None = None,
    ) -> None:
        self.tools = tools
        self.complete = complete
        self.user_turn = user_turn
        self.on_tool = on_tool
        # For the model's next turn, not for the person: which uid is which email, so a
        # request to move or mark one does not make the model guess a number.
        self.listing = ""

    def run(self, text: str) -> Iterator[str]:
        lang = language(text)
        say = SAY[lang]
        name = self.tools.function_for(MAIL_TOOL, "list_messages") or ""
        raw = json.dumps(
            {"unread_only": True, "limit": LATEST, "reason": WHY[lang]}, ensure_ascii=False
        )
        listing = self.tools.call(name, raw, user_turn=self.user_turn)
        if self.on_tool:
            self.on_tool(listing)
        result = listing.result if isinstance(listing.result, dict) else {}
        # At most LATEST, as asked: a listing longer than that is not shown.
        found = [m for m in _messages(result) if isinstance(m, dict) and _uid(m.get("uid"))][
            :LATEST
        ]
        if listing.status != "done":
            flow = FLOW_SAY[lang]
            why = MailFlow._why_not(flow, listing)
            yield f"{flow['not_read']} {why}".strip()
            return
        if not found:
            yield say["none"]
            return
        total = result.get("total")
        counted = isinstance(total, int) and not isinstance(total, bool)
        n = total if counted and total >= len(found) else len(found)
        folder = result.get("folder") if isinstance(result.get("folder"), str) else "INBOX"
        account = result.get("account") if isinstance(result.get("account"), str) else ""
        # One plain line: a folder or account name cannot add lines or direction marks.
        folder, account = plain_line(folder) or "INBOX", plain_line(account)
        self.listing = (
            f"[Emails shown above, account {account or '?'}, folder {folder}; "
            "uid: sender: subject]\n" + "\n".join(f"{m['uid']}: {_line(m)}" for m in found)
        )
        lines = [say["head"].format(n=n)] + [f"• {_line(m)}" for m in found]
        needs = self._needs_reply(found, listing)
        if needs:
            lines += ["", say["reply"]] + [f"• {_line(m)}" for m in found if m["uid"] in needs]
        lines += ["", say["offer"]]
        yield "\n".join(lines)

    def _needs_reply(self, found: list[dict[str, Any]], listing: ToolOutcome) -> set[int]:
        uids = [m["uid"] for m in found]
        messages: list[Message] = [
            {"role": "system", "content": NEEDS_PROMPT},
            {"role": "user", "content": f"Unread emails:\n{listing.for_model}"},
        ]
        schema = {
            "type": "object",
            "properties": {
                "uids": {
                    "type": "array",
                    "items": {"enum": uids},
                    "maxItems": MAX_NEEDS_REPLY,
                }
            },
            "required": ["uids"],
        }
        try:
            text = self.complete(messages, schema)
            value = json.loads(text.strip().removeprefix("```json").removesuffix("```"))
        except (ModelError, ValueError, RecursionError):  # the digest stands without the guess
            return set()
        picked = value.get("uids") if isinstance(value, dict) else None
        if not isinstance(picked, list):
            return set()
        return {u for u in picked if isinstance(u, int) and not isinstance(u, bool) and u in uids}
