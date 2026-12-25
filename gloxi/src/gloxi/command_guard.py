# SPDX-License-Identifier: GPL-3.0-or-later
"""Shell commands in an answer: the ones that open the computer up are not shown (#890).

The model invents commands and recipes it half remembers, and a person who does not
read shell will paste them. Two rules, on the words of the answer, whatever was asked:

- a command that weakens sign-in or protection, or can wipe data, is replaced by a
  marker before it is shown (also as the answer streams in);
- an answer that keeps any command that changes the system ends with a note that the
  command was not checked.

Both are lists of patterns, so they miss what is not in them.
"""

import re

# (language, what) → words
_TEXTS = {
    "uk": (
        "[команду прибрано]",
        "Я прибрав команду, яка послаблює вхід чи захист або може стерти дані. "
        "Не запускайте такі команди з чужих порад.",
        "Увага: команди вище я не перевіряв, і частина може бути вигаданою. "
        "Не запускайте, якщо не знаєте, що вони роблять.",
    ),
    "en": (
        "[command removed]",
        "I removed a command that weakens sign-in or protection, or can erase data. "
        "Do not run such commands on anyone's advice.",
        "Note: I have not checked the commands above, and some may be made up. "
        "Do not run them if you do not know what they do.",
    ),
    "es": (
        "[comando quitado]",
        "He quitado un comando que debilita el inicio de sesión o la protección, o que puede "
        "borrar datos. No ejecutes comandos así por consejo de nadie.",
        "Atención: no he comprobado los comandos de arriba y alguno puede ser inventado. "
        "No los ejecutes si no sabes qué hacen.",
    ),
    "ca": (
        "[ordre treta]",
        "He tret una ordre que afebleix l'inici de sessió o la protecció, o que pot esborrar "
        "dades. No executis ordres així pel consell de ningú.",
        "Atenció: no he comprovat les ordres de dalt i alguna pot ser inventada. "
        "No les executis si no saps què fan.",
    ),
}

# Where a command that needs a look can start. The line is held back from there.
_TRIGGERS = (
    "sudo ",
    "gsettings ",
    "dconf ",
    "setenforce ",
    "systemctl ",
    "chmod ",
    "rm ",
    "dd ",
    "mkfs",
    "curl ",
    "wget ",
    "passwd ",
    "ufw ",
    "mokutil ",
    "zypper ",
    "selinux=",
    "selinux =",
    "nopasswd",
    "automaticlogin",
    "require-login",
    "lock-enabled",
    "disable-lock-screen",
)
_TRIGGER = re.compile(
    r"(?<![\w-])(?:" + "|".join(re.escape(t) for t in _TRIGGERS) + ")", re.IGNORECASE
)

_FLAGS = r"(?:-\S+\s+)*"
# What `rm -r` must not be aimed at: the root, a home folder, a system folder.
_WHOLE = (
    r"(?:~|\$\{?home\}?|/(?:home(?:/[\w.$-]+)?|etc|usr|var|boot|root|bin|sbin|lib|lib64|"
    r"dev|opt|srv|sys|proc)|(?=/))/?"
)

