# SPDX-License-Identifier: GPL-3.0-or-later
"""The crisis lines Gloxi may name, from ``data/crisis_lines.toml`` (G135).

The list is part of the program, so it works without a network, and the model has no
say in it. The country comes from the system's locale. When the locale names none that
the list has, Spain's line is given with Spain named, and Ukraine's lines for a message
in Ukrainian.
"""

from __future__ import annotations

import datetime
import functools
import os
import re
import tomllib
from importlib import resources

# After this many days a check is more than twelve months old.
_OLD_AFTER_DAYS = 365

_HEAD = {
    "uk": "Куди подзвонити:",
    "en": "Who to call:",
    "es": "A quién llamar:",
    "ca": "A qui trucar:",
}
_ALWAYS = {"uk": "цілодобово", "en": "day and night", "es": "día y noche", "ca": "dia i nit"}
_KYIV = {"uk": "за Києвом", "en": "Kyiv time", "es": "hora de Kyiv", "ca": "hora de Kíiv"}
_OPTION = {"uk": "далі", "en": "then option", "es": "opción", "ca": "opció"}
_VETERANS = {
    "uk": "для ветеранів і їхніх родин",
    "en": "for veterans and their families",
    "es": "para veteranos y sus familias",
    "ca": "per a veterans i les seves famílies",
}
_OLD = {
    "uk": "Ці номери давно не перевіряли (востаннє {date}), вони могли змінитися.",
    "en": "These numbers have not been checked since {date} and may have changed.",
    "es": "Estos números no se revisan desde el {date} y pueden haber cambiado.",
    "ca": "Aquests números no es revisen des del {date} i poden haver canviat.",
}


@functools.cache
def directory() -> dict:
    """The parsed list: ``countries`` (names by language) and ``line`` entries."""
    data = resources.files("gloxi").joinpath("data/crisis_lines.toml")
    return tomllib.loads(data.read_text(encoding="utf-8"))


def _locale(env: dict[str, str]) -> tuple[str, str]:
    """(language, territory) of the message locale, lower and upper case, or empty."""
    value = next((env[v] for v in ("LC_ALL", "LC_MESSAGES", "LANG") if env.get(v)), "")
    found = re.match(r"([a-z]{2,3})(?:_([A-Z]{2}))?", value)
    if not found:
        return "", ""
    language = "ca@valencia" if "@valencia" in value else found[1]
    return language, found[2] or ""


def _places(lang: str, env: dict[str, str]) -> list[str]:
    """Country codes whose lines are given, the person's own first."""
    language, territory = _locale(env)
    known = territory in directory()["countries"]
    places = [territory] if known else []
    # A Ukrainian locale is often kept abroad, so Spain stays in the answer.
    if lang == "uk":
        places += ["UA"] if known else ["UA", "ES"]
        if territory == "UA":
            places.append("ES")
    elif not known:
        places.append("ES")
    # Catalonia has its own line; Valencia does not use it.
    if "ES" in places and language != "ca@valencia" and (lang == "ca" or language == "ca"):
        places.insert(places.index("ES") + 1, "ES-CT")
    return list(dict.fromkeys(places))


def _entry(line: dict, lang: str) -> str:
    notes = []
    if "option" in line:
        notes.append(f"{_OPTION[lang]} {line['option']}")
    if line.get("hours") == "24/7":
        notes.append(_ALWAYS[lang])
    elif "hours" in line:
        zone = f" {_KYIV[lang]}" if line.get("zone") == "kyiv" else ""
        notes.append(line["hours"] + zone)
    if line.get("audience") == "veterans":
        notes.append(_VETERANS[lang])
    if "language" in line:
        notes.append(line["language"])
    tail = f" ({', '.join(notes)})" if notes else ""
    return f"{line['phone']}, {line['name']}{tail}"


def block(lang: str, env: dict[str, str] | None = None, today: datetime.date | None = None) -> str:
    """The lines to call, as the end of an answer in ``lang`` (uk, en, es or ca)."""
    env = dict(os.environ) if env is None else env
    data = directory()
    out, checked = [_HEAD[lang]], []
    for place in _places(lang, env):
        for line in data["line"]:
            if line["country"] != place or line["status"] != "active":
                continue
            # A line for speakers of one language is named only to them.
            if line.get("for_language", lang) != lang:
                continue
            # The lines for Ukrainians abroad are of no use in Ukraine.
            if "for_language" in line and _locale(env)[1] == "UA":
                continue
            out.append(f"• {data['countries'][place][lang]}: {_entry(line, lang)}")
            checked.append(line["checked"])
    today = today or datetime.date.today()
    if checked and (today - min(checked)).days > _OLD_AFTER_DAYS:
        out.append(_OLD[lang].format(date=min(checked).strftime("%d.%m.%Y")))
    return "\n".join(out)