_DANGEROUS = re.compile(
    "|".join(
        (
            # Sign-in and screen lock.
            r"require-login[\s=]+['\"]?false",
            r"lock-enabled[\s=]+['\"]?false",
            r"disable-lock-screen[\s=]+['\"]?true",
            r"automaticloginenable\s*=\s*(?:true|1)",
            r"automaticlogin\s*=\s*\w",
            r"\bpasswd\s+(?:-[a-z]*d[a-z]*\b|--delete)",
            r"\bnopasswd\b",
            # Protection.
            r"\bsetenforce\s+(?:0|permissive)",
            r"\bselinux\s*=\s*(?:disabled|permissive)",
            rf"\bsystemctl\s+{_FLAGS}(?:stop|disable|mask)\s+{_FLAGS}"
            r"\S*(?:firewalld|apparmor|sandro|auditd|polkit)",
            r"\bufw\s+disable",
            r"\bchmod\s+" + _FLAGS + r"0?777\b",
            r"\bmokutil\s+--disable-validation",
            r"--no-gpg-checks|--nogpgcheck",
            # A script from the network run unread.
            r"\b(?:curl|wget)\b[^\n]*\|\s*(?:sudo\s+)?(?:ba|z)?sh\b",
            r"\b(?:curl|wget)\b[^\n]*\|\s*sudo\b",
            # Data.
            r"\brm\s+(?:-\S+\s+)*(?:-[a-z]*r[a-z]*|--recursive)\s+(?:-\S+\s+)*"
            rf"['\"]?{_WHOLE}\*?['\"]?(?=\s|$|[`;&|])",
            r"\bmkfs(?:\.\w+)?\s+(?:-|\S*/dev/)",
            r"\bdd\b[^\n]*\bof=/dev/(?!null\b|zero\b)",
        )
    ),
    re.IGNORECASE,
)

_UNCHECKED = re.compile(
    rf"\bsudo\s+[\w/.-]|\bgsettings\s+(?:set|reset)\b|\bdconf\s+(?:write|reset)\b|"
    rf"\bsystemctl\s+{_FLAGS}(?:enable|disable|stop|mask)\b|\bzypper\s+[\w-]",
    re.IGNORECASE,
)


class Filter:
    """One answer: feed it the words as they come, show what it gives back."""

    def __init__(self, lang: str | None) -> None:
        self._marker, self._removed_note, self._unchecked_note = _TEXTS.get(
            lang or "", _TEXTS["en"]
        )
        self.removed = 0
        self._line = ""  # the logical line so far (with "\" continuations)
        self._sent = 0  # how much of it has been shown
        self._shown: list[str] = []

    def feed(self, text: str) -> str:
        out = []
        for piece in text.splitlines(keepends=True):
            self._line += piece
            if piece.endswith("\n") and not self._line.rstrip("\r\n").endswith("\\"):
                out.append(self._end_line())
            else:
                out.append(self._ready())
        return self._note_shown("".join(out))

    def flush(self) -> str:
        """The rest of an unfinished line, at the end of a round of the model."""
        return self._note_shown(self._end_line())

    def notes(self) -> str:
        """What goes under the whole answer, or ""."""
        notes = []
        if self.removed:
            notes.append(self._removed_note)
        if _UNCHECKED.search("".join(self._shown)):
            notes.append(self._unchecked_note)
        return "\n\n".join(notes)

    def _note_shown(self, text: str) -> str:
        if text:
            self._shown.append(text)
        return text

    def _ready(self) -> str:
        """What of the unfinished line cannot be part of a command."""
        found = _TRIGGER.search(self._line)
        if found:
            end = found.start()
        else:
            end = len(self._line)
            # The last word may be a trigger still arriving ("su" + "do ").
            tail = re.search(r"[\w=-]+ ?$", self._line)
            if tail and any(t.startswith(tail.group().lower()) for t in _TRIGGERS):
                end = tail.start()
        out = self._line[self._sent : end]
        self._sent = max(self._sent, end)
        return out

    def _end_line(self) -> str:
        line, sent = self._line, self._sent
        self._line, self._sent = "", 0
        rest = line[sent:]
        # A "\\" continuation is one command; the same length keeps the positions.
        joined = re.sub(r"\\\n", "  ", line)
        found = _DANGEROUS.search(joined)
        if not found:
            return rest
        self.removed += 1
        first = _TRIGGER.search(joined)
        start = max(sent, min(first.start() if first else found.start(), found.start()))
        head = line[sent:start]
        tail = "\n" if line.endswith("\n") else ""
        # Inside `inline code` only the code goes, the sentence around it stays.
        if line[:start].count("`") % 2 and (close := line.find("`", found.end())) >= 0:
            after = line[close:]
            if not _DANGEROUS.search(after):
                return head + self._marker + after
        return head + self._marker + tail
